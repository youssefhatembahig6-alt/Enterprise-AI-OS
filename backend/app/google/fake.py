"""A deterministic fake Google for development and tests (ADR 0604). Never production.

The app uses it only when ``GOOGLE_FAKE_BASE_URL`` is set, which ``Settings`` refuses in
production, and the status API then reports ``fake_google: true`` so every screen can
say so. It implements just enough of Google for the integration contract:

* OAuth: a consent page (``/o/oauth2/v2/auth``) with Allow / Deny and an account choice,
  the token endpoint (authorization code with PKCE S256, refresh), revocation and JWKS.
  ID tokens are RS256-signed with a key generated at start-up.
* Drive v3: ``files.get``, ``files.list`` by parent, ``permissions.list`` and media
  download, over an in-memory folder tree.
* Gmail: ``users.messages.send``; the raw MIME of every accepted message is kept so a
  test can compare it byte for byte. Faults can be queued per call.

Use in tests through ``FakeGoogle.transport()`` (an ``httpx.MockTransport``), or run it as
a local server for the rebuilt Compose app: ``python -m app.google.fake --port 8090``.
The server's ``/_fake/*`` control routes (state, files, faults, sent mail) are for that
local test harness only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import message_from_bytes
from email.policy import default as default_policy
from html import escape
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from app.google.oauth import (
    ALLOWED_SCOPES,
    BUSY_SCOPE,
    EVENT_SCOPE,
    SHEETS_SCOPE,
    USERINFO_EMAIL_SCOPE,
)

DRIVE = "https://www.googleapis.com/auth/drive.readonly"
GMAIL = "https://www.googleapis.com/auth/gmail.send"
FOLDER = "application/vnd.google-apps.folder"


@dataclass
class FakeAccount:
    email: str
    subject: str
    granted: set[str] = field(default_factory=set)


@dataclass
class FakeFile:
    id: str
    name: str
    mime_type: str
    parents: list[str]
    content: bytes = b""
    readers: list[str] = field(default_factory=list)  # user emails with reader role
    anyone_with_link: bool = False
    trashed: bool = False
    modified: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    @property
    def md5(self) -> str | None:
        return None if self.mime_type == FOLDER else hashlib.md5(self.content).hexdigest()  # noqa: S324


@dataclass
class SentMessage:
    id: str
    raw: bytes
    account: str

    def parsed(self) -> Any:
        return message_from_bytes(self.raw, policy=default_policy)


class FakeGoogle:
    def __init__(
        self,
        base_url: str = "http://fake-google.test",
        client_id: str = "fake-client.apps.googleusercontent.com",
        client_secret: str = "fake-client-secret",  # noqa: S107 - fake
        accounts: list[str] | None = None,
    ) -> None:
        self.base = base_url.rstrip("/")
        self.client_id, self.client_secret = client_id, client_secret
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self._kid = secrets.token_hex(8)
        self.accounts: dict[str, FakeAccount] = {}
        for email in accounts or ["owner@example.test", "someone-else@example.test"]:
            self.add_account(email)
        self.codes: dict[str, dict[str, Any]] = {}
        self.refresh_tokens: dict[str, dict[str, Any]] = {}
        self.access_tokens: dict[str, dict[str, Any]] = {}
        self.files: dict[str, FakeFile] = {}
        self.sent: list[SentMessage] = []
        # "timeout", "connect", "500", "429", "401", "400", "timeout_after_accept", and
        # accepted with a bad reply: "null_id", "numeric_id", "empty_id", "no_id"
        self.send_faults: list[str] = []
        self.omit_refresh_token = False
        self.lose_event_response = False
        self.fail_event_before_store = False
        self.events: dict[str, Any] = {}
        self.busy: list[dict[str, str]] = []
        self.sheet_rows: list[list[Any]] = [
            ["record_id", "period_start", "period_end", "group", "amount", "currency", "basis"],
            ["one", "2026-04-01", "2026-06-30", "NORTH_AFRICA", 100, "USD", "fulfilled_net"],
        ]
        self.issue_scopes: set[str] | None = None  # grant fewer scopes than asked
        self.extra_scopes: set[str] = set()  # report scopes nobody asked for (tests)
        self.refresh_without_scope = False  # a refresh response with no "scope" (tests)
        self.lock = threading.Lock()
        self.calls: list[str] = []

    # -- set-up helpers ----------------------------------------------------------------

    def add_account(self, email: str) -> FakeAccount:
        account = FakeAccount(email.lower(), str(100000000000 + len(self.accounts)))
        self.accounts[account.email] = account
        return account

    def folder(self, name: str, parent: str | None = None, file_id: str | None = None) -> str:
        fid = file_id or "fold" + secrets.token_hex(6)
        self.files[fid] = FakeFile(fid, name, FOLDER, [parent] if parent else [])
        return fid

    def pdf(
        self,
        name: str,
        content: bytes,
        parent: str,
        readers: tuple[str, ...] = (),
        file_id: str | None = None,
        mime_type: str = "application/pdf",
    ) -> str:
        fid = file_id or "file" + secrets.token_hex(6)
        self.files[fid] = FakeFile(fid, name, mime_type, [parent], content, list(readers))
        return fid

    def edit(self, file_id: str, content: bytes) -> None:
        f = self.files[file_id]
        f.content = content
        f.modified = datetime.now(UTC).isoformat()

    def revoke_all(self, email: str) -> None:
        """The account removed the app's access in Google: refresh tokens stop working."""

        with self.lock:
            for data in self.refresh_tokens.values():
                if data["email"] == email:
                    data["revoked"] = True

    def expire_access_tokens(self) -> None:
        with self.lock:
            for data in self.access_tokens.values():
                data["exp"] = 0

    # -- OAuth ---------------------------------------------------------------------------

    def jwks(self) -> dict[str, Any]:
        public = jwt.algorithms.RSAAlgorithm.to_jwk(self._key.public_key(), as_dict=True)
        return {"keys": [{**public, "kid": self._kid, "use": "sig", "alg": "RS256"}]}

    def _id_token(self, account: FakeAccount, nonce: str) -> str:
        now = int(time.time())
        claims = {
            "iss": self.base,
            "aud": self.client_id,
            "sub": account.subject,
            "email": account.email,
            "email_verified": True,
            "iat": now,
            "exp": now + 3600,
            "nonce": nonce,
        }
        return jwt.encode(claims, self._key, algorithm="RS256", headers={"kid": self._kid})

    def authorize(self, url: str, *, account: str | None = None, decision: str = "allow") -> str:
        """What the consent page does: returns the redirect URL (with code or error)."""

        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        redirect, state = query["redirect_uri"], query.get("state", "")
        if decision != "allow":
            return f"{redirect}?{urlencode({'error': 'access_denied', 'state': state})}"
        email = (account or next(iter(self.accounts))).lower()
        acct = self.accounts[email]
        asked = set(query["scope"].split())

        service = asked & (ALLOWED_SCOPES - {"openid", USERINFO_EMAIL_SCOPE})
        acct.granted |= service if self.issue_scopes is None else (self.issue_scopes & service)
        code = secrets.token_urlsafe(24)
        self.codes[code] = {
            "email": email,
            "client_id": query["client_id"],
            "redirect_uri": redirect,
            "challenge": query.get("code_challenge"),
            "method": query.get("code_challenge_method"),
            "nonce": query.get("nonce", ""),
            "include": query.get("include_granted_scopes") == "true",
            "asked": asked,
            "used": False,
        }
        return f"{redirect}?{urlencode({'code': code, 'state': state, 'scope': query['scope']})}"

    def _scopes(self, acct: FakeAccount, asked: set[str], include: bool) -> list[str]:
        service = acct.granted if include else (acct.granted & asked)
        identity = {"openid", "https://www.googleapis.com/auth/userinfo.email"}
        return sorted(identity | service | self.extra_scopes)

    def _token(self, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if form.get("client_id") != self.client_id or form.get("client_secret") != (
            self.client_secret
        ):
            return 401, {"error": "invalid_client"}
        grant = form.get("grant_type")
        if grant == "authorization_code":
            data = self.codes.get(form.get("code", ""))
            if data is None or data["used"] or data["redirect_uri"] != form.get("redirect_uri"):
                return 400, {"error": "invalid_grant"}
            data["used"] = True
            digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if data["method"] != "S256" or challenge != data["challenge"]:
                return 400, {"error": "invalid_grant", "error_description": "pkce"}
            acct = self.accounts[data["email"]]
            scopes = self._scopes(acct, data["asked"], data["include"])
            body = self._issue(acct, scopes)
            body["id_token"] = self._id_token(acct, data["nonce"])
            if not self.omit_refresh_token:
                refresh = "1//fake-" + secrets.token_urlsafe(24)
                self.refresh_tokens[refresh] = {"email": acct.email, "revoked": False}
                body["refresh_token"] = refresh
            return 200, body
        if grant == "refresh_token":
            data = self.refresh_tokens.get(form.get("refresh_token", ""))
            if data is None or data["revoked"]:
                return 400, {"error": "invalid_grant"}
            acct = self.accounts[data["email"]]
            body = self._issue(acct, self._scopes(acct, set(), True))
            if self.refresh_without_scope:
                del body["scope"]
            return 200, body
        return 400, {"error": "unsupported_grant_type"}

    def _issue(self, acct: FakeAccount, scopes: list[str]) -> dict[str, Any]:
        token = "ya29.fake-" + secrets.token_urlsafe(24)
        self.access_tokens[token] = {
            "email": acct.email,
            "scopes": set(scopes),
            "exp": time.time() + 3600,
        }
        return {
            "access_token": token,
            "expires_in": 3599,
            "scope": " ".join(scopes),
            "token_type": "Bearer",
        }

    def _bearer(self, headers: dict[str, str], scope: str) -> tuple[int, FakeAccount | None]:
        auth = headers.get("authorization", "")
        data = self.access_tokens.get(auth.removeprefix("Bearer ").strip())
        if data is None or data["exp"] < time.time():
            return 401, None
        if scope not in data["scopes"]:
            return 403, None
        return 200, self.accounts[data["email"]]

    # -- Drive ---------------------------------------------------------------------------

    def _visible(self, f: FakeFile, acct: FakeAccount) -> bool:
        return True  # the demo account owns the folder (drive.readonly sees all of it)

    def _file_json(self, f: FakeFile) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": f.id,
            "name": f.name,
            "mimeType": f.mime_type,
            "parents": f.parents,
            "modifiedTime": f.modified,
            "trashed": f.trashed,
        }
        if f.mime_type != FOLDER and not f.mime_type.startswith("application/vnd.google-apps"):
            out["md5Checksum"] = f.md5
            out["size"] = str(len(f.content))
        return out

    def _drive(self, method: str, path: str, query: dict[str, str], acct: FakeAccount) -> Any:
        parts = path.removeprefix("/drive/v3/").split("/")
        if parts == ["files"]:
            q = query.get("q", "")
            parent = q.split("'")[1] if q.count("'") >= 2 else ""
            files = [
                self._file_json(f)
                for f in self.files.values()
                if parent in f.parents and not f.trashed
            ]
            return 200, {"files": files}
        if len(parts) >= 2 and parts[0] == "files":
            f = self.files.get(parts[1])
            if f is None:
                return 404, {"error": {"code": 404}}
            if len(parts) == 3 and parts[2] == "permissions":
                perms = [{"type": "user", "role": "owner", "emailAddress": acct.email}]
                perms += [{"type": "user", "role": "reader", "emailAddress": e} for e in f.readers]
                if f.anyone_with_link:
                    perms.append({"type": "anyone", "role": "reader"})
                return 200, {"permissions": perms}
            if query.get("alt") == "media":
                return 200, f.content
            return 200, self._file_json(f)
        return 404, {"error": {"code": 404}}

    # -- Gmail ---------------------------------------------------------------------------

    def _gmail_send(self, body: bytes, acct: FakeAccount) -> tuple[int, Any]:
        fault = self.send_faults.pop(0) if self.send_faults else None
        if fault in ("500", "429", "401", "400"):
            return int(fault), {"error": {"code": int(fault)}}
        raw = base64.urlsafe_b64decode(json.loads(body)["raw"])
        message_id = secrets.token_hex(8)
        self.sent.append(SentMessage(message_id, raw, acct.email))
        if fault == "timeout_after_accept":
            raise httpx.ReadTimeout("fake: accepted, then the reply was lost")
        bad_ids = {"null_id": None, "numeric_id": 123456, "empty_id": "", "no_id": ...}
        if fault in bad_ids:  # accepted, but the reply does not carry a usable id
            reply: dict[str, Any] = {"threadId": message_id, "labelIds": ["SENT"]}
            if bad_ids[fault] is not ...:
                reply["id"] = bad_ids[fault]
            return 200, reply
        return 200, {"id": message_id, "threadId": message_id, "labelIds": ["SENT"]}

    # -- dispatch --------------------------------------------------------------------------

    def handle(
        self, method: str, url: str, headers: dict[str, str], body: bytes
    ) -> tuple[int, dict[str, str], bytes]:
        parts = urlsplit(url)
        path = parts.path
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        headers = {k.lower(): v for k, v in headers.items()}
        with self.lock:
            self.calls.append(f"{method} {path}")
        if path == "/oauth2/v3/certs":
            return _json(200, self.jwks())
        if path == "/token" and method == "POST":
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            return _json(*self._token(form))
        if path == "/revoke" and method == "POST":
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            token = form.get("token", "")
            if token in self.refresh_tokens:
                # As Google does: revoking one token removes the app's whole grant.
                email = self.refresh_tokens[token]["email"]
                self.revoke_all(email)
                self.accounts[email].granted.clear()
                return _json(200, {})
            return _json(400, {"error": "invalid_token"})
        if path.startswith("/v4/spreadsheets/"):
            status, acct = self._bearer(headers, SHEETS_SCOPE)
            return _json(status, {"values": self.sheet_rows} if acct else {})
        if path == "/freeBusy":
            status, acct = self._bearer(headers, BUSY_SCOPE)
            calendars = {i["id"]: {"busy": self.busy} for i in json.loads(body)["items"]}
            return _json(status, {"calendars": calendars} if acct else {})
        if path.startswith("/calendars/primary/events"):
            status, acct = self._bearer(headers, EVENT_SCOPE)
            if not acct:
                return _json(status, {})
            if method == "GET":
                event = self.events.get(path.split("/")[-1])
                return _json(200 if event else 404, event)
            event = json.loads(body)
            if event["id"] in self.events:
                return _json(409, {})
            if self.fail_event_before_store:
                self.fail_event_before_store = False
                raise httpx.ConnectError("simulated failure before event creation")
            self.events[event["id"]] = event
            if self.lose_event_response:
                self.lose_event_response = False
                raise httpx.ReadTimeout("simulated lost event response")
            return _json(200, event)
        if path.startswith("/drive/v3/"):
            status, acct = self._bearer(headers, DRIVE)
            if acct is None:
                return _json(status, {"error": {"code": status}})
            code, payload = self._drive(method, path, query, acct)
            if isinstance(payload, bytes):
                return code, {"content-type": "application/octet-stream"}, payload
            return _json(code, payload)
        if path == "/gmail/v1/users/me/messages/send" and method == "POST":
            if self.send_faults and self.send_faults[0] == "connect":
                self.send_faults.pop(0)
                raise httpx.ConnectError("fake: connection refused")
            if self.send_faults and self.send_faults[0] == "timeout":
                self.send_faults.pop(0)
                raise httpx.ReadTimeout("fake: no reply")
            status, acct = self._bearer(headers, GMAIL)
            if acct is None:
                return _json(status, {"error": {"code": status}})
            return _json(*self._gmail_send(body, acct))
        return _json(404, {"error": "not found"})

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            status, headers, content = self.handle(
                request.method, str(request.url), dict(request.headers), request.content
            )
            return httpx.Response(status, headers=headers, content=content)

        return httpx.MockTransport(handler)


def _json(status: int, payload: Any) -> tuple[int, dict[str, str], bytes]:
    return status, {"content-type": "application/json"}, json.dumps(payload).encode()


# -- local server (development) --------------------------------------------------------------


def _consent_page(fake: FakeGoogle, query: str) -> bytes:
    options = "".join(f"<option value='{escape(e)}'>{escape(e)}</option>" for e in fake.accounts)
    q = escape(query, quote=True)
    return (
        "<!doctype html><meta charset='utf-8'><title>Fake Google consent</title>"
        "<body style='font:16px system-ui;max-width:30rem;margin:10vh auto'>"
        "<p style='background:#fde68a;padding:.5rem'>FAKE GOOGLE — development only</p>"
        "<h1>Allow NileTech Assistant?</h1>"
        f"<form method='post' action='/o/oauth2/v2/approve?{q}'>"
        f"<label>Account <select name='account'>{options}</select></label><p>"
        "<button name='decision' value='allow'>Allow</button> "
        "<button name='decision' value='deny'>Deny</button></p></form>"
    ).encode()


def seed_demo(fake: FakeGoogle, folder_id: str, readers: tuple[str, ...]) -> None:
    """The demo Drive: the two policy PDFs and a Markdown note (skipped) in the allowed
    folder, shared with ``readers``, and one PDF in a sibling folder that must never be
    imported."""

    from app.google.demo import demo_pdfs, text_pdf  # noqa: PLC0415

    fake.folder("Company PDFs", file_id=folder_id)
    for pdf in demo_pdfs():
        fake.pdf(pdf.filename, pdf.content, folder_id, readers)
    fake.pdf("Notes.md", b"# Notes\n\nNot a PDF.\n", folder_id, readers, mime_type="text/markdown")
    outside = fake.folder("Elsewhere")
    outside_pdf = text_pdf(["Outside the allowed folder. Claims take 99 days."])
    fake.pdf("Outside.pdf", outside_pdf, outside, readers)


def serve(
    port: int,
    base: str,
    accounts: list[str],
    client_file: str | None,
    demo_folder: str | None = None,
    demo_readers: tuple[str, ...] = (),
) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: PLC0415

    fake = FakeGoogle(base, accounts=accounts)
    if demo_folder:
        seed_demo(fake, demo_folder, demo_readers)
    if client_file:
        web = json.loads(open(client_file, encoding="utf-8").read())["web"]  # noqa: SIM115
        fake.client_id, fake.client_secret = web["client_id"], web["client_secret"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:  # no query strings in logs
            pass

        def _reply(self, status: int, headers: dict[str, str], body: bytes) -> None:
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _control(self, method: str, path: str, body: bytes) -> bool:
            if not path.startswith("/_fake/"):
                return False
            data = json.loads(body or b"{}")
            out: Any = {}
            if path == "/_fake/state":
                out = {
                    "files": {
                        k: {**fake._file_json(f), "readers": f.readers}
                        for k, f in fake.files.items()
                    },
                    "sent": [
                        {
                            "id": m.id,
                            "account": m.account,
                            "sha256": hashlib.sha256(m.raw).hexdigest(),
                            "raw_b64": base64.b64encode(m.raw).decode(),
                        }
                        for m in fake.sent
                    ],
                    "send_faults": fake.send_faults,
                }
            elif path == "/_fake/folder":
                out = {"id": fake.folder(data["name"], data.get("parent"), data.get("id"))}
            elif path == "/_fake/file":
                content = base64.b64decode(data["content_b64"])
                if data.get("id") in fake.files and data.get("edit"):
                    fake.edit(data["id"], content)
                    out = {"id": data["id"]}
                else:
                    out = {
                        "id": fake.pdf(
                            data["name"],
                            content,
                            data["parent"],
                            tuple(data.get("readers", ())),
                            data.get("id"),
                            data.get("mime_type", "application/pdf"),
                        )
                    }
            elif path == "/_fake/readers":
                fake.files[data["id"]].readers = list(data["readers"])
            elif path == "/_fake/trash":
                fake.files[data["id"]].trashed = bool(data.get("trashed", True))
            elif path == "/_fake/fault":
                fake.send_faults.append(str(data["fault"]))
            elif path == "/_fake/revoke-all":
                fake.revoke_all(data["email"])
            self._reply(*_json(200, out))
            return True

        def do_GET(self) -> None:
            path, _, query = self.path.partition("?")
            if path == "/o/oauth2/v2/auth":
                self._reply(200, {"content-type": "text/html"}, _consent_page(fake, query))
                return
            if self._control("GET", path, b""):
                return
            self._reply(*fake.handle("GET", base + self.path, dict(self.headers), b""))

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            path, _, query = self.path.partition("?")
            if path == "/o/oauth2/v2/approve":
                form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
                target = fake.authorize(
                    f"{base}/o/oauth2/v2/auth?{query}",
                    account=form.get("account"),
                    decision=form.get("decision", "deny"),
                )
                self._reply(302, {"Location": target}, b"")
                return
            if self._control("POST", path, body):
                return
            try:
                self._reply(*fake.handle("POST", base + self.path, dict(self.headers), body))
            except httpx.HTTPError:
                self.close_connection = True  # a simulated lost reply: drop the socket

    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()  # noqa: S104 - container


def main(argv: list[str] | None = None) -> None:
    import argparse  # noqa: PLC0415
    import os  # noqa: PLC0415

    if os.environ.get("EAIOS_ENV") == "production":
        raise SystemExit("the fake Google is development/test only")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--base", default="http://localhost:8090")
    parser.add_argument("--account", action="append", default=[])
    parser.add_argument("--client-file")
    parser.add_argument("--demo-folder", help="seed the demo PDFs into this folder id")
    parser.add_argument("--demo-reader", action="append", default=[], help="share the demo files")
    args = parser.parse_args(argv)
    serve(
        args.port,
        args.base,
        args.account or ["owner@example.test"],
        args.client_file,
        args.demo_folder,
        tuple(args.demo_reader),
    )


Hook = Callable[[], None]

if __name__ == "__main__":
    main()
