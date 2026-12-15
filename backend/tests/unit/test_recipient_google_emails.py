"""Unit tests for resolving email recipients to the 19 configured Google addresses."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from app.actions import gate, store
from app.config import Settings
from app.security.google_accounts import ACCOUNT_KEYS, load_google_emails_by_local


def _write_accounts(tmp_path: Path) -> Path:
    client = tmp_path / "client.json"
    client.write_text("{}", encoding="utf-8")
    accounts = {key: f"user.{idx}@example.invalid" for idx, key in enumerate(ACCOUNT_KEYS, start=1)}
    (tmp_path / "accounts.json").write_text(json.dumps(accounts), encoding="utf-8")
    return client


def _user(email: str) -> store.UserRow:
    return store.UserRow(id=uuid4(), display_name="Test User", email=email, active=True)


def _settings(client_file: str | None) -> Settings:
    return Settings.model_construct(google_signin_client_file=client_file)


def test_load_google_emails_by_local_returns_all_19(tmp_path: Path) -> None:
    client = _write_accounts(tmp_path)
    mapping = load_google_emails_by_local(str(client))
    assert len(mapping) == 19
    assert mapping["finance.reader@niletech.example"] == "user.1@example.invalid"
    assert mapping["denied.reader@niletech.example"] == "user.19@example.invalid"


def test_load_google_emails_by_local_empty_when_unconfigured() -> None:
    assert load_google_emails_by_local(None) == {}


def test_resolve_recipient_maps_authorized_and_excludes_demo_accounts(tmp_path: Path) -> None:
    client = _write_accounts(tmp_path)
    settings = _settings(str(client))

    finance_reader = _user("finance.reader@niletech.example")
    resolved = gate.resolve_recipient(finance_reader, settings)
    assert resolved is not None
    assert resolved.id == finance_reader.id
    assert resolved.email == "user.1@example.invalid"

    demo_user = _user("demo.operator@example.invalid")
    assert gate.resolve_recipient(demo_user, settings) is None

    extra_local = _user("legal.reader.ae@niletech.example")
    assert gate.resolve_recipient(extra_local, settings) is None


def test_resolve_recipient_passthrough_without_signin_config() -> None:
    settings = _settings(None)
    user = _user("finance.reader@niletech.example")
    resolved = gate.resolve_recipient(user, settings)
    assert resolved == user
