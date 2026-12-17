"""Google OAuth 2.0 for a web server application (ADR 0604 item 1).

Authorization code flow with PKCE S256, ``openid email`` identity, offline access and
incremental scopes. The client secret, codes and tokens never leave the server and are
never logged. Every HTTP call has bounded timeouts and httpx performs no automatic
retries. ID tokens are verified with PyJWT against Google's published keys: signature,
issuer, audience, expiry, nonce and ``email_verified``.

``Endpoints.for_settings`` returns Google's production endpoints, or, in development
and tests only, those of a local fake Google (``GOOGLE_FAKE_BASE_URL``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from app.config import Settings
from app.connectors.drive import HttpDriveClient

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.send"
IDENTITY_SCOPES = ("openid", "email")
USERINFO_EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
BUSY_SCOPE = "https://www.googleapis.com/auth/calendar.events.freebusy"
EVENT_SCOPE = "https://www.googleapis.com/auth/calendar.events.owned"
SERVICE_SCOPES = {
    "drive": DRIVE_SCOPE,
    "gmail": GMAIL_SCOPE,
    "sheets": SHEETS_SCOPE,
    "google_docs": "https://www.googleapis.com/auth/documents.readonly",
    "calendar": BUSY_SCOPE,
}


def required_scopes(service: str) -> set[str]:
    return {BUSY_SCOPE, EVENT_SCOPE} if service == "calendar" else {SERVICE_SCOPES[service]}


# Google reports granted identity scopes by their canonical names ("email" is requested,
# "https://www.googleapis.com/auth/userinfo.email" comes back); compare canonical names.
SCOPE_ALIASES = {"email": USERINFO_EMAIL_SCOPE}
# The only scopes this client may hold. Any other scope in a token response (a broader
# Drive or Gmail scope, profile, anything) means the grant is not the one asked for.
ALLOWED_SCOPES = frozenset({"openid", USERINFO_EMAIL_SCOPE, *SERVICE_SCOPES.values(), EVENT_SCOPE})


def canonical_scopes(raw: str) -> frozenset[str]:
    return frozenset(SCOPE_ALIASES.get(s, s) for s in raw.split())


def unexpected_scopes(scopes: frozenset[str]) -> frozenset[str]:
    return scopes - ALLOWED_SCOPES


GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")


class OAuthError(Exception):
    """A failure with a safe, stable code (shown to the operator, audited)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class ClientConfigUnavailable(OAuthError):
    def __init__(self, detail: str) -> None:
        super().__init__("google_not_configured", detail)


@dataclass(frozen=True, slots=True)
class Endpoints:
    auth: str
    token: str
    revoke: str
    jwks: str
    issuers: tuple[str, ...]
    drive_api: str
    gmail_send: str
    fake: bool = False

    @classmethod
    def for_settings(cls, settings: Settings) -> Endpoints:
        base = (settings.google_fake_base_url or "").rstrip("/")
        if base:
            public = (settings.google_fake_auth_base_url or base).rstrip("/")
            return cls(
                auth=f"{public}/o/oauth2/v2/auth",
                token=f"{base}/token",
                revoke=f"{base}/revoke",
                jwks=f"{base}/oauth2/v3/certs",
                issuers=(public, base),
                drive_api=f"{base}/drive/v3",
                gmail_send=f"{base}/gmail/v1/users/me/messages/send",
                fake=True,
            )
        return cls(
            auth="https://accounts.google.com/o/oauth2/v2/auth",
            token="https://oauth2.googleapis.com/token",  # noqa: S106 - endpoint
            revoke="https://oauth2.googleapis.com/revoke",
            jwks="https://www.googleapis.com/oauth2/v3/certs",
            issuers=GOOGLE_ISSUERS,
            drive_api="https://www.googleapis.com/drive/v3",
            gmail_send="https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        )


@dataclass(frozen=True, slots=True)
class ClientConfig:
    client_id: str
    client_secret: str
    redirect_uris: tuple[str, ...]

    def __repr__(self) -> str:  # never print the secret
        return f"ClientConfig(client_id={self.client_id!r}, redirect_uris={self.redirect_uris!r})"


def load_client_config(path: str | None) -> ClientConfig:
    """The downloaded "Web application" client JSON (``{"web": {...}}``)."""

    if not path:
        raise ClientConfigUnavailable("GOOGLE_OAUTH_CLIENT_FILE is not set")
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ClientConfigUnavailable(type(exc).__name__) from exc
    web = raw.get("web") if isinstance(raw, dict) else None
    if not isinstance(web, dict):
        raise ClientConfigUnavailable("not a Web application client (no 'web' section)")
    client_id, secret = web.get("client_id"), web.get("client_secret")
    if not isinstance(client_id, str) or not isinstance(secret, str) or not client_id or not secret:
        raise ClientConfigUnavailable("client_id or client_secret missing")
    uris = tuple(str(u) for u in web.get("redirect_uris") or ())
    return ClientConfig(client_id, secret, uris)


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge) per RFC 7636."""

    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def state_sha256(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def authorization_url(
    endpoints: Endpoints,
    client: ClientConfig,
    *,
    redirect_uri: str,
    service: str,
    state: str,
    nonce: str,
    challenge: str,
    login_hint: str | None,
) -> str:
    scopes = [*IDENTITY_SCOPES, *sorted(required_scopes(service))]
    params = {
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "include_granted_scopes": "true",
        # Ask for consent so Google issues a refresh token for the added scope.
        "prompt": "consent",
    }
    if login_hint:
        params["login_hint"] = login_hint
    return f"{endpoints.auth}?{urlencode(params)}"


@dataclass(frozen=True, slots=True)
class TokenResponse:
    access_token: str
    expires_in: int
    scopes: frozenset[str]
    refresh_token: str | None
    id_token: str | None

    def __repr__(self) -> str:
        refresh = self.refresh_token is not None
        return f"TokenResponse(scopes={sorted(self.scopes)!r}, refresh={refresh})"


def _token_response(response: httpx.Response) -> TokenResponse:
    if response.status_code == 400:
        try:
            error = str(response.json().get("error") or "")
        except ValueError:
            error = ""
        if error == "invalid_grant":
            raise OAuthError("invalid_grant")
        raise OAuthError("token_rejected", error[:40])
    if response.status_code in (401, 403):
        raise OAuthError("token_rejected", str(response.status_code))
    if response.status_code != 200:
        raise OAuthError("google_unavailable", f"token endpoint {response.status_code}")
    try:
        body: dict[str, Any] = response.json()
        return TokenResponse(
            access_token=str(body["access_token"]),
            expires_in=int(body.get("expires_in", 3600)),
            scopes=canonical_scopes(str(body.get("scope") or "")),
            refresh_token=body.get("refresh_token") or None,
            id_token=body.get("id_token") or None,
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise OAuthError("google_unavailable", "malformed token response") from exc


class GoogleOAuth:
    """Token endpoint, revocation and ID token verification."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        client_config: ClientConfig | None = None,
    ) -> None:
        self.settings = settings
        self.endpoints = Endpoints.for_settings(settings)
        self._transport = transport
        self._client_config = client_config
        self._jwks: dict[str, Any] | None = None

    def client(self) -> ClientConfig:
        if self._client_config is not None:
            return self._client_config
        return load_client_config(self.settings.google_oauth_client_file)  # re-read on use

    def http(self) -> httpx.Client:
        timeout = self.settings.google_http_timeout_seconds
        return httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            transport=self._transport,
            follow_redirects=False,
        )

    def drive_for_transfer(self, access: str) -> HttpDriveClient:
        """Use the newly consented token only for checking the replacement folder."""

        class Grant:
            def token(self) -> str:
                return access

        return HttpDriveClient(
            {},
            tokens=Grant(),
            api=self.endpoints.drive_api,
            transport=self._transport,
            timeout=self.settings.google_http_timeout_seconds,
        )

    def _post(self, url: str, data: dict[str, str]) -> httpx.Response:
        try:
            with self.http() as http:
                return http.post(url, data=data)
        except httpx.HTTPError as exc:
            raise OAuthError("google_unavailable", type(exc).__name__) from exc

    def exchange(self, code: str, verifier: str) -> TokenResponse:
        client = self.client()
        return _token_response(
            self._post(
                self.endpoints.token,
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": verifier,
                    "client_id": client.client_id,
                    "client_secret": client.client_secret,
                    "redirect_uri": self.settings.google_redirect_uri,
                },
            )
        )

    def refresh(self, refresh_token: str) -> TokenResponse:
        client = self.client()
        return _token_response(
            self._post(
                self.endpoints.token,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": client.client_id,
                    "client_secret": client.client_secret,
                },
            )
        )

    def revoke(self, token: str) -> bool:
        """True when Google confirmed the revocation (200), or the token was already
        invalid (400 invalid_token): either way it no longer works."""

        try:
            response = self._post(self.endpoints.revoke, {"token": token})
        except OAuthError:
            return False
        return response.status_code in (200, 400)

    def _keys(self, refresh: bool = False) -> dict[str, Any]:
        if self._jwks is None or refresh:
            try:
                with self.http() as http:
                    response = http.get(self.endpoints.jwks)
                response.raise_for_status()
                self._jwks = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise OAuthError("google_unavailable", "jwks") from exc
        assert self._jwks is not None  # noqa: S101
        return self._jwks

    def verify_id_token(self, id_token: str | None, nonce: str) -> tuple[str, str]:
        """(subject, verified lower-case email) from a valid ID token."""

        if not id_token:
            raise OAuthError("identity_unverified", "no id_token")
        try:
            kid = jwt.get_unverified_header(id_token).get("kid")
        except jwt.PyJWTError as exc:
            raise OAuthError("identity_unverified", "header") from exc
        key = None
        for refresh in (False, True):  # Google rotates keys: refetch once on a miss
            jwks = jwt.PyJWKSet.from_dict(self._keys(refresh))
            key = next((k for k in jwks.keys if k.key_id == kid), None)
            if key is not None:
                break
        if key is None:
            raise OAuthError("identity_unverified", "unknown key")
        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                key=key.key,
                algorithms=["RS256"],
                audience=self.client().client_id,
                issuer=list(self.endpoints.issuers),
                options={"require": ["iss", "aud", "exp", "iat", "sub"]},
                leeway=60,
            )
        except jwt.PyJWTError as exc:
            raise OAuthError("identity_unverified", type(exc).__name__) from exc
        if not secrets.compare_digest(str(claims.get("nonce") or ""), nonce):
            raise OAuthError("identity_unverified", "nonce")
        email = str(claims.get("email") or "").strip().lower()
        if not email or claims.get("email_verified") not in (True, "true"):
            raise OAuthError("email_unverified")
        return str(claims["sub"]), email
