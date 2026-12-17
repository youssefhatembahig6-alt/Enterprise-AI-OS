"""Draft rendering and hash binding."""

from __future__ import annotations

import uuid

import pytest

from app.actions.render import UnsupportedSource, draft_sha256, render_report, source_sha256

RESULT = {
    "title": "Net sales, Q1 2026",
    "table": {
        "columns": [{"key": "net_sales", "label": "Net sales", "type": "money"}],
        "rows": [[{"column": "net_sales", "value": "1.00", "display": "USD 1.00"}]],
    },
    "narrative": [{"text": "Net sales were USD 1.00.", "citations": []}],
    "definition": {"date_basis": "order_date", "included_statuses": ["FULFILLED"]},
    "verification": {"label": "figures_verified", "inference_label": "FAKE INFERENCE"},
    "evidence": {"evidence_id": "e1", "result_sha256": "ab", "dataset_fingerprint": "d:1"},
}


def test_render_uses_only_the_published_result() -> None:
    subject, body = render_report(RESULT, "Finance Reader")
    assert subject == "Verified report: Net sales, Q1 2026"
    assert "USD 1.00" in body and "figures_verified" in body and "FAKE INFERENCE" in body
    assert "Finance Reader" in body
    with pytest.raises(UnsupportedSource):
        render_report({"answer": "documents result"}, "x")


def test_a_comparison_is_rendered_with_both_periods_and_their_evidence() -> None:
    row = RESULT["table"]["rows"][0]  # type: ignore[index]
    other = [{**row[0], "value": "2.00", "display": "USD 2.00"}]
    table = {**RESULT["table"], "rows": [row, other], "row_labels": ["Q1 2026", "Q3 2025"]}  # type: ignore[dict-item]
    more = [{"evidence_id": "e2", "result_sha256": "cd", "dataset_fingerprint": "d:1"}]
    _, body = render_report({**RESULT, "table": table, "more_evidence": more}, "Reader")
    figures = body.index("Q1 2026\n"), body.index("USD 1.00"), body.index("Q3 2025\n")
    assert sorted(figures) == list(figures)
    assert body.index("USD 2.00") > figures[2]
    assert "Evidence: e1" in body and "Evidence: e2" in body
    with pytest.raises(UnsupportedSource):
        render_report({**RESULT, "table": {**table, "row_labels": ["Q1 2026"]}}, "Reader")


def test_draft_hash_binds_every_field() -> None:
    base = {
        "tenant_id": uuid.uuid4(),
        "action_id": uuid.uuid4(),
        "version": 1,
        "recipient_user_id": uuid.uuid4(),
        "recipient_email": "to@niletech.example",
        "subject": "s",
        "body": "b",
        "source_sha": source_sha256(RESULT),
    }
    reference = draft_sha256(**base)  # type: ignore[arg-type]
    for key, value in (
        ("tenant_id", uuid.uuid4()),
        ("action_id", uuid.uuid4()),
        ("version", 2),
        ("recipient_user_id", uuid.uuid4()),
        ("recipient_email", "other@niletech.example"),
        ("subject", "S"),
        ("body", "b "),
        ("source_sha", "0" * 64),
    ):
        assert draft_sha256(**{**base, key: value}) != reference, key  # type: ignore[arg-type]
