"""Only existing NileTech users can sign in. No roles come from Google."""

import json
import re
from pathlib import Path

ACCOUNT_KEYS = (
    "finance.reader",
    "finance.admin",
    "sales.reader",
    "sales.admin",
    "engineering.reader",
    "engineering.admin",
    "hr.reader",
    "hr.admin",
    "operations.reader",
    "operations.admin",
    "support.reader",
    "support.admin",
    "legal.reader",
    "legal.admin",
    "executive.reader",
    "executive.admin",
    "board.member",
    "access.admin",
    "denied.reader",
)


def load_accounts(client_file: str | None) -> dict[str, str]:
    """Load all roles or disable sign-in. Never log the file or its contents."""
    if not client_file:
        return {}
    try:
        accounts = json.loads(
            Path(client_file).with_name("accounts.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {}
    if not isinstance(accounts, dict) or set(accounts) != set(ACCOUNT_KEYS):
        return {}
    result: dict[str, str] = {}
    for key, email in accounts.items():
        if not isinstance(email, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            return {}
        result[email.lower()] = f"{key}@niletech.example"
    return result if len(result) == len(ACCOUNT_KEYS) else {}


def load_google_emails_by_local(client_file: str | None) -> dict[str, str]:
    """Map internal local role emails to their configured Google addresses."""
    return {local.lower(): google for google, local in load_accounts(client_file).items()}
