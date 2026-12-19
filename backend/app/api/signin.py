"""NileTech Google sign-in. Google credentials and tokens stay server-side."""

from __future__ import annotations

import json
import secrets
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import Field
from redis.exceptions import RedisError

from app.api.deps import get_identity_service
from app.api.errors import ApiError
from app.config import Settings
from app.google.oauth import GoogleOAuth, OAuthError, load_client_config, pkce_pair, state_sha256
from app.logging_setup import request_id_var
from app.schemas.auth import StrictModel, TokenResponse
from app.services.identity import IdentityService, LoginFailed

router = APIRouter(prefix="/api/v1/auth/google", tags=["identity"])
CALLBACK = "http://localhost:8000/api/v1/auth/google/callback"
WEB = {
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
}
HEADERS = {
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
}


class Start(StrictModel):
    desktop: bool = False


class Challenge(StrictModel):
    url: str
    proof: str


class Finish(StrictModel):
    proof: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    ticket: str = Field(pattern=r"^[A-Za-z0-9_-]{22}$")


def _google(settings: Settings) -> GoogleOAuth:
    client = load_client_config(settings.google_signin_client_file)
    if CALLBACK not in client.redirect_uris:
        raise OAuthError("invalid_redirect")
    # Connector fake endpoints, offline grants and connector credentials are never used here.
    config = settings.model_copy(
        update={
            "google_redirect_uri": CALLBACK,
            "google_fake_base_url": None,
            "google_fake_auth_base_url": None,
        }
    )
    return GoogleOAuth(config, client_config=client)


def _key(request: Request, purpose: str, value: str) -> str:
    return (
        f"{request.app.state.settings.rate_limit_key_prefix}:signin:{purpose}:{state_sha256(value)}"
    )


def _unavailable() -> ApiError:
    return ApiError(
        503, "signin_unavailable", "Google sign-in is unavailable. Contact your administrator."
    )


@router.post("/start")
def start(body: Start, request: Request) -> Challenge:
    settings: Settings = request.app.state.settings
    origin = request.headers.get("origin", "")
    if origin not in settings.cors_allowed_origins or (
        origin != "app://eaios" if body.desktop else origin not in WEB
    ):
        raise ApiError(403, "invalid_origin", "Open NileTech Assistant to sign in.")
    if not request.app.state.identity.local_by_google:
        raise _unavailable()
    redis = request.app.state.signin_redis
    state, nonce, proof = (secrets.token_urlsafe(32) for _ in range(3))
    verifier, challenge = pkce_pair()
    try:
        google = _google(settings)
        client = request.client.host if request.client else "unknown"
        limit = _key(request, "starts", client)
        with redis.pipeline() as pipe:
            count, _ = pipe.incr(limit).expire(limit, 60, nx=True).execute()
        if count > 60:
            raise ApiError(429, "rate_limited", "Wait a minute and try again.")
        pending = {
            "nonce": nonce,
            "verifier": verifier,
            "proof": state_sha256(proof),
            "origin": origin,
            "client": google.client().client_id,
        }
        redis.set(_key(request, "state", state), json.dumps(pending), ex=300)
    except (OAuthError, RedisError) as exc:
        raise _unavailable() from exc
    params = urlencode(
        {
            "response_type": "code",
            "client_id": google.client().client_id,
            "redirect_uri": CALLBACK,
            "scope": "openid email",
            "prompt": "select_account",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return Challenge(url=f"{google.endpoints.auth}?{params}", proof=proof)


def _return(origin: str, ticket: str | None = None) -> Response:
    if origin in WEB:
        # Use a separate, revalidated entry point even if the browser cached the old root.
        # Only the fragment contains the single-use ticket.
        return RedirectResponse(
            f"{origin}/?signin=google#google={ticket or 'denied'}", status_code=303, headers=HEADERS
        )
    message = (
        f"<p>Paste this one-time code into NileTech Assistant within two minutes.</p>"
        f"<h2><code>{ticket}</code></h2><p>Do not share this code. You can close this tab.</p>"
        if ticket
        else "<p>Sign-in failed or expired. Return to the app and use an approved account.</p>"
    )
    return HTMLResponse(
        "<!doctype html><title>NileTech Assistant</title><h1>NileTech Assistant</h1>" + message,
        headers=HEADERS,
        status_code=200 if ticket else 403,
    )


@router.get("/callback", response_class=HTMLResponse)
def callback(request: Request, state: str = "", code: str = "") -> Response:
    redis = request.app.state.signin_redis
    origin = ""
    try:
        raw = redis.getdel(_key(request, "state", state))
        if not raw:
            return _return(origin)
        pending = json.loads(raw)
        origin = pending["origin"]
        if not code or request.query_params.get("error"):
            return _return(origin)
        google = _google(request.app.state.settings)
        if google.client().client_id != pending["client"]:
            return _return(origin)
        tokens = google.exchange(code, pending["verifier"])
        subject, email = google.verify_id_token(tokens.id_token, pending["nonce"])
        if email not in request.app.state.identity.local_by_google or not subject:
            return _return(origin)
        ticket = secrets.token_urlsafe(16)
        redis.set(_key(request, pending["proof"], ticket), json.dumps([email, subject]), ex=120)
        return _return(origin, ticket)
    except (OAuthError, RedisError):
        return _return(origin)


@router.post("/finish")
def finish(
    body: Finish,
    request: Request,
    service: Annotated[IdentityService, Depends(get_identity_service)],
) -> TokenResponse:
    try:
        raw: Any = request.app.state.signin_redis.getdel(
            _key(request, state_sha256(body.proof), body.ticket)
        )
        if not raw:
            raise LoginFailed("invalid_ticket")
        email, subject = json.loads(raw)
        result = service.google_login(email, subject, request_id_var.get())
    except RedisError as exc:
        raise _unavailable() from exc
    except LoginFailed as exc:
        raise ApiError(
            401, "signin_denied", "Sign-in failed or expired. Try again with an approved account."
        ) from exc
    return TokenResponse(access_token=result.access_token, expires_at=result.expires_at)
