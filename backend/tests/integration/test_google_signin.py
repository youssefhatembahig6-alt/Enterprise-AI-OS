"""Google login against real Redis and PostgreSQL, with offline signed OIDC responses."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.api import signin
from app.google.oauth import GoogleOAuth
from app.main import create_app
from app.security.google_accounts import ACCOUNT_KEYS, load_accounts
from tests.integration.conftest import DbHarness, login, make_settings

URL = "/api/v1/auth/google/"
WEB = "http://localhost:3000"
DESKTOP = "app://eaios"
CLIENT = "test.apps.googleusercontent.com"
ACCOUNTS = {key: f"fixture{index}@example.invalid" for index, key in enumerate(ACCOUNT_KEYS)}
LOCAL_BY_GOOGLE = {email: f"{key}@niletech.example" for key, email in ACCOUNTS.items()}


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def google(
    test_db: DbHarness,
    stub_http_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    signing_key: rsa.RSAPrivateKey,
) -> Iterator[tuple[TestClient, dict[str, Any]]]:
    (tmp_path / "accounts.json").write_text(json.dumps(ACCOUNTS))
    path = tmp_path / "client.json"
    path.write_text(
        json.dumps(
            {
                "web": {
                    "client_id": CLIENT,
                    "client_secret": "offline-only",
                    "redirect_uris": [signin.CALLBACK],
                }
            }
        )
    )
    settings = make_settings(
        test_db,
        stub_http_url,
        EAIOS_ENV="development",
        CORS_ALLOWED_ORIGINS=f"{WEB},{DESKTOP}",
        GOOGLE_SIGNIN_CLIENT_FILE=str(path),
    )
    claims: dict[str, Any] = {}

    def provider(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key()))
            return httpx.Response(200, json={"keys": [{**key, "kid": "test", "alg": "RS256"}]})
        params = parse_qs(req.content.decode())
        assert params["redirect_uri"] == [signin.CALLBACK]
        digest = hashlib.sha256(params["code_verifier"][0].encode()).digest()
        assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == claims["challenge"]
        token = jwt.encode(claims, signing_key, algorithm="RS256", headers={"kid": "test"})
        return httpx.Response(
            200,
            json={"access_token": "never-return-this", "id_token": token, "scope": "openid email"},
        )

    monkeypatch.setattr(
        GoogleOAuth, "http", lambda self: httpx.Client(transport=httpx.MockTransport(provider))
    )
    with TestClient(create_app(settings), follow_redirects=False) as client:
        yield client, claims


def authorize(
    google: tuple[TestClient, dict[str, Any]], email: str, desktop: bool = False, **overrides: Any
) -> dict[str, str]:
    client, claims = google
    response = client.post(
        URL + "start", json={"desktop": desktop}, headers={"Origin": DESKTOP if desktop else WEB}
    )
    assert response.status_code == 200, response.text
    challenge = response.json()
    query = parse_qs(urlsplit(challenge["url"]).query)
    assert query["scope"] == ["openid email"]
    assert query["code_challenge_method"] == ["S256"]
    assert "offline-only" not in response.text
    claims.clear()
    claims.update(
        iss="https://accounts.google.com",
        aud=CLIENT,
        sub=hashlib.sha256(email.encode()).hexdigest(),
        iat=int(time.time()),
        exp=int(time.time()) + 300,
        email=email,
        email_verified=True,
        nonce=query["nonce"][0],
        challenge=query["code_challenge"][0],
    )
    claims.update(overrides)
    params = {"code": "synthetic", "state": query["state"][0]}
    callback = client.get(URL + "callback", params=params)
    assert client.get(URL + "callback", params=params).status_code == 403
    assert "never-return-this" not in callback.text + str(callback.headers)
    if desktop:
        match = re.search(r"<code>([^<]+)</code>", callback.text)
        ticket = match[1] if match else "denied"
    else:
        assert callback.status_code == 303
        assert callback.headers["location"].startswith(WEB + "/?signin=google#google=")
        ticket = callback.headers["location"].split("#google=", 1)[1]
    return {"proof": challenge["proof"], "ticket": ticket}


@pytest.mark.parametrize("desktop", [False, True])
def test_all_accounts(
    google: tuple[TestClient, dict[str, Any]], test_db: DbHarness, desktop: bool
) -> None:
    client, _ = google
    users = test_db.foundation.tenants["niletech"].users
    assert len(LOCAL_BY_GOOGLE) == 19
    assert set(LOCAL_BY_GOOGLE.values()) == {
        u.email for u in users.values() if u.status == "active"
    }
    for email, local in LOCAL_BY_GOOGLE.items():
        user = next(u for u in users.values() if u.email == local)
        assert email == ACCOUNTS[local.split("@")[0]]
        body = authorize(google, email, desktop)
        assert client.post(URL + "finish", json={**body, "proof": "x" * 43}).status_code == 401
        response = client.post(URL + "finish", json=body)
        assert response.status_code == 200, response.text
        assert client.post(URL + "finish", json=body).status_code == 401
        headers = {"Authorization": "Bearer " + response.json()["access_token"]}
        me = client.get("/api/v1/me", headers=headers).json()
        assert me["email"] == email and me["user_id"] == str(user.id)
        assert sorted(me["groups"]) == sorted(user.groups)
        assert sorted(me["roles"]) == sorted({assignment.role for assignment in user.roles})
        assert me["tenant"]["slug"] == "niletech"
        renewed = client.post("/api/v1/auth/renew", headers=headers)
        assert renewed.status_code == 200
        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
        assert (
            client.get(
                "/api/v1/me", headers={"Authorization": "Bearer " + renewed.json()["access_token"]}
            ).status_code
            == 401
        )


def test_only_google(
    google: tuple[TestClient, dict[str, Any]], client: TestClient, test_db: DbHarness
) -> None:
    app, _ = google
    old = login(client, test_db, "niletech/finance-reader")
    assert app.post("/api/v1/auth/login", json={}).status_code == 404
    assert app.get("/api/v1/me", headers={"Authorization": "Bearer " + old}).status_code == 401
    assert (
        app.post(URL + "start", json={}, headers={"origin": "https://example.org"}).status_code
        == 403
    )
    assert app.get(URL + "callback", params={"state": "unknown"}).status_code == 403
    for address in [
        "unknown@example.invalid",
        "fixture0+alias@example.invalid",
        "finance.reader@niletech.example",
        "inactive@example.invalid",
    ]:
        assert authorize(google, address)["ticket"] == "denied"
    email = ACCOUNTS["finance.reader"]
    invalid: list[dict[str, Any]] = [
        {"nonce": "wrong"},
        {"email_verified": False},
        {"aud": "other"},
        {"iss": "other"},
        {"exp": 1},
    ]
    for extra in invalid:
        assert authorize(google, email, **extra)["ticket"] == "denied"
    assert app.post(URL + "finish", json=authorize(google, email)).status_code == 200
    assert (
        app.post(URL + "finish", json=authorize(google, email, sub="different")).status_code == 401
    )
    assert (
        app.post(
            URL + "finish",
            json=authorize(
                google,
                ACCOUNTS["access.admin"],
                sub=hashlib.sha256(email.encode()).hexdigest(),
            ),
        ).status_code
        == 401
    )


def test_no_client_no_password_fallback(
    test_db: DbHarness, stub_http_url: str, tmp_path: Path
) -> None:
    settings = make_settings(
        test_db,
        stub_http_url,
        EAIOS_ENV="development",
        GOOGLE_SIGNIN_CLIENT_FILE=str(tmp_path / "missing.json"),
    )
    with TestClient(create_app(settings)) as app:
        assert app.post(URL + "start", headers={"origin": WEB}, json={}).status_code == 503
        assert app.post("/api/v1/auth/login", json={}).status_code == 404


def test_signin_secrets_redacted() -> None:
    from app.logging_setup import _without_query

    path = URL + "callback"
    assert (
        _without_query(f"GET {path}?code=private&state=secret HTTP/1.1")
        == f"GET {path}?[redacted] HTTP/1.1"
    )


def test_private_mapping_fails_closed(tmp_path: Path) -> None:
    client = str(tmp_path / "client.json")
    assert load_accounts(client) == {}
    path = tmp_path / "accounts.json"
    for data in (
        "{",
        "[]",
        "{}",
        json.dumps(dict.fromkeys(ACCOUNT_KEYS, "same@example.invalid")),
        json.dumps({**ACCOUNTS, "extra": "extra@example.invalid"}),
    ):
        path.write_text(data)
        assert load_accounts(client) == {}
