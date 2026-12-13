"""ADR 0604 unit checks: token sealing, OAuth request and ID token rules, Gmail outcome
classification, the Drive PDF filter, source scopes and configuration guards. The
Google side is the in-process fake (``app.google.fake``): mocked evidence only."""

from __future__ import annotations

import base64
import os
import time
import uuid
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest

from app.actions.mail import Ambiguous, NotSent, Rejected
from app.config import Settings
from app.connectors.drive import DriveFile, supported_type
from app.documents.access import pack_sources
from app.google import crypto
from app.google.fake import DRIVE, GMAIL, FakeGoogle
from app.google.gmail import AuthFailed, HttpGmailSender, raw_message
from app.google.oauth import (
    ClientConfig,
    Endpoints,
    GoogleOAuth,
    OAuthError,
    authorization_url,
    pkce_pair,
)

BASE = "http://fake-google.test"
CALLBACK = "http://localhost:8000/connectors/google/callback"


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "EAIOS_ENV": "test",
        "DATABASE_URL": "postgresql+psycopg://unit@localhost/none",
        "REDIS_URL": "redis://localhost:6379/0",
        "QDRANT_URL": "http://localhost:6333",
        "S3_ENDPOINT_URL": "http://localhost:8333",
        "JWT_SECRET": "unit-test-secret-value-0000000000000000",
        "GOOGLE_FAKE_BASE_URL": BASE,
        **overrides,
    }
    return Settings(**values)


# -- sealing ---------------------------------------------------------------------------


def key_file(tmp_path: Path, raw: bytes | None = None) -> str:
    path = tmp_path / "token.key"
    path.write_text(base64.b64encode(raw if raw is not None else os.urandom(32)).decode())
    return str(path)


def test_sealed_tokens_open_only_with_the_same_key_and_context(tmp_path: Path) -> None:
    key = crypto.load_key(key_file(tmp_path))
    tenant, row = uuid.uuid4(), uuid.uuid4()
    aad = crypto.context(tenant, row, 1, "refresh_token")
    sealed = crypto.seal(key, "1//refresh-value", aad)
    assert b"refresh-value" not in sealed
    assert crypto.open_sealed(key, sealed, aad) == "1//refresh-value"
    for other in (
        crypto.context(uuid.uuid4(), row, 1, "refresh_token"),  # another tenant
        crypto.context(tenant, row, 2, "refresh_token"),  # another generation
        crypto.context(tenant, row, 1, "access_token"),  # another purpose
    ):
        with pytest.raises(crypto.SealBroken):
            crypto.open_sealed(key, sealed, other)
    with pytest.raises(crypto.SealBroken):
        crypto.open_sealed(os.urandom(32), sealed, aad)
    assert crypto.seal(key, "x", aad) != crypto.seal(key, "x", aad)  # fresh nonce


def test_a_missing_or_short_key_is_unavailable(tmp_path: Path) -> None:
    with pytest.raises(crypto.KeyUnavailable):
        crypto.load_key(None)
    with pytest.raises(crypto.KeyUnavailable):
        crypto.load_key(str(tmp_path / "absent"))
    with pytest.raises(crypto.KeyUnavailable):
        crypto.load_key(key_file(tmp_path, os.urandom(16)))
    key = crypto.load_key(key_file(tmp_path))
    assert len(crypto.fingerprint(key)) == 16


# -- OAuth -----------------------------------------------------------------------------


def test_the_authorization_url_asks_for_one_service_with_pkce_and_offline_access() -> None:
    endpoints = Endpoints.for_settings(settings())
    client = ClientConfig("cid", "secret", (CALLBACK,))
    verifier, challenge = pkce_pair()
    assert 43 <= len(verifier) <= 128
    url = authorization_url(
        endpoints,
        client,
        redirect_uri=CALLBACK,
        service="gmail",
        state="st",
        nonce="no",
        challenge=challenge,
        login_hint="owner@example.test",
    )
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert query["scope"].split() == ["openid", "email", GMAIL]
    assert DRIVE not in query["scope"]
    assert query["code_challenge_method"] == "S256" and query["code_challenge"] == challenge
    assert query["access_type"] == "offline" and query["include_granted_scopes"] == "true"
    assert query["redirect_uri"] == CALLBACK and query["login_hint"] == "owner@example.test"
    assert "secret" not in url


def test_real_endpoints_are_google_and_never_the_fake() -> None:
    real = Endpoints.for_settings(settings(GOOGLE_FAKE_BASE_URL=None))
    assert real.auth == "https://accounts.google.com/o/oauth2/v2/auth" and not real.fake
    assert real.gmail_send.startswith("https://gmail.googleapis.com/")


def _oauth(fake: FakeGoogle) -> GoogleOAuth:
    return GoogleOAuth(
        settings(),
        transport=fake.transport(),
        client_config=ClientConfig(fake.client_id, fake.client_secret, (CALLBACK,)),
    )


def _code(fake: FakeGoogle, oauth: GoogleOAuth, nonce: str = "n1") -> tuple[str, str]:
    verifier, challenge = pkce_pair()
    url = authorization_url(
        oauth.endpoints,
        oauth.client(),
        redirect_uri=CALLBACK,
        service="drive",
        state="s",
        nonce=nonce,
        challenge=challenge,
        login_hint=None,
    )
    redirect = fake.authorize(url, account="owner@example.test")
    return parse_qs(urlsplit(redirect).query)["code"][0], verifier


def test_code_exchange_verifies_pkce_and_the_id_token() -> None:
    fake = FakeGoogle(accounts=["owner@example.test"])
    oauth = _oauth(fake)
    code, verifier = _code(fake, oauth)
    tokens = oauth.exchange(code, verifier)
    assert tokens.refresh_token and DRIVE in tokens.scopes
    subject, email = oauth.verify_id_token(tokens.id_token, "n1")
    assert email == "owner@example.test" and subject
    with pytest.raises(OAuthError) as wrong_nonce:
        oauth.verify_id_token(tokens.id_token, "other")
    assert wrong_nonce.value.code == "identity_unverified"
    # A code works once; a wrong verifier never.
    with pytest.raises(OAuthError) as reused:
        oauth.exchange(code, verifier)
    assert reused.value.code == "invalid_grant"
    code2, _ = _code(fake, oauth)
    with pytest.raises(OAuthError):
        oauth.exchange(code2, "x" * 64)


def test_id_tokens_from_another_client_or_unverified_emails_are_refused() -> None:
    fake = FakeGoogle(accounts=["owner@example.test"])
    oauth = _oauth(fake)
    now = int(time.time())
    base = {"iss": BASE, "sub": "1", "email": "owner@example.test", "iat": now, "exp": now + 60}
    headers = {"kid": fake._kid}
    other_aud = jwt.encode(
        {**base, "aud": "someone-else", "email_verified": True, "nonce": "n"},
        fake._key,
        algorithm="RS256",
        headers=headers,
    )
    with pytest.raises(OAuthError):
        oauth.verify_id_token(other_aud, "n")
    unverified = jwt.encode(
        {**base, "aud": fake.client_id, "email_verified": False, "nonce": "n"},
        fake._key,
        algorithm="RS256",
        headers=headers,
    )
    with pytest.raises(OAuthError) as exc:
        oauth.verify_id_token(unverified, "n")
    assert exc.value.code == "email_unverified"
    with pytest.raises(OAuthError):
        oauth.verify_id_token(None, "n")


def test_a_revoked_refresh_token_is_invalid_grant() -> None:
    fake = FakeGoogle(accounts=["owner@example.test"])
    oauth = _oauth(fake)
    code, verifier = _code(fake, oauth)
    tokens = oauth.exchange(code, verifier)
    assert tokens.refresh_token
    assert oauth.refresh(tokens.refresh_token).access_token
    assert oauth.revoke(tokens.refresh_token)
    with pytest.raises(OAuthError) as exc:
        oauth.refresh(tokens.refresh_token)
    assert exc.value.code == "invalid_grant"


# -- Gmail outcome classification --------------------------------------------------------


def message() -> EmailMessage:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "a@example.test", "b@example.test", "Report"
    m["Message-ID"] = "<x@eaios.local>"
    m.set_content("Body")
    m.add_attachment(b"%PDF-1.7 bytes", maintype="application", subtype="pdf", filename="r.pdf")
    return m


def sender(handler: Any) -> HttpGmailSender:
    return HttpGmailSender(f"{BASE}/gmail/send", 5, httpx.MockTransport(handler))


def test_an_accepted_send_carries_the_exact_raw_message() -> None:
    seen: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer tok"
        import json

        seen.append(base64.urlsafe_b64decode(json.loads(request.content)["raw"]))
        return httpx.Response(200, json={"id": "18c0ffee", "labelIds": ["SENT"]})

    m = message()
    accepted = sender(handler).send(m, "tok")
    assert accepted.message_id == "18c0ffee"
    assert seen == [raw_message(m)]


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.ConnectError("refused"), NotSent),
        (httpx.ConnectTimeout("slow"), NotSent),
        (httpx.ReadTimeout("no reply"), Ambiguous),
        (httpx.RemoteProtocolError("cut"), Ambiguous),
        (httpx.Response(429, json={}), NotSent),
        (httpx.Response(401, json={}), AuthFailed),
        (httpx.Response(403, json={}), AuthFailed),
        (httpx.Response(400, json={}), Rejected),
        (httpx.Response(500, json={}), Ambiguous),
        (httpx.Response(503, json={}), Ambiguous),
        (httpx.Response(200, json={}), Ambiguous),
        (httpx.Response(200, json={"id": "../../etc"}), Ambiguous),
        (httpx.Response(200, json={"id": None}), Ambiguous),
        (httpx.Response(200, json={"id": ""}), Ambiguous),
        (httpx.Response(200, json={"id": 123456}), Ambiguous),
        (httpx.Response(200, json={"id": ["18c2f0"]}), Ambiguous),
        (httpx.Response(200, json={"id": {"v": "18c2f0"}}), Ambiguous),
        (httpx.Response(200, json={"id": "١٢٣"}), Ambiguous),
        (httpx.Response(200, json={"id": "18c2 f0"}), Ambiguous),
        (httpx.Response(200, json={"id": "x" * 129}), Ambiguous),
        (httpx.Response(200, json=["18c2f0"]), Ambiguous),
        (httpx.Response(200, content=b"not json"), Ambiguous),
    ],
)
def test_gmail_outcomes_are_classified_safely(response: Any, error: type[Exception]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(response, Exception):
            raise response
        assert isinstance(response, httpx.Response)
        return response

    with pytest.raises(error):
        sender(handler).send(message(), "tok")


# -- Drive filter, scopes, configuration ------------------------------------------------


def drive_file(name: str, mime: str) -> DriveFile:
    return DriveFile(
        id="f1",
        name=name,
        mime_type=mime,
        parents=("root",),
        modified_time="2026-12-13T00:00:00Z",
        md5="0" * 32,
        size=10,
        trashed=False,
    )


def test_the_pdf_only_filter_keeps_real_pdfs_only() -> None:
    assert supported_type(drive_file("Policy.pdf", "application/pdf"), "pdf_only")
    assert not supported_type(drive_file("Policy.pdf", "text/plain"), "pdf_only")
    assert not supported_type(drive_file("Policy.docx", "application/pdf"), "pdf_only")
    assert not supported_type(drive_file("Doc", "application/vnd.google-apps.document"), "pdf_only")
    assert supported_type(drive_file("Doc", "application/vnd.google-apps.document"), "all")


def test_drive_scope_searches_google_drive_only() -> None:
    only, excluded = pack_sources("documents", "drive")
    assert only == frozenset({"google_drive"}) and "github" in excluded
    assert pack_sources("documents", "company")[0] is None
    with pytest.raises(ValueError, match="scope"):
        pack_sources("documents", "everything")


def test_production_refuses_the_fake_google() -> None:
    with pytest.raises(ValueError, match="GOOGLE_FAKE_BASE_URL"):
        settings(
            EAIOS_ENV="production",
            JWT_SECRET="a-real-looking-secret-for-production-use-x9",
            MODEL_MODE="gateway",
        )


def test_live_send_is_off_and_recipients_are_normalized_by_default() -> None:
    s = settings(GMAIL_DEMO_RECIPIENTS=" A@Example.test , b@example.test ")
    assert s.gmail_live_send_enabled is False
    assert s.gmail_demo_recipients == ("a@example.test", "b@example.test")
    assert s.google_redirect_uri == CALLBACK


def test_compose_empty_drive_root_keeps_drive_unconfigured() -> None:
    assert settings(GOOGLE_DRIVE_ALLOWED_ROOT="").google_drive_allowed_root is None
    assert (
        settings(GOOGLE_DRIVE_ALLOWED_ROOT="demoRoot01").google_drive_allowed_root == "demoRoot01"
    )
    with pytest.raises(ValueError):
        settings(GOOGLE_DRIVE_ALLOWED_ROOT="../etc")


def test_fake_google_demo_seed_has_root_pdfs_a_skipped_note_and_an_outside_pdf() -> None:
    from app.google.fake import FakeGoogle, seed_demo

    fake = FakeGoogle("http://fake", accounts=["owner@example.test"])
    seed_demo(fake, "demoRoot01", ("reader@example.test",))
    in_root = {f.name: f for f in fake.files.values() if f.parents == ["demoRoot01"]}
    assert sorted(in_root) == [
        "NileTech Expense Guide.pdf",
        "NileTech Travel Policy.pdf",
        "Notes.md",
    ]
    assert all(f.readers == ["reader@example.test"] for f in in_root.values())
    assert in_root["NileTech Travel Policy.pdf"].content.startswith(b"%PDF")
    outside = [f for f in fake.files.values() if f.name == "Outside.pdf"]
    assert len(outside) == 1 and outside[0].parents != ["demoRoot01"]


def test_scopes_are_compared_by_canonical_name_against_an_allowlist() -> None:
    from app.google.oauth import (
        DRIVE_SCOPE,
        USERINFO_EMAIL_SCOPE,
        canonical_scopes,
        unexpected_scopes,
    )

    assert canonical_scopes(f"openid email {DRIVE_SCOPE}") == {
        "openid",
        USERINFO_EMAIL_SCOPE,
        DRIVE_SCOPE,
    }
    assert unexpected_scopes(canonical_scopes(f"openid email {DRIVE_SCOPE}")) == frozenset()
    for extra in ("profile", "https://www.googleapis.com/auth/drive", "https://mail.google.com/"):
        assert unexpected_scopes(canonical_scopes(f"openid {extra}")) == {extra}


def test_a_real_gmail_id_is_accepted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "1a26e59eed0b4b6f", "threadId": "1a26e59eed0b4b6f"})

    assert sender(handler).send(message(), "tok").message_id == "1a26e59eed0b4b6f"
