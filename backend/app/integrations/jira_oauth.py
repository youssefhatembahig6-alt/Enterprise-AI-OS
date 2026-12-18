"""Personal Jira Cloud authorization: Atlassian OAuth 2.0 (3LO), consultant PR 4.

Flow (each employee connects their own Atlassian account):

1. ``start`` checks the tenant switch and the read policy, then stores a one-use request
   (the state's SHA-256, the employee, their sign-in session, the connection generation
   and a 10-minute expiry) and returns Atlassian's consent URL. An older pending request
   of the same employee can no longer complete.
2. ``callback`` (unauthenticated; Atlassian redirects the browser here) finds the request
   by its state through a narrow lookup function, then, under row-level security and the
   request's row lock: refuses an expired, used or superseded request, an ended session,
   a disabled connector or a removed permission; exchanges the code; refuses a grant with
   scopes beyond the read scopes asked for; verifies the account with ``/me``; lists the
   accessible sites. It stores the account and the sites and the sealed tokens. No site
   is used until the employee chooses one (``select_site``).
3. Reads need an administrator-approved mapping from the employee to exactly the account
   ``/me`` verified (policy layer 5), and re-check it before every page.
4. ``access_token`` refreshes under the connection's row lock, so two concurrent reads
   refresh once. Atlassian rotates refresh tokens: the new one replaces the old in the
   same transaction. A refused refresh (``invalid_grant``) or a different ``/me`` account
   ends the connection (``expired``, new generation, tokens erased): reconnect.

Nothing here logs or returns a code, token, state or client secret.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy import Connection, text

from app.db.engine import contextless_transaction, tenant_transaction
from app.integrations.contracts import Operation, Provider
from app.integrations.http import Deadline, ProviderError, ProviderHttp
from app.integrations.policy import load_connection, load_principal, operation_allowed
from app.integrations.secrets import SecretMissing, aad, jira_client
from app.repositories.audit import record_audit_event
from app.tenancy.config import load_settings

if TYPE_CHECKING:
    from app.integrations.service import Caller, IntegrationService
    from app.security.context import AccessContext

logger = logging.getLogger("eaios.integrations.jira")

AUTH_ORIGIN = "https://auth.atlassian.com"
API_ORIGIN = "https://api.atlassian.com"
# Read-only: Jira issues, the account's own profile, and a refresh token.
SCOPES = ("read:jira-work", "read:me", "offline_access")
REQUEST_TTL = timedelta(minutes=10)
REFRESH_MARGIN = timedelta(seconds=60)
MAX_SITES = 10
SITE_URL = re.compile(r"^https://[a-z0-9][a-z0-9-]{0,62}\.atlassian\.net$")
CLOUD_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ACCOUNT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{5,127}$")


class OAuthFailed(Exception):
    """``definitive``: the grant itself is refused (reconnect). Otherwise transient."""

    def __init__(self, code: str, *, definitive: bool) -> None:
        super().__init__(code)
        self.code = code
        self.definitive = definitive


class JiraUnavailable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Tokens:
    access: str
    refresh: str
    expires_in: int
    scopes: frozenset[str]


def state_sha256(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


class AtlassianOAuth:
    """The four Atlassian calls, each at a fixed origin and path."""

    def __init__(self, service: IntegrationService) -> None:
        self.service = service

    def _http(self, origin: str) -> ProviderHttp:
        s = self.service.settings
        return ProviderHttp(
            origin,
            transport=self.service.transport,
            allow_local_http=False,
            max_bytes=min(s.integration_max_response_bytes, 256_000),
        )

    def _deadline(self) -> Deadline:
        return Deadline.start(self.service._budget())

    def authorization_url(self, state: str) -> str:
        client_id, _ = jira_client(self.service.settings)
        query = urlencode(
            {
                "audience": "api.atlassian.com",
                "client_id": client_id,
                "scope": " ".join(SCOPES),
                "redirect_uri": self.service.settings.jira_redirect_uri,
                "state": state,
                "response_type": "code",
                "prompt": "consent",
            }
        )
        return f"{AUTH_ORIGIN}/authorize?{query}"

    def _token(self, body: dict[str, str], *, refresh_expected: bool) -> Tokens:
        client_id, client_secret = jira_client(self.service.settings)
        try:
            raw = self._http(AUTH_ORIGIN).request(
                "POST",
                "/oauth/token",
                deadline=self._deadline(),
                json_body={**body, "client_id": client_id, "client_secret": client_secret},
                retry=False,  # a code or rotating refresh token is single-use
            )
        except ProviderError as exc:
            definitive = exc.status in (400, 401, 403)
            raise OAuthFailed(
                "invalid_grant" if definitive else exc.code, definitive=definitive
            ) from exc
        if not isinstance(raw, dict):
            raise OAuthFailed("invalid_response", definitive=False)
        access, refresh = raw.get("access_token"), raw.get("refresh_token")
        expires = raw.get("expires_in")
        if not isinstance(access, str) or not access or not isinstance(expires, int):
            raise OAuthFailed("invalid_response", definitive=False)
        if not isinstance(refresh, str) or not refresh:
            if refresh_expected:
                raise OAuthFailed("no_refresh_token", definitive=True)
            refresh = ""
        scopes = frozenset(str(raw.get("scope") or "").split())
        return Tokens(access, refresh, expires, scopes)

    def exchange(self, code: str) -> Tokens:
        return self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.service.settings.jira_redirect_uri,
            },
            refresh_expected=True,
        )

    def refresh(self, refresh_token: str) -> Tokens:
        return self._token(
            {"grant_type": "refresh_token", "refresh_token": refresh_token},
            refresh_expected=True,
        )

    def _get(self, token: str, path: str) -> Any:
        try:
            return self._http(API_ORIGIN).request(
                "GET", path, deadline=self._deadline(), headers={"Authorization": f"Bearer {token}"}
            )
        except ProviderError as exc:
            definitive = exc.status in (401, 403)
            raise OAuthFailed(
                "invalid_grant" if definitive else exc.code, definitive=definitive
            ) from exc

    def me(self, token: str) -> tuple[str, str]:
        raw = self._get(token, "/me")
        account = raw.get("account_id") if isinstance(raw, dict) else None
        if not isinstance(account, str) or not ACCOUNT_ID.fullmatch(account):
            raise OAuthFailed("invalid_response", definitive=False)
        label = str(raw.get("email") or raw.get("name") or "Atlassian account")[:200]
        return account, label

    def sites(self, token: str) -> list[dict[str, str]]:
        """Jira sites this grant can read. Malformed entries are dropped, not repaired."""

        raw = self._get(token, "/oauth/token/accessible-resources")
        if not isinstance(raw, list):
            raise OAuthFailed("invalid_response", definitive=False)
        out: list[dict[str, str]] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            cloud, url = str(entry.get("id", "")), str(entry.get("url", "")).rstrip("/")
            scopes = entry.get("scopes") or []
            if (
                CLOUD_ID.fullmatch(cloud)
                and SITE_URL.fullmatch(url)
                and isinstance(scopes, list)
                and "read:jira-work" in scopes
                and cloud not in {s["cloud_id"] for s in out}
            ):
                out.append(
                    {
                        "cloud_id": cloud,
                        "site_url": url,
                        "name": str(entry.get("name") or url.removeprefix("https://"))[:80],
                    }
                )
        return out[:MAX_SITES]


class JiraConnect:
    """Start, callback, site choice and token lifecycle for personal Jira connections."""

    def __init__(self, service: IntegrationService) -> None:
        self.service = service
        self.oauth = AtlassianOAuth(service)

    # -- helpers ---------------------------------------------------------------------

    def _now(self) -> datetime:
        return self.service.clock()

    def _audit(
        self,
        conn: Connection,
        tenant_id: UUID,
        user_id: UUID | None,
        reason: str,
        decision: str,
        request_id: str | None = None,
        action: str = "integration.connect",
    ) -> None:
        record_audit_event(
            conn,
            request_id=request_id,
            tenant_id=tenant_id,
            user_id=user_id,
            event_type=action,
            action=action,
            decision=decision,
            reason=reason,
            details={"provider": "jira"},
        )

    def configured(self) -> bool:
        s = self.service.settings
        return bool(s.jira_client_file and s.integration_token_key_file)

    # -- start -----------------------------------------------------------------------

    def start(self, ctx: AccessContext) -> dict[str, Any]:
        from app.integrations.service import IntegrationError, denied  # noqa: PLC0415

        if not self.configured():
            raise IntegrationError(503, "not_configured", "Jira is not set up on this server.")
        state = secrets.token_urlsafe(32)
        try:
            url = self.oauth.authorization_url(state)
            self.service._sealer.fingerprint()  # the token key must open before consent
        except SecretMissing as exc:
            raise IntegrationError(
                503, "not_configured", "The server configuration for Jira is incomplete."
            ) from exc
        expires = self._now() + REQUEST_TTL
        request_id = uuid.uuid4()
        with self.service._tx(ctx) as conn:
            if Provider.JIRA.value not in load_settings(conn).enabled_connectors:
                raise denied("disabled")
            principal = load_principal(conn, ctx.user_id)
            if not principal.active or not operation_allowed(
                conn, principal, Operation.JIRA_SEARCH
            ):
                raise denied("operation_not_allowed")
            current = load_connection(conn, Provider.JIRA, ctx.user_id)
            conn.execute(
                text(
                    "UPDATE jira_oauth_requests SET status = 'expired',"
                    " error_code = 'superseded', finished_at = clock_timestamp()"
                    " WHERE actor_user_id = :u AND status = 'pending'"
                ),
                {"u": ctx.user_id},
            )
            conn.execute(
                text(
                    "INSERT INTO jira_oauth_requests (id, tenant_id, state_sha256,"
                    " actor_user_id, session_id, generation, created_at, expires_at)"
                    " VALUES (:id, :t, :s, :u, :sess, :g, :now, :exp)"
                ),
                {
                    "id": request_id,
                    "t": ctx.tenant_id,
                    "s": state_sha256(state),
                    "u": ctx.user_id,
                    "sess": ctx.session_id,
                    "g": current.generation if current else 0,
                    "now": self._now(),
                    "exp": expires,
                },
            )
            self._audit(
                conn, ctx.tenant_id, ctx.user_id, "authorization_started", "info", ctx.request_id
            )
        return {
            "authorization_url": url,
            "request_id": str(request_id),
            "expires_at": expires.isoformat(),
        }

    # -- callback --------------------------------------------------------------------

    def callback(self, state: str | None, code: str | None, error: str | None) -> str:
        """Complete one pending request. Returns a safe outcome code ("connected" or
        "choose_site" on success). Never raises with secret detail."""

        if not state or len(state) > 200:
            return "invalid_state"
        with contextless_transaction(self.service.engine) as conn:
            found = conn.execute(
                text("SELECT tenant_id, id FROM jira_oauth_request_lookup(:s)"),
                {"s": state_sha256(state)},
            ).one_or_none()
        if found is None:
            return "invalid_state"  # unknown, used, expired or another deployment's
        tenant_id, request_id = found.tenant_id, found.id
        with tenant_transaction(self.service.engine, tenant_id) as conn:
            req = conn.execute(
                text(
                    "SELECT id, actor_user_id, session_id, generation, status, expires_at"
                    " FROM jira_oauth_requests WHERE id = :id FOR UPDATE"
                ),
                {"id": request_id},
            ).one()
            if req.status != "pending":
                return "invalid_state"
            try:
                outcome = self._complete(conn, tenant_id, req, code, error)
            except SecretMissing:
                outcome = "not_configured"
            ok = outcome in ("connected", "choose_site")
            conn.execute(
                text(
                    "UPDATE jira_oauth_requests SET status = :st, error_code = :e,"
                    " finished_at = clock_timestamp() WHERE id = :id"
                ),
                {
                    "st": "completed" if ok else "failed",
                    "e": None if ok else outcome,
                    "id": request_id,
                },
            )
            self._audit(conn, tenant_id, req.actor_user_id, outcome, "allow" if ok else "deny")
        return outcome

    def _complete(
        self, conn: Connection, tenant_id: UUID, req: Any, code: str | None, error: str | None
    ) -> str:
        if req.expires_at <= self._now():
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
        if Provider.JIRA.value not in load_settings(conn).enabled_connectors:
            return "connector_disabled"
        principal = load_principal(conn, req.actor_user_id)
        if not principal.active or not operation_allowed(conn, principal, Operation.JIRA_SEARCH):
            return "operation_not_allowed"
        # Locked before the exchange: a disconnect or another connect since the start
        # makes this request stale, and the code is never exchanged.
        current = load_connection(conn, Provider.JIRA, req.actor_user_id, for_update=True)
        if (current.generation if current else 0) != req.generation:
            return "superseded"
        try:
            tokens = self.oauth.exchange(code)
            if not tokens.scopes or not tokens.scopes <= set(SCOPES):
                return "unexpected_scope"  # a broader (or unreported) grant is never used
            if "read:jira-work" not in tokens.scopes:
                return "scope_not_granted"
            account_id, label = self.oauth.me(tokens.access)
            sites = self.oauth.sites(tokens.access)
        except OAuthFailed as exc:
            logger.warning("jira_callback_failed", extra={"code": exc.code})
            return "authorization_failed" if exc.definitive else "provider_unavailable"
        if not sites:
            return "no_jira_site"
        taken = conn.execute(
            text(
                "SELECT 1 FROM integration_connections WHERE provider = 'jira'"
                " AND external_identity = :i AND owner_user_id <> :u AND state <> 'disconnected'"
            ),
            {"i": account_id, "u": req.actor_user_id},
        ).first()
        if taken is not None:
            return "account_in_use"
        previous_site = (current.metadata or {}).get("cloud_id") if current else None
        keep = (
            current is not None
            and current.external_identity == account_id
            and previous_site in {s["cloud_id"] for s in sites}
        )
        chosen = next((s for s in sites if keep and s["cloud_id"] == previous_site), None)
        metadata = {
            "sites": sites,
            "cloud_id": chosen["cloud_id"] if chosen else None,
            "site_url": chosen["site_url"] if chosen else None,
        }
        connection = self._bind(conn, tenant_id, req.actor_user_id, current, account_id, label)
        self._write_metadata(conn, connection.id, metadata)
        self._store(conn, tenant_id, connection, tokens)
        return "connected" if chosen else "choose_site"

    def _bind(
        self,
        conn: Connection,
        tenant_id: UUID,
        user_id: UUID,
        current: Any,
        account_id: str,
        label: str,
    ) -> Any:
        """Always a new generation: tokens and evidence from before never carry over."""

        if current is None:
            conn.execute(
                text(
                    "INSERT INTO integration_connections (id, tenant_id, provider, owner_user_id,"
                    " state, external_identity, external_account, fake, connected_at,"
                    " last_verified_at, created_by) VALUES (:id, :t, 'jira', :u, 'connected',"
                    " :i, :a, false, now(), now(), :u)"
                ),
                {"id": uuid.uuid4(), "t": tenant_id, "u": user_id, "i": account_id, "a": label},
            )
        else:
            if current.external_identity not in (None, account_id):
                # Another Atlassian account on the same connection: the previous account's
                # evidence would outlive its ID (which is no longer stored or reported),
                # so it cannot be erased if Atlassian later closes that account.
                delete_jira_evidence(conn, user_id, [current.id])
            conn.execute(
                text(
                    "UPDATE integration_connections SET state = 'connected',"
                    " generation = generation + 1, grant_version = grant_version + 1,"
                    " external_identity = :i, external_account = :a, fake = false,"
                    " connected_at = now(), last_verified_at = now(), last_error_code = NULL,"
                    " disconnected_at = NULL, remote_revocation = 'not_applicable',"
                    " updated_at = now() WHERE id = :id"
                ),
                {"i": account_id, "a": label, "id": current.id},
            )
            conn.execute(
                text("DELETE FROM integration_secrets WHERE connection_id = :id"),
                {"id": current.id},
            )
        bound = load_connection(conn, Provider.JIRA, user_id, for_update=True)
        assert bound is not None  # noqa: S101 - written above
        return bound

    @staticmethod
    def _write_metadata(conn: Connection, connection_id: UUID, metadata: dict[str, Any]) -> None:
        conn.execute(
            text(
                "UPDATE integration_connections SET metadata = CAST(:m AS jsonb),"
                " updated_at = now() WHERE id = :id"
            ),
            {"m": json.dumps(metadata), "id": connection_id},
        )

    def _store(self, conn: Connection, tenant_id: UUID, connection: Any, tokens: Tokens) -> None:
        sealer = self.service._sealer
        expires = self._now() + timedelta(seconds=max(60, min(tokens.expires_in, 86_400)))
        for purpose, value, until in (
            ("access_token", tokens.access, expires),
            ("refresh_token", tokens.refresh, None),
        ):
            context = aad(Provider.JIRA, tenant_id, connection.id, connection.generation, purpose)
            conn.execute(
                text(
                    "INSERT INTO integration_secrets (tenant_id, connection_id, purpose,"
                    " generation, sealed, key_fingerprint, expires_at)"
                    " VALUES (:t, :c, :p, :g, :s, :k, :exp)"
                    " ON CONFLICT (connection_id, purpose) DO UPDATE"
                    " SET generation = EXCLUDED.generation, sealed = EXCLUDED.sealed,"
                    " key_fingerprint = EXCLUDED.key_fingerprint,"
                    " expires_at = EXCLUDED.expires_at, updated_at = now()"
                ),
                {
                    "t": tenant_id,
                    "c": connection.id,
                    "p": purpose,
                    "g": connection.generation,
                    "s": sealer.seal(value, context),
                    "k": sealer.fingerprint(),
                    "exp": until,
                },
            )

    # -- site choice -----------------------------------------------------------------

    def select_site(self, ctx: AccessContext, cloud_id: str) -> dict[str, Any]:
        """Choose one of the sites the callback listed. A different site is a new
        generation: evidence from the other site stops opening."""

        from app.integrations.service import IntegrationError, denied  # noqa: PLC0415

        with self.service._tx(ctx) as conn:
            if Provider.JIRA.value not in load_settings(conn).enabled_connectors:
                raise denied("disabled")
            connection = load_connection(conn, Provider.JIRA, ctx.user_id, for_update=True)
            if connection is None or connection.state != "connected":
                raise denied("setup_needed")
            sites = connection.metadata.get("sites") or []
            site = next((s for s in sites if s.get("cloud_id") == cloud_id), None)
            if site is None:
                raise IntegrationError(404, "site_not_found", "Choose one of the listed sites.")
            if connection.metadata.get("cloud_id") != cloud_id:
                conn.execute(
                    text(
                        "UPDATE integration_connections SET generation = generation + 1,"
                        " grant_version = grant_version + 1, updated_at = now() WHERE id = :id"
                    ),
                    {"id": connection.id},
                )
                # Tokens are bound to the generation: re-seal them for the new one.
                self._reseal(conn, ctx.tenant_id, connection.id, connection.generation)
                self._write_metadata(
                    conn,
                    connection.id,
                    {**connection.metadata, "cloud_id": cloud_id, "site_url": site["site_url"]},
                )
            self._audit(
                conn,
                ctx.tenant_id,
                ctx.user_id,
                "site_selected",
                "allow",
                ctx.request_id,
                action="integration.jira_site",
            )
        return {"cloud_id": cloud_id, "site_url": site["site_url"], "name": site.get("name")}

    def _reseal(self, conn: Connection, tenant_id: UUID, connection_id: UUID, old: int) -> None:
        sealer = self.service._sealer
        rows = conn.execute(
            text(
                "SELECT purpose, sealed FROM integration_secrets"
                " WHERE connection_id = :c AND generation = :g"
            ),
            {"c": connection_id, "g": old},
        ).all()
        for row in rows:
            value = sealer.open(
                bytes(row.sealed), aad(Provider.JIRA, tenant_id, connection_id, old, row.purpose)
            )
            context = aad(Provider.JIRA, tenant_id, connection_id, old + 1, row.purpose)
            conn.execute(
                text(
                    "UPDATE integration_secrets SET generation = :g, sealed = :s,"
                    " updated_at = now() WHERE connection_id = :c AND purpose = :p"
                ),
                {
                    "g": old + 1,
                    "s": sealer.seal(value, context),
                    "c": connection_id,
                    "p": row.purpose,
                },
            )

    # -- token lifecycle -------------------------------------------------------------

    def access_token(self, ctx: Caller, connection_id: UUID, generation: int) -> str:
        """A current access token for the caller's own connection, refreshed under the
        connection's row lock (one refresh for concurrent reads)."""

        sealer = self.service._sealer
        failure: str | None = None
        with self.service._tx(ctx) as conn:
            connection = load_connection(conn, Provider.JIRA, ctx.user_id, for_update=True)
            if (
                connection is None
                or connection.id != connection_id
                or connection.generation != generation
                or connection.state != "connected"
            ):
                raise JiraUnavailable("changed")
            rows = {
                r.purpose: r
                for r in conn.execute(
                    text(
                        "SELECT purpose, sealed, generation, expires_at FROM integration_secrets"
                        " WHERE connection_id = :c"
                    ),
                    {"c": connection_id},
                ).all()
            }
            access, refresh = rows.get("access_token"), rows.get("refresh_token")
            if refresh is None or int(refresh.generation) != generation:
                failure = "reconnect_required"
            elif (
                access is not None
                and int(access.generation) == generation
                and access.expires_at is not None
                and access.expires_at > self._now() + REFRESH_MARGIN
            ):
                return sealer.open(
                    bytes(access.sealed),
                    aad(Provider.JIRA, ctx.tenant_id, connection_id, generation, "access_token"),
                )
            else:
                old = sealer.open(
                    bytes(refresh.sealed),
                    aad(Provider.JIRA, ctx.tenant_id, connection_id, generation, "refresh_token"),
                )
                try:
                    tokens = self.oauth.refresh(old)
                    if not tokens.scopes <= set(SCOPES) or "read:jira-work" not in tokens.scopes:
                        failure = "unexpected_scope"
                    else:
                        account_id, _ = self.oauth.me(tokens.access)
                        if account_id != connection.external_identity:
                            failure = "identity_changed"
                except OAuthFailed as exc:
                    if not exc.definitive:
                        raise JiraUnavailable(exc.code) from exc  # transient: keep the state
                    failure = "reconnect_required"
                if failure is None:
                    self._store(conn, ctx.tenant_id, connection, tokens)
                    conn.execute(
                        text(
                            "UPDATE integration_connections SET last_verified_at = now(),"
                            " last_error_code = NULL, updated_at = now() WHERE id = :id"
                        ),
                        {"id": connection_id},
                    )
                    self._audit(
                        conn,
                        ctx.tenant_id,
                        ctx.user_id,
                        "refreshed",
                        "allow",
                        ctx.request_id,
                        action="integration.refresh",
                    )
                    return tokens.access
            self._expire(conn, connection_id, failure)
            self._audit(
                conn,
                ctx.tenant_id,
                ctx.user_id,
                failure,
                "deny",
                ctx.request_id,
                action="integration.refresh",
            )
        raise JiraUnavailable(failure)

    @staticmethod
    def _expire(conn: Connection, connection_id: UUID, code: str) -> None:
        conn.execute(
            text(
                "UPDATE integration_connections SET state = 'expired',"
                " generation = generation + 1, last_error_code = :e, updated_at = now()"
                " WHERE id = :id"
            ),
            {"e": code, "id": connection_id},
        )
        conn.execute(
            text("DELETE FROM integration_secrets WHERE connection_id = :id"),
            {"id": connection_id},
        )

    def expire_now(self, ctx: Caller, connection_id: UUID, code: str) -> None:
        """A definitive refusal from Jira itself (401 on a fresh token)."""

        with self.service._tx(ctx) as conn:
            connection = load_connection(conn, Provider.JIRA, ctx.user_id, for_update=True)
            if connection is not None and connection.id == connection_id:
                self._expire(conn, connection_id, code)
                self._audit(
                    conn,
                    ctx.tenant_id,
                    ctx.user_id,
                    code,
                    "deny",
                    ctx.request_id,
                    action="integration.refresh",
                )


__all__ = ["SCOPES", "AtlassianOAuth", "JiraConnect", "JiraUnavailable", "OAuthFailed"]


def delete_jira_evidence(conn: Connection, owner_user_id: UUID, connection_ids: list[UUID]) -> int:
    """Delete the Jira evidence of these connections inside the caller's transaction.

    Evidence rows are personal (a restrictive row-level policy by ``app.user_id``), so
    the transaction acts as their owner for the delete and then returns to no user."""

    if not connection_ids:
        return 0
    conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(owner_user_id)})
    deleted = conn.execute(
        text(
            "DELETE FROM integration_evidence WHERE provider = 'jira'"
            " AND user_id = :u AND connection_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"u": owner_user_id, "ids": [str(i) for i in connection_ids]},
    ).rowcount
    # A failed delete aborts the whole transaction, so there is nothing to reset then.
    conn.execute(text("SELECT set_config('app.user_id', '', true)"))
    return int(deleted or 0)
