"""End-to-end publication safeguards for signed financial answers and Arabic translation."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.reporting.model_client import FakeModelClient
from tests.integration.conftest import disposable_database, document_settings, login
from tests.integration.document_support import corpus_doc, upload, wait_status
from tests.integration.report_support import ask

STATEMENT = "The account balance is USD -250."


def _draft_with(sentence_text: str) -> Callable[[list[dict[str, str]]], str]:
    def _draft(messages: list[dict[str, str]]) -> str:
        ids = dict(
            re.findall(
                r'<source id="([^"]+)"[^>]*>\n(.*?)\n</source>',
                messages[1]["content"],
                re.S,
            )
        )
        sid = next(k for k, body in ids.items() if STATEMENT in body)
        return json.dumps(
            {
                "answerable": True,
                "sentences": [
                    {
                        "text": sentence_text,
                        "cites": [sid],
                        "quote": STATEMENT,
                    }
                ],
            }
        )

    return _draft


def test_reversed_sign_answer_is_blocked_from_publication(
    stub_http_url: str, qdrant_url: str, tmp_path: Path
) -> None:
    with disposable_database(seed=True) as db:
        settings = document_settings(
            db, stub_http_url, qdrant_url, str(tmp_path), "sign" + uuid.uuid4().hex[:8]
        )
        with TestClient(create_app(settings)) as client:
            state = client.app.state  # type: ignore[attr-defined]
            wf = state.report_runner.documents_workflow
            try:
                doc_id = upload(
                    client,
                    db,
                    {
                        **corpus_doc("finance-q1-commentary"),
                        "title": "Account Statement",
                        "file": "Account Statement.md",
                    },
                    data=STATEMENT.encode(),
                )
                wait_status(db, doc_id, {"ready"})

                bad = _draft_with("The account balance is USD 250.")
                wf.deps.model = FakeModelClient({"answer": [bad, bad, bad]})
                token = login(client, db, "niletech/finance-reader")
                stream = ask(
                    client,
                    token,
                    "What is the account balance?",
                    mode="documents",
                )
                assert stream.done["outcome"] != "published", stream.raw[-800:]
                published_text = " ".join(t.data.get("text", "") for t in stream.of("token"))
                assert "USD 250" not in published_text
            finally:
                state.documents._qdrant.delete_collection(wf.collection())


def test_matching_sign_answer_and_arabic_translation_safeguard(
    stub_http_url: str, qdrant_url: str, tmp_path: Path
) -> None:
    with disposable_database(seed=True) as db:
        settings = document_settings(
            db, stub_http_url, qdrant_url, str(tmp_path), "signar" + uuid.uuid4().hex[:8]
        )
        with TestClient(create_app(settings)) as client:
            state = client.app.state  # type: ignore[attr-defined]
            wf = state.report_runner.documents_workflow
            try:
                doc_id = upload(
                    client,
                    db,
                    {
                        **corpus_doc("finance-q1-commentary"),
                        "title": "Account Statement",
                        "file": "Account Statement.md",
                    },
                    data=STATEMENT.encode(),
                )
                wait_status(db, doc_id, {"ready"})

                good = _draft_with("The account balance is USD -250.")
                fake = FakeModelClient(
                    {
                        "translate": [
                            json.dumps({"english": "What is the account balance?"}),
                            json.dumps({"arabic": ["رصيد الحساب 250 دولار."]}),
                            json.dumps({"arabic": ["رصيد الحساب سالب ٢٥٠ دولار."]}),
                        ],
                        "answer": [good],
                    }
                )
                state.model = fake
                wf.deps.model = fake
                token = login(client, db, "niletech/finance-reader")
                stream = ask(
                    client,
                    token,
                    "ما هو رصيد الحساب؟",
                    mode="documents",
                )
                assert stream.done["outcome"] == "published", stream.raw[-800:]
                published_arabic = " ".join(t.data.get("arabic", "") for t in stream.of("token"))
                assert "سالب ٢٥٠" in published_arabic
                assert "رصيد الحساب 250 دولار." not in published_arabic
            finally:
                state.documents._qdrant.delete_collection(wf.collection())


MULTI_STATEMENT = (
    "Invoice INV-12345 is due on 2026-06-30. The balance is USD -250. "
    "The fee is USD 250. Tax is USD 30."
)


def _multi_draft(sentence_text: str) -> Callable[[list[dict[str, str]]], str]:
    def _draft(messages: list[dict[str, str]]) -> str:
        ids = dict(
            re.findall(
                r'<source id="([^"]+)"[^>]*>\n(.*?)\n</source>',
                messages[1]["content"],
                re.S,
            )
        )
        sid = next(k for k, body in ids.items() if MULTI_STATEMENT in body)
        return json.dumps(
            {
                "answerable": True,
                "sentences": [
                    {
                        "text": sentence_text,
                        "cites": [sid],
                        "quote": MULTI_STATEMENT,
                    }
                ],
            }
        )

    return _draft


def test_concealed_sign_reversal_changed_id_and_changed_date_are_blocked(
    stub_http_url: str, qdrant_url: str, tmp_path: Path
) -> None:
    with disposable_database(seed=True) as db:
        settings = document_settings(
            db, stub_http_url, qdrant_url, str(tmp_path), "sign511" + uuid.uuid4().hex[:8]
        )
        with TestClient(create_app(settings)) as client:
            state = client.app.state  # type: ignore[attr-defined]
            wf = state.report_runner.documents_workflow
            try:
                doc_id = upload(
                    client,
                    db,
                    {
                        **corpus_doc("finance-q1-commentary"),
                        "title": "Invoice Statement",
                        "file": "Invoice Statement.md",
                    },
                    data=MULTI_STATEMENT.encode(),
                )
                wait_status(db, doc_id, {"ready"})
                token = login(client, db, "niletech/finance-reader")

                for question, bad_text in (
                    ("What is the balance?", "The balance is USD +250."),
                    ("What is the balance?", "The balance is USD 30."),
                    ("Which invoice is due?", "Invoice INV-98765 is due."),
                    ("When is the invoice due?", "The invoice is due on 2027-09-15."),
                ):
                    bad = _multi_draft(bad_text)
                    wf.deps.model = FakeModelClient({"answer": [bad, bad, bad]})
                    stream = ask(client, token, question, mode="documents")
                    assert stream.done["outcome"] != "published", (bad_text, stream.raw[-800:])
                    published = " ".join(t.data.get("text", "") for t in stream.of("token"))
                    assert bad_text not in published
            finally:
                state.documents._qdrant.delete_collection(wf.collection())
