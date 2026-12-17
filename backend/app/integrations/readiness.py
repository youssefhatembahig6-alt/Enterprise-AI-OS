"""Redacted readiness report for the consultant integrations (ADR 1001).

Says which server-side pieces are present and well-formed, never their values: no key,
token, client secret, database name, company ID, workspace ID or URL path is printed.
Run in the API container: ``python -m app.cli integrations-status``.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from urllib.parse import urlsplit

from app.config import Settings, _local_host
from app.google import crypto
from app.integrations.contracts import Provider


def _file(path: str | None) -> tuple[bool, str]:
    if not path:
        return False, "not set"
    p = Path(path)
    try:
        info = p.stat()
    except OSError:
        return False, "missing or unreadable"
    if not stat.S_ISREG(info.st_mode):
        return False, "not a regular file"
    if info.st_mode & stat.S_IROTH:
        return False, "readable by every user (chmod 600 or 640)"
    if not os.access(p, os.R_OK):
        return False, "not readable by this process"
    if info.st_size == 0 or info.st_size > 8192:
        return False, "empty or too large"
    return True, "present"


def _key(path: str | None) -> tuple[bool, str]:
    ok, why = _file(path)
    if not ok:
        return ok, why
    try:
        crypto.load_key(path)
    except crypto.KeyUnavailable:
        return False, "not 32 bytes of base64"
    return True, "present (32-byte key)"


def _jira_client(path: str | None) -> tuple[bool, str]:
    ok, why = _file(path)
    if not ok:
        return ok, why
    try:
        data = json.loads(Path(path or "").read_text())
    except (OSError, ValueError):
        return False, "not JSON"
    if not (isinstance(data, dict) and data.get("client_id") and data.get("client_secret")):
        return False, "needs client_id and client_secret"
    return True, "present (client_id and client_secret)"


def _secure_origin(url: str | None) -> tuple[bool, str]:
    """HTTPS, or plain HTTP to a loopback or private address (the Odoo sandbox on the
    Docker network, the localhost OAuth callback). The same rule the settings enforce."""

    if not url:
        return False, "not set"
    parsed = urlsplit(url)
    if parsed.scheme == "https":
        return True, "https"
    if parsed.scheme == "http" and _local_host(parsed.hostname or ""):
        return True, "http to a local or private origin"
    return False, "required outside a local network"


def flag(value: object) -> tuple[bool, str]:
    return bool(value), "set" if value else "not set"


def report(settings: Settings) -> dict[str, list[tuple[str, bool, str]]]:
    s = settings
    out: dict[str, list[tuple[str, bool, str]]] = {
        Provider.GOOGLE_DOCS.value: [
            ("GOOGLE_SIGNIN_CLIENT_FILE (personal mapping)", *_file(s.google_signin_client_file)),
            ("GOOGLE_OAUTH_CLIENT_FILE (Google client)", *_file(s.google_oauth_client_file)),
            ("GOOGLE_TOKEN_KEY_FILE (existing Google key)", *_key(s.google_token_key_file)),
        ],
        Provider.ODOO.value: [
            ("ODOO_BASE_URL", *flag(s.odoo_base_url)),
            ("ODOO_BASE_URL uses HTTPS or a local origin", *_secure_origin(s.odoo_base_url)),
            ("ODOO_DATABASE", *flag(s.odoo_database)),
            ("ODOO_COMPANY_ID", *flag(s.odoo_company_id)),
            ("ODOO_API_KEY_FILE", *_file(s.odoo_api_key_file)),
        ],
        Provider.JIRA.value: [
            ("JIRA_CLIENT_FILE", *_jira_client(s.jira_client_file)),
            ("INTEGRATION_TOKEN_KEY_FILE", *_key(s.integration_token_key_file)),
            (
                "JIRA_REDIRECT_URI ends with /connectors/jira/callback",
                s.jira_redirect_uri.endswith("/connectors/jira/callback"),
                "exact callback path",
            ),
            (
                "JIRA_REDIRECT_URI uses HTTPS or a local origin",
                *_secure_origin(s.jira_redirect_uri),
            ),
        ],
        Provider.SLACK.value: [
            ("SLACK_BOT_TOKEN_FILE", *_file(s.slack_bot_token_file)),
            ("SLACK_WORKSPACE_ID", *flag(s.slack_workspace_id)),
        ],
        Provider.WEB_SEARCH.value: [
            ("WEB_SEARCH_API_KEY_FILE", *_file(s.web_search_api_key_file)),
            (
                "WEB_SEARCH_DAILY_TENANT_BUDGET > 0",
                s.web_search_daily_tenant_budget > 0,
                str(s.web_search_daily_tenant_budget),
            ),
        ],
    }
    return out


def print_report(settings: Settings) -> int:
    if settings.integrations_fake:
        print("INTEGRATIONS_FAKE=true: every provider is answered by the offline fakes.")
    print("Server configuration only. Each provider must also be switched on per tenant.")
    missing = 0
    for provider, checks in report(settings).items():
        print(f"\n{provider}")
        for name, ok, why in checks:
            print(f"  {'ok     ' if ok else 'MISSING'} {name}: {why}")
            missing += 0 if ok else 1
    return missing
