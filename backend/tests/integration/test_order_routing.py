"""Synthetic transaction requests through the chat API and the real report workflow."""

import json
from urllib.parse import unquote

from fastapi.testclient import TestClient

from app.main import create_app
from tests.integration.conftest import DbHarness, login, report_settings
from tests.integration.report_support import ask, auth


def test_report_never_substitutes_totals_for_a_transaction(
    report_db: DbHarness, stub_http_url: str
) -> None:
    db = report_db
    with TestClient(create_app(report_settings(db, stub_http_url))) as client:
        token = login(client, db, "niletech/finance-reader")
        for question in (
            "Was the largest order's invoice paid?",
            "Show invoice aging for INV-123456",
            "Show total revenue and identify the largest order.",
        ):
            stream = ask(client, token, question, mode="report")
            assert stream.done["abstention"]["code"] == "unsupported_request", question
        response = client.post(
            "/api/v1/chat",
            json={"question": "Show total revenue and identify the largest order."},
            headers=auth(token),
        )
        assert response.headers["x-handler"] == "report"
        assert json.loads(unquote(response.headers["x-next-questions"])) == [
            "identify the largest order."
        ]
        follow_up = client.post(
            "/api/v1/chat",
            json={
                "question": "identify the largest order.",
                "conversation_id": response.headers["x-conversation-id"],
            },
            headers=auth(token),
        )
        assert follow_up.headers["x-handler"] == "documents"
        denied = login(client, db, "niletech/denied-reader")
        result = ask(client, denied, "Which order status has the highest revenue?")
        assert result.done["abstention"]["code"] == "no_accessible_data"
