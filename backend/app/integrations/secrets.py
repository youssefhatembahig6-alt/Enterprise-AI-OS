"""Provider credentials (ADR 1001). Nothing here is ever logged or returned to a client.

* Static keys (Odoo API key, Slack bot token, Tavily web search key) are mounted files read on
  use. They are never stored in the database.
* OAuth tokens (Jira, PR 4) are sealed with the existing AES-256-GCM helpers from
  ``app.google.crypto`` under a *separate* key file (``INTEGRATION_TOKEN_KEY_FILE``) and a
  per-provider associated-data context, so a value copied to another provider, tenant,
  connection or generation does not open. Google keeps its own token store.
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from app.config import Settings
from app.google import crypto
from app.integrations.contracts import Provider

MAX_SECRET_BYTES = 8192


class SecretMissing(Exception):
    """The configured secret file is absent, unreadable, empty or too large."""


def read_secret_file(path: str | None) -> str:
    if not path:
        raise SecretMissing("not configured")
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise SecretMissing(type(exc).__name__) from exc
    if not raw.strip() or len(raw) > MAX_SECRET_BYTES:
        raise SecretMissing("empty or too large")
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise SecretMissing("not text") from exc


STATIC_KEY_FILE = {
    Provider.ODOO: "odoo_api_key_file",
    Provider.SLACK: "slack_bot_token_file",
    Provider.WEB_SEARCH: "web_search_api_key_file",
}
FAKE_CREDENTIAL = {
    Provider.ODOO: "fake-odoo-key",
    Provider.SLACK: "xoxb-fake-bot",
    Provider.WEB_SEARCH: "fake-tavily-key",
}


def static_credential(settings: Settings, provider: Provider) -> str:
    if settings.integrations_fake:
        return FAKE_CREDENTIAL[provider]
    return read_secret_file(getattr(settings, STATIC_KEY_FILE[provider]))


def jira_client(settings: Settings) -> tuple[str, str]:
    raw = read_secret_file(settings.jira_client_file)
    try:
        data = json.loads(raw)
        return str(data["client_id"]), str(data["client_secret"])
    except (ValueError, KeyError, TypeError) as exc:
        raise SecretMissing("client file must hold client_id and client_secret") from exc


def aad(
    provider: Provider, tenant_id: UUID, connection_id: UUID, generation: int, purpose: str
) -> bytes:
    parts = ("eaios-integration", provider.value, tenant_id, connection_id, generation, purpose)
    return "|".join(str(p) for p in parts).encode()


class TokenSealer:
    def __init__(self, settings: Settings) -> None:
        self._path = settings.integration_token_key_file

    def _key(self) -> bytes:
        try:
            return crypto.load_key(self._path)
        except crypto.KeyUnavailable as exc:
            raise SecretMissing("INTEGRATION_TOKEN_KEY_FILE") from exc

    def fingerprint(self) -> str:
        return crypto.fingerprint(self._key())

    def seal(self, value: str, context: bytes) -> bytes:
        return crypto.seal(self._key(), value, context)

    def open(self, sealed: bytes, context: bytes) -> str:
        try:
            return crypto.open_sealed(self._key(), sealed, context)
        except crypto.SealBroken as exc:
            raise SecretMissing("sealed token does not open") from exc
