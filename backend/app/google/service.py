"""The tenant's Google connection: start, callback, status, token refresh, disconnect
(ADR 0604 item 1).

* Only the **designated operator** may connect, switch or disconnect: an active user of
  ``GOOGLE_DEMO_TENANT`` whose email is ``GOOGLE_DEMO_ACCOUNT`` and who holds the
  tenant-wide ``tenant.config`` capability. Mapped users authorize their own
  Gmail, Sheets and Calendar access.
* ``start`` stores a one-use request (state hash, actor, session, service, sealed PKCE
  verifier and nonce, 10-minute expiry) and returns the Google URL for the system
  browser; the app polls ``status``.
* ``callback`` is unauthenticated: it finds the request by its state hash, then works in
  the request's tenant under RLS with the request and connection rows locked, so a
  replayed or concurrent callback sees a consumed request.
* ``access_token`` refreshes under the connection row lock (one refresh at a time) and
  fails closed; ``invalid_grant`` marks the connection ``reconnect_required``.
* ``disconnect`` disables one service locally, or (``all``) revokes at Google, erases
  the stored credentials and increments ``generation``: every OAuth Drive source then
  reads as not current (``PERMISSIONS_CURRENT_SQL``) and queued Gmail sends are blocked
  at their next check.
"""

from __future__ import annotations

import json
import logging
import secrets
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from app.config import Settings
from app.db.engine import contextless_transaction, tenant_transaction
from app.google import crypto
from app.google.mailbox import addresses, grant_sql, mailbox_owner
from app.google.oauth import (
    SERVICE_SCOPES,
    GoogleOAuth,
    OAuthError,
    TokenResponse,
    authorization_url,
    pkce_pair,
    required_scopes,
    state_sha256,
    unexpected_scopes,
)
from app.google.transfer import retire_verified_source
from app.integrations.contracts import Operation
from app.integrations.policy import load_principal, operation_allowed
from app.repositories.audit import record_audit_event
from app.security.context import AccessContext
from app.security.policy import Capability
from app.tenancy.config import load_settings

logger = logging.getLogger("eaios.google")
REQUEST_TTL = timedelta(minutes=10)
WORKSPACE = ("sheets", "calendar", "google_docs")
SERVICES = ("drive", "gmail", *WORKSPACE)
CONNECTOR_OF = {
    "drive": "google_drive",
    "gmail": "gmail",
    "sheets": "sheets",
    "google_docs": "google_docs",
    "calendar": "calendar",
}


class GoogleError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


class GoogleUnavailable(Exception):
    """No usable connection for this service right now (fail closed)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class GoogleConnection:
    id: UUID
    tenant_id: UUID
    status: str
    google_subject: str | None
    google_email: str | None
    authorized_by: UUID | None
    granted_scopes: tuple[str, ...]
    drive_enabled: bool
    gmail_enabled: bool
    google_docs_enabled: bool
    sheets_enabled: bool
    calendar_enabled: bool
    generation: int
    refresh_token_sealed: bytes | None
    access_token_sealed: bytes | None
    access_token_expires_at: datetime | None
    key_fingerprint: str | None
    last_error_code: str | None
    revocation_status: str | None
    connected_at: datetime | None
    last_refreshed_at: datetime | None
    disconnected_at: datetime | None

    def enabled(self, service: str) -> bool:
        return {
            "drive": self.drive_enabled,
            "gmail": self.gmail_enabled,
            "google_docs": self.google_docs_enabled,
            "sheets": self.sheets_enabled,
            "calendar": self.calendar_enabled,
        }[service]

    def granted(self, service: str) -> bool:
        return required_scopes(service).issubset(self.granted_scopes)


_COLS = (
    "id, tenant_id, status, google_subject, google_email, authorized_by, granted_scopes,"
    " drive_enabled, gmail_enabled, google_docs_enabled,"
    " sheets_enabled, calendar_enabled, generation,"
    " refresh_token_sealed, access_token_sealed,"
    " access_token_expires_at, key_fingerprint, last_error_code, revocation_status,"
    " connected_at, last_refreshed_at, disconnected_at"
)


def load_connection(
    conn: Connection, *, owner: UUID | None = None, lock: bool = False
) -> GoogleConnection | None:
    sql = f"SELECT {_COLS} FROM google_connections"  # noqa: S608 - fixed columns
    if lock:
        sql += " FOR UPDATE"
    row = conn.execute(grant_sql(conn, owner, sql)).one_or_none()
    if row is None:
        return None
    return GoogleConnection(
        **{
            **row._mapping,
            "granted_scopes": tuple(row.granted_scopes or ()),
            "refresh_token_sealed": bytes(row.refresh_token_sealed)
            if row.refresh_token_sealed is not None
            else None,
            "access_token_sealed": bytes(row.access_token_sealed)
            if row.access_token_sealed is not None
            else None,
        }
    )


@dataclass(frozen=True, slots=True)
class AccessToken:
    token: str
    generation: int
    email: str

    def __repr__(self) -> str:
        return f"AccessToken(generation={self.generation})"


class GoogleService:
    def __init__(self, engine: Engine, settings: Settings, oauth: GoogleOAuth) -> None:
        self.engine = engine
        self.settings = settings
        self.oauth = oauth

    # -- configuration ----------------------------------------------------------------

    def _key(self) -> bytes:
        return crypto.load_key(self.settings.google_token_key_file)

    def unavailable_reason(self, tenant_slug: str | None) -> str | None:
        """Why Google cannot be used for this tenant now, or ``None``. Safe to show."""

        s = self.settings
        if not s.google_demo_tenant or not s.google_demo_account:
            return "google_not_configured"
        if tenant_slug is not None and tenant_slug != s.google_demo_tenant:
            return "tenant_not_enabled"
        try:
            client = self.oauth.client()
        except OAuthError as exc:
            return exc.code
        try:
            self._key()
        except crypto.KeyUnavailable:
            return "token_key_unavailable"
        if s.google_redirect_uri not in client.redirect_uris and not self.oauth.endpoints.fake:
            return "redirect_uri_not_registered"
        return None

    def is_operator(self, ctx: AccessContext) -> bool:
        account = (self.settings.google_demo_account or "").strip().lower()
        email = ctx.email.lower()
        if self.settings.google_signin_client_file:
            email = addresses(self.settings).get(email, "")
        if not account or email != account:
            return False
        if ctx.tenant_slug != self.settings.google_demo_tenant:
            return False
        return any(
            g.capability == Capability.TENANT_CONFIG.value and g.scope_department is None
            for g in ctx.subject.capabilities
        )

    def is_sender(self, conn: Connection, user_id: UUID, email: str) -> bool:
        """The bound Gmail sender: the designated operator account, and the user who
        authorized the current connection."""

        owner = mailbox_owner(self.settings, user_id)
        connection = load_connection(conn, owner=owner)
        if owner:
            return bool(
                connection
                and connection.status == "active"
                and connection.authorized_by == owner
                and connection.google_email
                and connection.google_email == addresses(self.settings).get(email.lower())
            )
        account = (self.settings.google_demo_account or "").strip().lower()
        return (
            connection is not None
            and connection.status == "active"
            and connection.authorized_by == user_id
            and email.lower() == account
            and connection.google_email == account
        )

    def _aad(self, tenant_id: UUID, row_id: UUID, generation: int, purpose: str) -> bytes:
        return crypto.context(tenant_id, row_id, generation, purpose)

    def _audit(
        self,
        conn: Connection,
        *,
        tenant_id: UUID,
        user_id: UUID | None,
        action: str,
        decision: str,
        reason: str,
        request_id: str | None = None,
        **details: Any,
    ) -> None:
        record_audit_event(
            conn,
            request_id=request_id,
            tenant_id=tenant_id,
            user_id=user_id,
            event_type="connector.google",
            action=action,
            decision=decision,
            reason=reason,
            details=details or None,
        )

    # -- status -------------------------------------------------------------------------

    def _replacing_drive(self, connection: GoogleConnection | None) -> bool:
        s = self.settings
        return bool(
            s.google_signin_client_file
            and s.google_drive_replace_root
            and s.google_drive_allowed_root
            and s.google_demo_account
            and connection
            and connection.status != "disconnected"
            and connection.google_email != s.google_demo_account.strip().lower()
        )

    def status(self, ctx: AccessContext) -> dict[str, Any]:
        reason = self.unavailable_reason(ctx.tenant_slug)
        operator = self.is_operator(ctx)
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            settings = load_settings(conn)
            connection = load_connection(conn) if reason != "tenant_not_enabled" else None
            owner = mailbox_owner(self.settings, ctx.user_id)
            mapped = addresses(self.settings)
            mine = mapped.get(ctx.email.lower())
            personal = load_connection(conn, owner=owner) if owner and mine and not reason else None
            docs_allowed = bool(owner and mine and self._docs_allowed(conn, ctx.user_id))
            sender = not reason and self.is_sender(conn, ctx.user_id, ctx.email)
            pending = conn.execute(
                text(
                    "SELECT service, expires_at, status, error_code FROM google_oauth_requests"
                    " WHERE actor_user_id = :u ORDER BY created_at DESC LIMIT 1"
                ),
                {"u": ctx.user_id},
            ).one_or_none()
            source = drive_source_summary(conn) if reason != "tenant_not_enabled" else None
        if self._replacing_drive(connection):
            connection, source = None, None
        show_account = operator or (sender and not owner)
        live = self.settings.gmail_live_send_enabled

        def service(name: str, connection: GoogleConnection | None) -> dict[str, Any]:
            connector = CONNECTOR_OF[name] in settings.enabled_connectors
            state = "unavailable" if reason else "disconnected"
            if connection is not None and not reason:
                if connection.status == "reconnect_required" and connection.granted(name):
                    state = "reconnect"
                elif connection.status == "active" and connection.enabled(name):
                    state = "connected"
                elif connection.status == "active" and connection.granted(name):
                    state = "disabled"
            if (
                pending is not None
                and pending.service == name
                and pending.status == "pending"
                and pending.expires_at > datetime.now(UTC)
            ):
                state = "connecting"
            out: dict[str, Any] = {
                "state": state,
                "connector_enabled": connector,
                "scope_granted": bool(connection and connection.granted(name)),
            }
            if name in WORKSPACE:
                out["can_manage"] = bool((mine if owner else operator) and connector and not reason)
                if name == "google_docs" and not docs_allowed:
                    out["can_manage"] = False
                if not out["can_manage"]:
                    out.update(state="unavailable", scope_granted=False)
                else:
                    out["account"] = (
                        mine if owner else (self.settings.google_demo_account or "").strip().lower()
                    )
                    if name == "calendar":
                        out["guests"] = (
                            [v for v in mapped.values() if v != mine]
                            if owner
                            else list(self.settings.gmail_demo_recipients)
                        )
            if name == "gmail":
                out["personal"] = bool(owner)
                out["can_manage"] = (
                    bool(mine and connector and not reason) if owner else operator and not reason
                )
                out["live_send_enabled"] = live
                out["sender"] = (
                    connection.google_email if (connection and (sender or show_account)) else None
                )
                out["can_send"] = bool(
                    sender and live and connector and state == "connected" and not reason
                )
                out["allowed_recipients"] = (
                    [v for v in mapped.values() if v != mine]
                    if owner and mine and not reason
                    else (list(self.settings.gmail_demo_recipients) if show_account else [])
                )
            return out

        last = None
        if pending is not None and pending.status == "failed" and pending.error_code:
            last = pending.error_code
        return {
            "available": reason is None,
            "unavailable_reason": reason,
            "fake_google": self.oauth.endpoints.fake,
            "can_manage": operator and reason is None,
            "account": connection.google_email if (connection and show_account) else None,
            "connection_status": connection.status if connection else "none",
            "last_error_code": (connection.last_error_code if connection else None) or last,
            "revocation_status": connection.revocation_status if connection else None,
            "connected_at": connection.connected_at.isoformat()
            if connection and connection.connected_at
            else None,
            "drive": {**service("drive", connection), "source": source},
            **{s: service(s, personal if owner else connection) for s in WORKSPACE},
            "gmail": service("gmail", personal if owner else connection),
        }

    def drive_setup_root(self, ctx: AccessContext) -> str:
        """The allowed folder the operator may set up, once Drive is connected."""

        if reason := self.unavailable_reason(ctx.tenant_slug):
            raise GoogleError(409, reason, "Google is not set up for this workspace.")
        if not self.is_operator(ctx):
            raise GoogleError(
                403, "not_google_operator", "Only the designated Google operator can do this."
            )
        root = self.settings.google_drive_allowed_root
        if not root:
            raise GoogleError(409, "drive_root_not_configured", "No Drive folder is allowed.")
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            c = load_connection(conn)
        if c is None or c.status != "active" or not c.enabled("drive") or not c.granted("drive"):
            raise GoogleError(409, "drive_not_connected", "Connect Google Drive first.")
        return root

    # -- start / callback ----------------------------------------------------------------

    @staticmethod
    def _docs_allowed(conn: Connection, actor: UUID) -> bool:
        principal = load_principal(conn, actor)
        return principal.active and operation_allowed(conn, principal, Operation.DOCS_READ)

    def start(self, ctx: AccessContext, service: str) -> dict[str, Any]:
        if service not in SERVICES:
            raise GoogleError(422, "unknown_service", "Choose a Google service.")
        if reason := self.unavailable_reason(ctx.tenant_slug):
            raise GoogleError(409, reason, "Google is not set up for this workspace.")
        owner = mailbox_owner(self.settings, ctx.user_id, service)
        account = (
            addresses(self.settings).get(ctx.email.lower())
            if owner
            else (self.settings.google_demo_account or "").strip().lower()
        )
        if not account or (not owner and not self.is_operator(ctx)):
            raise GoogleError(
                403, "not_google_operator", "This account cannot connect that service."
            )
        key = self._key()
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(24)
        verifier, challenge = pkce_pair()
        request_id = uuid.uuid4()
        expires = datetime.now(UTC) + REQUEST_TTL
        url = authorization_url(
            self.oauth.endpoints,
            self.oauth.client(),
            redirect_uri=self.settings.google_redirect_uri,
            service=service,
            state=state,
            nonce=nonce,
            challenge=challenge,
            login_hint=account,
        )
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            if service == "google_docs" and (
                not owner or not self._docs_allowed(conn, ctx.user_id)
            ):
                raise GoogleError(
                    403, "operation_not_allowed", "Personal Docs access is unavailable."
                )
            # The request completes only while the connection keeps this generation: a full
            # disconnect after it started bumps the generation, so a late callback cannot
            # restore the connection.
            if service in WORKSPACE and service not in load_settings(conn).enabled_connectors:
                raise GoogleError(403, "connector_disabled", "Connector disabled.")
            if (
                service == "gmail"
                and owner
                and "gmail" not in load_settings(conn).enabled_connectors
            ):
                raise GoogleError(403, "gmail_connector_disabled", "Gmail is disabled.")
            current = load_connection(conn, owner=owner)
            sealed = crypto.seal(
                key,
                json.dumps(
                    {
                        "verifier": verifier,
                        "nonce": nonce,
                        "generation": current.generation if current else 0,
                    }
                ),
                self._aad(ctx.tenant_id, request_id, 1, "oauth_request"),
            )
            # One pending request per operator: an older one can no longer complete.
            conn.execute(
                text(
                    "UPDATE google_oauth_requests SET status = 'expired',"
                    " error_code = 'superseded', finished_at = clock_timestamp()"
                    " WHERE actor_user_id = :u AND status = 'pending'"
                ),
                {"u": ctx.user_id},
            )
            conn.execute(
                text(
                    "INSERT INTO google_oauth_requests (id, tenant_id, state_sha256,"
                    " actor_user_id, session_id, service, sealed, expires_at)"
                    " VALUES (:id, :t, :s, :u, :sess, :svc, :sealed, :exp)"
                ),
                {
                    "id": request_id,
                    "t": ctx.tenant_id,
                    "s": state_sha256(state),
                    "u": ctx.user_id,
                    "sess": ctx.session_id,
                    "svc": service,
                    "sealed": sealed,
                    "exp": expires,
                },
            )
            self._audit(
                conn,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="google.connect",
                decision="info",
                reason="authorization_started",
                request_id=ctx.request_id,
                service=service,
            )
        return {
            "authorization_url": url,
            "request_id": str(request_id),
            "expires_at": expires.isoformat(),
        }

    def callback(self, state: str | None, code: str | None, error: str | None) -> str:
        """Complete a pending request. Returns a safe outcome code ("connected" on
        success). Never raises with secret detail."""

        if not state or len(state) > 200:
            return "invalid_state"
        with contextless_transaction(self.engine) as conn:
            found = conn.execute(
                text("SELECT tenant_id, id FROM google_oauth_request_lookup(:s)"),
                {"s": state_sha256(state)},
            ).one_or_none()
        if found is None:
            return "invalid_state"  # unknown, used, expired or another deployment's
        tenant_id, request_id = found.tenant_id, found.id
        with tenant_transaction(self.engine, tenant_id) as conn:
            req = conn.execute(
                text(
                    "SELECT id, actor_user_id, session_id, service, sealed, status, expires_at"
                    " FROM google_oauth_requests WHERE id = :id FOR UPDATE"
                ),
                {"id": request_id},
            ).one()
            if req.status != "pending":
                return "invalid_state"
            previous = (
                load_connection(conn, lock=True)
                if req.service == "drive" and self.settings.google_drive_replace_root
                else None
            )
            outcome = self._complete(conn, tenant_id, req, code, error)
            conn.execute(
                text(
                    "UPDATE google_oauth_requests SET status = :st, error_code = :e,"
                    " finished_at = clock_timestamp() WHERE id = :id"
                ),
                {
                    "st": "completed" if outcome == "connected" else "failed",
                    "e": None if outcome == "connected" else outcome,
                    "id": request_id,
                },
            )
            self._audit(
                conn,
                tenant_id=tenant_id,
                user_id=req.actor_user_id,
                action="google.connect",
                decision="allow" if outcome == "connected" else "deny",
                reason=outcome,
                service=req.service,
            )
        # Only revoke after the new grant and the verified folder switch commit.
        if (
            outcome == "connected"
            and previous
            and self._replacing_drive(previous)
            and self._revoke_grant(previous) != "revoked"
        ):
            logger.warning("previous_drive_grant_revocation_failed")
        return outcome

    def _revoke_grant(self, c: GoogleConnection) -> str:
        if c.refresh_token_sealed is None:
            return "not_attempted"
        try:
            token = crypto.open_sealed(
                self._key(),
                c.refresh_token_sealed,
                self._aad(c.tenant_id, c.id, c.generation, "refresh"),
            )
            return "revoked" if self.oauth.revoke(token) else "failed"
        except (crypto.KeyUnavailable, crypto.SealBroken):
            return "failed"

    def _matches_login(
        self, conn: Connection, owner: UUID, subject: str, email: str, service: str
    ) -> bool:
        identity = conn.execute(
            text(
                "SELECT u.email, i.google_subject FROM users u JOIN google_signin_identities i"
                " ON i.user_id = u.id AND i.tenant_id = u.tenant_id WHERE u.id = :owner"
            ),
            {"owner": owner},
        ).one_or_none()
        return not (
            not identity
            or identity.google_subject != subject
            or addresses(self.settings).get(identity.email.lower()) != email
            or CONNECTOR_OF[service] not in load_settings(conn).enabled_connectors
        )

    def _grant_problem(
        self, conn: Connection, req: Any, tokens: TokenResponse, email: str, subject: str
    ) -> str | None:
        account = (self.settings.google_demo_account or "").strip().lower()
        if self.settings.google_signin_client_file and not self._matches_login(
            conn, req.actor_user_id, subject, email, req.service
        ):
            return "account_mismatch"
        if mailbox_owner(self.settings, req.actor_user_id, req.service):
            account = email
        if email != account or unexpected_scopes(tokens.scopes):
            # Never keep, and do not leave behind, a grant from the wrong account or with
            # any scope outside the allowlist (best effort; nothing is stored).
            self.oauth.revoke(tokens.refresh_token or tokens.access_token)
            return "account_mismatch" if email != account else "unexpected_scope"
        if not required_scopes(req.service).issubset(tokens.scopes):
            return "scope_not_granted"
        return None

    def _complete(  # noqa: PLR0915 - ordered consent checks and atomic grant update
        self, conn: Connection, tenant_id: UUID, req: Any, code: str | None, error: str | None
    ) -> str:
        if req.expires_at <= datetime.now(UTC):
            return "state_expired"
        if error:
            return "access_denied" if error == "access_denied" else "authorization_failed"
        if not code or len(code) > 2048:
            return "authorization_failed"
        session = conn.execute(
            text(
                "SELECT 1 FROM sessions s JOIN users u ON u.tenant_id = s.tenant_id"
                " AND u.id = s.user_id WHERE s.id = :sid AND s.user_id = :u"
                " AND s.revoked_at IS NULL AND s.expires_at > now() AND u.status = 'active'"
            ),
            {"sid": req.session_id, "u": req.actor_user_id},
        ).scalar()
        if session is None:
            return "session_ended"
        key = self._key()
        try:
            secrets_ = json.loads(
                crypto.open_sealed(
                    key, bytes(req.sealed), self._aad(tenant_id, req.id, 1, "oauth_request")
                )
            )
        except crypto.SealBroken:
            return "invalid_state"
        # Locked before the exchange (request row, then connection: the order disconnect
        # uses too). A disconnect since the request started means it is stale: the code is
        # never exchanged and nothing is stored.
        owner = mailbox_owner(self.settings, req.actor_user_id, req.service)
        if req.service == "google_docs" and (
            not owner or not self._docs_allowed(conn, req.actor_user_id)
        ):
            return "connector_disabled"
        connection = load_connection(conn, owner=owner, lock=True)
        started = secrets_.get("generation")
        if not isinstance(started, int) or started != (connection.generation if connection else 0):
            return "superseded"
        try:
            tokens = self.oauth.exchange(code, str(secrets_["verifier"]))
            subject, email = self.oauth.verify_id_token(tokens.id_token, str(secrets_["nonce"]))
        except crypto.SealBroken:
            return "invalid_state"
        except OAuthError as exc:
            logger.warning("google_callback_failed", extra={"code": exc.code})
            return exc.code
        if req.service in WORKSPACE and req.service not in load_settings(conn).enabled_connectors:
            return "connector_disabled"
        if problem := self._grant_problem(conn, req, tokens, email, subject):
            return problem
        if req.service == "drive" and connection and self._replacing_drive(connection):
            if not tokens.refresh_token or not retire_verified_source(
                conn,
                self.oauth.drive_for_transfer(tokens.access_token),
                self.settings.google_drive_replace_root,
                self.settings.google_drive_allowed_root or "",
                email,
            ):
                return "drive_transfer_unverified"
            connection = replace(connection, status="disconnected")
        if connection is not None and connection.status != "disconnected":
            if connection.google_subject != subject:
                return "account_mismatch"  # replacing the account needs a full disconnect
            refresh = tokens.refresh_token
            if refresh is None:
                if connection.refresh_token_sealed is None:
                    return "missing_refresh_token"
                # Google omitted it for the same verified grant: keep the stored one.
                refresh = crypto.open_sealed(
                    key,
                    connection.refresh_token_sealed,
                    self._aad(tenant_id, connection.id, connection.generation, "refresh"),
                )
            row_id, generation = connection.id, connection.generation
            # A personal Gmail disconnect may leave another service connected.
            # Never revive queued mail approved before that disconnect.
            if owner and req.service == "gmail" and not connection.gmail_enabled:
                generation += 1
            # Google lists every scope of the grant (include_granted_scopes): what it no
            # longer reports is no longer held, so it is not kept.
            scopes = sorted(tokens.scopes)
            drive = connection.drive_enabled if connection.status == "active" else False
            gmail = connection.gmail_enabled if connection.status == "active" else False
        else:
            if tokens.refresh_token is None:
                return "missing_refresh_token"
            refresh = tokens.refresh_token
            row_id = connection.id if connection else uuid.uuid4()
            generation = (connection.generation + 1) if connection else 1
            scopes = sorted(tokens.scopes)
            drive = gmail = False
        if req.service == "drive":
            drive = True
        elif req.service == "gmail":
            gmail = True
        values = {
            "id": row_id,
            "t": tenant_id,
            "sub": subject,
            "email": email,
            "by": req.actor_user_id,
            "scopes": scopes,
            "drive": drive and DRIVE in scopes,
            "gmail": gmail and GMAIL in scopes,
            **{
                s: bool(
                    required_scopes(s).issubset(scopes)
                    and (
                        req.service == s
                        or (connection and connection.status == "active" and connection.enabled(s))
                    )
                )
                for s in WORKSPACE
            },
            "gen": generation,
            "refresh": crypto.seal(
                key, refresh, self._aad(tenant_id, row_id, generation, "refresh")
            ),
            "access": crypto.seal(
                key, tokens.access_token, self._aad(tenant_id, row_id, generation, "access")
            ),
            "exp": datetime.now(UTC) + timedelta(seconds=max(60, tokens.expires_in)),
            "fp": crypto.fingerprint(key),
        }
        conn.execute(
            grant_sql(
                conn,
                owner,
                """
                INSERT INTO google_connections (id, tenant_id, status, google_subject,
                    google_email, authorized_by, granted_scopes, drive_enabled, gmail_enabled,
                    google_docs_enabled, sheets_enabled, calendar_enabled, generation,
                    refresh_token_sealed, access_token_sealed,
                    access_token_expires_at, key_fingerprint, connected_at, last_refreshed_at)
                VALUES (:id, :t, 'active', :sub, :email, :by, :scopes, :drive, :gmail,
                        :google_docs, :sheets,
                        :calendar, :gen,
                        :refresh, :access, :exp, :fp, clock_timestamp(), clock_timestamp())
                ON CONFLICT (tenant_id) DO UPDATE SET
                    status = 'active', google_subject = EXCLUDED.google_subject,
                    google_email = EXCLUDED.google_email, authorized_by = EXCLUDED.authorized_by,
                    granted_scopes = EXCLUDED.granted_scopes,
                    drive_enabled = EXCLUDED.drive_enabled,
                    google_docs_enabled=EXCLUDED.google_docs_enabled,
                    sheets_enabled=EXCLUDED.sheets_enabled,
                    calendar_enabled=EXCLUDED.calendar_enabled,
                    gmail_enabled = EXCLUDED.gmail_enabled, generation = EXCLUDED.generation,
                    refresh_token_sealed = EXCLUDED.refresh_token_sealed,
                    access_token_sealed = EXCLUDED.access_token_sealed,
                    access_token_expires_at = EXCLUDED.access_token_expires_at,
                    key_fingerprint = EXCLUDED.key_fingerprint, last_error_code = NULL,
                    revocation_status = NULL, disconnected_at = NULL,
                    connected_at = COALESCE(google_connections.connected_at, clock_timestamp()),
                    last_refreshed_at = clock_timestamp(), updated_at = clock_timestamp()
                """,
            ),
            values,
        )
        return "connected"

    # -- tokens ---------------------------------------------------------------------------

    def access_token(  # noqa: PLR0915 - one serialized refresh lifecycle
        self, tenant_id: UUID, service: str, user_id: UUID | None = None
    ) -> AccessToken:
        """A current access token for ``service``, refreshed under the row lock."""

        try:
            key = self._key()
        except crypto.KeyUnavailable as exc:
            raise GoogleUnavailable("token_key_unavailable") from exc
        if user_id is None and (
            service in WORKSPACE or (service == "gmail" and self.settings.google_signin_client_file)
        ):
            raise GoogleUnavailable(
                "gmail_sender_not_authorized" if service == "gmail" else "missing_workspace_actor"
            )
        owner = mailbox_owner(self.settings, user_id, service) if user_id else None
        if service == "google_docs" and not owner:
            raise GoogleUnavailable("missing_workspace_actor")
        failure: str | None = None
        with tenant_transaction(self.engine, tenant_id) as conn:
            c = load_connection(conn, owner=owner, lock=True)
            if (
                c is None
                or c.status != "active"
                or (service == "drive" and self._replacing_drive(c))
            ):
                raise GoogleUnavailable("google_not_connected")
            if service == "google_docs" and (
                not owner
                or not self._matches_login(
                    conn, owner, c.google_subject or "", c.google_email or "", service
                )
            ):
                raise GoogleUnavailable("account_mismatch")
            if not c.enabled(service) or not c.granted(service):
                raise GoogleUnavailable(f"google_{service}_disabled")
            assert c.google_email is not None and c.refresh_token_sealed is not None  # noqa: S101
            if (
                c.access_token_sealed is not None
                and c.access_token_expires_at is not None
                and c.access_token_expires_at > datetime.now(UTC) + timedelta(seconds=60)
            ):
                try:
                    token = crypto.open_sealed(
                        key,
                        c.access_token_sealed,
                        self._aad(tenant_id, c.id, c.generation, "access"),
                    )
                    return AccessToken(token, c.generation, c.google_email)
                except crypto.SealBroken:
                    pass  # refresh below
            try:
                refresh = crypto.open_sealed(
                    key, c.refresh_token_sealed, self._aad(tenant_id, c.id, c.generation, "refresh")
                )
                tokens = self.oauth.refresh(refresh)
            except crypto.SealBroken:
                failure = "token_key_changed"
            except OAuthError as exc:
                if exc.code not in ("invalid_grant", "token_rejected"):
                    raise GoogleUnavailable(exc.code) from exc  # transient: keep the state
                failure = exc.code
            if failure is not None:
                conn.execute(
                    grant_sql(
                        conn,
                        owner,
                        "UPDATE google_connections SET status = 'reconnect_required',"
                        " access_token_sealed = NULL, access_token_expires_at = NULL,"
                        " last_error_code = :e, updated_at = clock_timestamp()",
                    ),
                    {"e": failure},
                )
                self._audit(
                    conn,
                    tenant_id=tenant_id,
                    user_id=None,
                    action="google.refresh",
                    decision="deny",
                    reason=failure,
                )
            elif not tokens.scopes:
                # Google always reports the grant's scopes; without them the token cannot be
                # checked, so it is not used (transient: the stored state is kept).
                raise GoogleUnavailable("scope_not_reported")
            elif unexpected_scopes(tokens.scopes):
                failure = "unexpected_scope"  # a broader grant than asked: never use it
                self.oauth.revoke(refresh)
                conn.execute(
                    grant_sql(
                        conn,
                        owner,
                        "UPDATE google_connections SET status = 'reconnect_required',"
                        " access_token_sealed = NULL, access_token_expires_at = NULL,"
                        " refresh_token_sealed = NULL, granted_scopes = '{}',"
                        " drive_enabled = false, gmail_enabled = false,"
                        " google_docs_enabled=false, sheets_enabled=false, calendar_enabled=false,"
                        " last_error_code = :e, updated_at = clock_timestamp()",
                    ),
                    {"e": failure},
                )
                self._audit(
                    conn,
                    tenant_id=tenant_id,
                    user_id=None,
                    action="google.refresh",
                    decision="deny",
                    reason=failure,
                )
            else:
                # The refresh response is the current grant: a scope removed at Google is
                # dropped here and its service switched off, not kept from the old grant.
                held = required_scopes(service).issubset(tokens.scopes)
                conn.execute(
                    grant_sql(
                        conn,
                        owner,
                        "UPDATE google_connections SET access_token_sealed = :a,"
                        " access_token_expires_at = :exp, granted_scopes = :scopes,"
                        " drive_enabled = drive_enabled AND :drive,"
                        " gmail_enabled = gmail_enabled AND :gmail,"
                        " google_docs_enabled = google_docs_enabled AND :google_docs,"
                        " sheets_enabled = sheets_enabled AND :sheets,"
                        " calendar_enabled = calendar_enabled AND :calendar,"
                        " last_refreshed_at = clock_timestamp(),"
                        " last_error_code = :e, updated_at = clock_timestamp()",
                    ),
                    {
                        "a": crypto.seal(
                            key,
                            tokens.access_token,
                            self._aad(tenant_id, c.id, c.generation, "access"),
                        ),
                        "exp": datetime.now(UTC) + timedelta(seconds=max(60, tokens.expires_in)),
                        "scopes": sorted(tokens.scopes),
                        "drive": DRIVE in tokens.scopes,
                        "gmail": GMAIL in tokens.scopes,
                        **{s: required_scopes(s).issubset(tokens.scopes) for s in WORKSPACE},
                        "e": None if held else "scope_not_granted",
                    },
                )
                if held:
                    return AccessToken(tokens.access_token, c.generation, c.google_email)
                failure = "scope_not_granted"
        if failure == "scope_not_granted":
            raise GoogleUnavailable("scope_not_granted")
        raise GoogleUnavailable("google_reconnect_required")

    def mark_reconnect(self, tenant_id: UUID, code: str, user_id: UUID | None = None) -> None:
        """A definitive authorization failure from a Google API (401/403)."""

        owner = mailbox_owner(self.settings, user_id) if user_id else None
        with tenant_transaction(self.engine, tenant_id) as conn:
            conn.execute(
                grant_sql(
                    conn,
                    owner,
                    "UPDATE google_connections SET status = 'reconnect_required',"
                    " access_token_sealed = NULL, access_token_expires_at = NULL,"
                    " last_error_code = :e, updated_at = clock_timestamp()"
                    " WHERE status = 'active'",
                ),
                {"e": code},
            )

    # -- disconnect -----------------------------------------------------------------------

    def disconnect(self, ctx: AccessContext, service: str) -> dict[str, Any]:
        if service not in (*SERVICES, "all"):
            raise GoogleError(422, "unknown_service", "Choose a Google service or all.")
        owner = mailbox_owner(self.settings, ctx.user_id, service)
        if not owner and (service == "google_docs" or not self.is_operator(ctx)):
            raise GoogleError(
                403, "not_google_operator", "Only the designated Google operator can disconnect."
            )
        revocation: str | None = None
        with tenant_transaction(self.engine, ctx.tenant_id, ctx.user_id) as conn:
            # First, before the connection lock (the order callbacks use): a sign-in started
            # before this disconnect can no longer complete. A callback already completing
            # holds its request row, so this waits for it and the disconnect below wins.
            conn.execute(
                text(
                    "UPDATE google_oauth_requests SET status = 'expired',"
                    " error_code = 'disconnected', finished_at = clock_timestamp()"
                    " WHERE status = 'pending' AND actor_user_id = :actor"
                ),
                {"actor": ctx.user_id},
            )
            c = load_connection(conn, owner=owner, lock=True)
            if c is None or c.status == "disconnected":
                service = "none"
            if service in ("drive", "all"):
                invalidate_oauth_sources(conn, "google_drive_disabled")
            if service in ("calendar", "all"):
                conn.execute(text("UPDATE calendar_drafts SET state='failed' WHERE state='draft'"))
            last_personal = (
                owner and c and not any(c.enabled(s) for s in (*WORKSPACE, "gmail") if s != service)
            )
            if (service == "all" or last_personal) and c is not None and service != "none":
                # Revoking a shared Google grant could also revoke the operator's Drive.
                shared = load_connection(conn) if owner else None
                revocation = (
                    "not_attempted"
                    if shared
                    and shared.status == "active"
                    and shared.google_subject == c.google_subject
                    else self._revoke_grant(c)
                )
                conn.execute(
                    grant_sql(
                        conn,
                        owner,
                        "UPDATE google_connections SET status = 'disconnected',"
                        " drive_enabled = false, gmail_enabled = false,"
                        " google_docs_enabled=false, sheets_enabled=false, calendar_enabled=false,"
                        " refresh_token_sealed = NULL, access_token_sealed = NULL,"
                        " access_token_expires_at = NULL, generation = generation + 1,"
                        " granted_scopes = '{}', revocation_status = :r,"
                        " disconnected_at = clock_timestamp(), updated_at = clock_timestamp()",
                    ),
                    {"r": revocation},
                )
            elif service in SERVICES:
                column = f"{service}_enabled"
                conn.execute(
                    grant_sql(
                        conn,
                        owner,
                        f"UPDATE google_connections SET {column} = false,"  # noqa: S608 - fixed
                        " updated_at = clock_timestamp()",
                    )
                )
            if service == "none":
                return self.status(ctx)
            self._audit(
                conn,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                action="google.disconnect",
                decision="info",
                reason=f"disconnected_{service}",
                request_id=ctx.request_id,
                revocation=revocation,
            )
        return self.status(ctx)


DRIVE = SERVICE_SCOPES["drive"]
GMAIL = SERVICE_SCOPES["gmail"]


def invalidate_oauth_sources(conn: Connection, reason: str) -> None:
    """Fence out every running sync of an OAuth source and deny its content until a new
    verified sync (as an admin policy change does, ADR 0401 item 9)."""

    conn.execute(
        text(
            "UPDATE connector_sources SET policy_version = policy_version + 1,"
            " claim_run_id = NULL, sync_claimed_until = NULL,"
            " permissions_current = false, last_error_code = :r, updated_at = now()"
            " WHERE auth_mode = 'google_oauth' AND status <> 'deleted'"
        ),
        {"r": reason},
    )


def drive_source_summary(conn: Connection) -> dict[str, Any] | None:
    """The OAuth demo source's states: connection, source and indexing are separate."""

    row = conn.execute(
        text(
            """
            SELECT s.id, s.name, s.status, s.permissions_current, s.last_verified_sync_at,
                   s.last_sync_status, s.last_error_code, s.connection_generation,
                   (SELECT count(*) FROM drive_items i JOIN documents d
                       ON d.tenant_id = i.tenant_id AND d.id = i.document_id
                     WHERE i.source_id = s.id AND i.state = 'active' AND d.deleted_at IS NULL
                       AND d.active_generation IS NOT NULL) AS indexed,
                   (SELECT count(*) FROM drive_items i WHERE i.source_id = s.id
                       AND i.state IN ('unsupported', 'permissions_unknown')) AS skipped,
                   (SELECT count(*) FROM connector_sync_runs r WHERE r.source_id = s.id
                       AND r.status IN ('queued', 'running')) AS pending_runs,
                   (s.last_verified_sync_at IS NOT NULL AND s.last_verified_sync_at
                       > now() - make_interval(secs => ts.max_staleness_seconds)) AS fresh
              FROM connector_sources s LEFT JOIN tenant_settings ts ON ts.tenant_id = s.tenant_id
             WHERE s.auth_mode = 'google_oauth' AND s.status <> 'deleted'
             ORDER BY s.created_at LIMIT 1
            """
        )
    ).one_or_none()
    if row is None:
        return None
    if row.pending_runs:
        state = "sync_pending"
    elif row.status != "active":
        state = row.status
    elif row.permissions_current and row.fresh:
        state = "ready" if row.indexed else "empty"
    elif row.last_sync_status == "failed":
        state = "error"
    else:
        state = "resync_required"
    return {
        "source_id": str(row.id),
        "name": row.name,
        "state": state,
        "last_verified_sync_at": row.last_verified_sync_at.isoformat()
        if row.last_verified_sync_at
        else None,
        "last_error_code": row.last_error_code,
        "indexed": int(row.indexed),
        "skipped": int(row.skipped),
    }
