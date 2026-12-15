"""Builds the Google pieces the API and the workers share (ADR 0604)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import Engine

from app.config import Settings
from app.connectors.drive import DriveAuthError, DriveUnavailable, HttpDriveClient
from app.google.gmail import HttpGmailSender
from app.google.oauth import GoogleOAuth
from app.google.service import AccessToken, GoogleService, GoogleUnavailable


def build_google(
    engine: Engine, settings: Settings, transport: httpx.BaseTransport | None = None
) -> GoogleService:
    return GoogleService(engine, settings, GoogleOAuth(settings, transport=transport))


def allowed_roots(settings: Settings) -> Callable[[str], frozenset[str]]:
    """The OAuth demo source's only allowed root, for the demo tenant only."""

    def roots(slug: str) -> frozenset[str]:
        root = settings.google_drive_allowed_root
        if root and settings.google_demo_tenant and slug == settings.google_demo_tenant:
            return frozenset({root})
        return frozenset()

    return roots


class _DriveTokens:
    """Drive tokens for one run, pinned to the connection generation of the first."""

    def __init__(self, google: GoogleService, tenant_id: UUID, first: AccessToken) -> None:
        self._google, self._tenant, self._generation = google, tenant_id, first.generation

    def token(self) -> str:
        try:
            current = self._google.access_token(self._tenant, "drive")
        except GoogleUnavailable as exc:
            if exc.code == "google_unavailable":
                raise DriveUnavailable(exc.code) from exc
            raise DriveAuthError(exc.code) from exc
        if current.generation != self._generation:
            raise DriveAuthError("connection changed during the sync")
        return current.token


def drive_clients(
    google: GoogleService, settings: Settings, transport: httpx.BaseTransport | None = None
) -> Callable[[UUID], tuple[Any, int]]:
    def build(tenant_id: UUID) -> tuple[Any, int]:
        try:
            first = google.access_token(tenant_id, "drive")
        except GoogleUnavailable as exc:
            if exc.code == "google_unavailable":
                raise DriveUnavailable(exc.code) from exc
            raise DriveAuthError(exc.code) from exc
        client = HttpDriveClient(
            {},
            timeout=settings.google_http_timeout_seconds * 2,
            transport=transport,
            tokens=_DriveTokens(google, tenant_id, first),
            api=google.oauth.endpoints.drive_api,
        )
        return client, first.generation

    return build


def gmail_delivery(
    google: GoogleService, settings: Settings, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """Keyword arguments for ``EmailDelivery``."""

    return {
        "gmail": HttpGmailSender(
            google.oauth.endpoints.gmail_send, settings.google_http_timeout_seconds, transport
        ),
        "google_tokens": lambda tenant_id, owner: google.access_token(tenant_id, "gmail", owner),
        "on_auth_failure": google.mark_reconnect,
    }
