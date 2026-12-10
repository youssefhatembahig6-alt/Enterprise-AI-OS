"""Review Dec 10 2026 (F4): only a failed sign-in ends a run's event stream with 401; a
database or Redis error while checking the session answers 503 so the client retries."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.errors import install_error_handlers
from app.api.reports import get_report_service, router
from app.reporting.service import AccessLost, ReportService
from app.services.identity import AuthenticationFailed


class _Service:
    available = True

    def __init__(self, error: Exception) -> None:
        self.error = error

    def open_stream(self, token: str, run_id: Any) -> Any:
        raise self.error


def _client(error: Exception) -> TestClient:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router)
    app.dependency_overrides[get_report_service] = lambda: _Service(error)
    return TestClient(app)


def _events(client: TestClient) -> Any:
    return client.get(f"/api/v1/runs/{uuid4()}/events", headers={"Authorization": "Bearer t"})


def test_a_lost_session_is_401() -> None:
    response = _events(_client(AccessLost("session")))
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


def test_a_database_error_is_503_temporarily_unavailable() -> None:
    response = _events(_client(OperationalError("SELECT 1", {}, Exception("down"))))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "temporarily_unavailable"
    assert response.headers["Retry-After"] == "2"


def _service(reauthenticate: Any) -> ReportService:
    service = ReportService.__new__(ReportService)
    service._reauthenticate = reauthenticate
    return service


def test_only_a_failed_sign_in_becomes_access_lost() -> None:
    def failed(_: str) -> Any:
        raise AuthenticationFailed("session_revoked")

    with pytest.raises(AccessLost):
        _service(failed)._check_access("t", uuid4(), content=False)

    def down(_: str) -> Any:
        raise OperationalError("SELECT 1", {}, Exception("down"))

    with pytest.raises(OperationalError):
        _service(down)._check_access("t", uuid4(), content=False)
