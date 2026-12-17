"""Authenticated, bounded Workspace calls. Only the connected user operates their grant."""

import json
from typing import Any

import httpx
from sqlalchemy import Connection

from app.db.engine import tenant_transaction
from app.google.mailbox import mailbox_owner
from app.google.service import (
    AccessToken,
    GoogleError,
    GoogleService,
    GoogleUnavailable,
    load_connection,
)
from app.security.context import AccessContext
from app.tenancy.config import load_settings


class Workspace:
    def __init__(self, google: GoogleService, ctx: AccessContext, service: str):
        self.google = google
        self.ctx = ctx
        self.service = service
        status = google.status(ctx)[service]
        if not status["can_manage"] or status["state"] != "connected":
            raise GoogleError(403, "not_connected", "Connect your Google account first.")
        self.guests = status.get("guests", [])
        try:
            self.access: AccessToken = google.access_token(ctx.tenant_id, service, ctx.user_id)
        except GoogleUnavailable as e:
            raise GoogleError(409, e.code, "Reconnect your Google account.") from e
        if self.access.email != status["account"]:
            raise GoogleError(403, "account_mismatch", "Reconnect using your mapped account.")

    def transaction(self) -> Any:
        return tenant_transaction(self.google.engine, self.ctx.tenant_id, self.ctx.user_id)

    def check(self, conn: Connection, action: str) -> None:
        settings = load_settings(conn)
        if self.service not in settings.enabled_connectors or (
            self.service == "calendar" and "actions" not in settings.enabled_packs
        ):
            raise GoogleError(403, "disabled", "This workspace has disabled this operation.")
        owner = mailbox_owner(self.google.settings, self.ctx.user_id, self.service)
        grant = load_connection(conn, owner=owner, lock=True)
        if not (
            grant
            and grant.status == "active"
            and grant.enabled(self.service)
            and grant.generation == self.access.generation
            and grant.granted(self.service)
            and grant.google_email == self.access.email
            and grant.authorized_by == self.ctx.user_id
        ):
            raise GoogleError(409, "grant_changed", "Google connection changed. Reconnect.")
        self.google._audit(
            conn,
            tenant_id=self.ctx.tenant_id,
            user_id=self.ctx.user_id,
            request_id=self.ctx.request_id,
            action="google." + self.service,
            decision="info",
            reason=action,
        )

    def request(
        self,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        distinguish_not_found: bool = False,
        **params: str,
    ) -> dict[str, Any]:
        base = self.google.settings.google_fake_base_url or (
            "https://sheets.googleapis.com"
            if self.service == "sheets"
            else "https://www.googleapis.com/calendar/v3"
        )
        try:
            with (
                self.google.oauth.http() as client,
                client.stream(
                    "POST" if body is not None else "GET",
                    base.rstrip("/") + path,
                    headers={"Authorization": f"Bearer {self.access.token}"},
                    params=params,
                    json=body,
                ) as response,
            ):
                if distinguish_not_found and response.status_code == 404:
                    raise GoogleError(404, "not_found", "Google resource not found.")
                if response.status_code in (401, 403, 404):
                    raise GoogleError(
                        403, "google_access", "Check Google permissions and resource access."
                    )
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 2_000_000:
                        raise GoogleError(422, "too_large", "Google response exceeds 2 MB.")
                result = json.loads(data)
                if isinstance(result, dict):
                    return result
        except (httpx.HTTPError, ValueError) as e:
            raise GoogleError(
                502, "google_unavailable", "Google could not complete the request."
            ) from e
        raise GoogleError(502, "invalid_response", "Unexpected Google response.")
