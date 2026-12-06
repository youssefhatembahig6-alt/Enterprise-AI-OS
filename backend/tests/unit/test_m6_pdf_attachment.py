"""PDF attachment of verified report emails: content, figure, isolation and hashing.

Renders real PDFs (WeasyPrint, Matplotlib, the image's Noto fonts) from published-result
fixtures. No database, model or network is involved: sockets are blocked while rendering.
"""

from __future__ import annotations

import hashlib
import io
import re
import socket
import uuid
from decimal import Decimal
from email import message_from_bytes
from email.policy import SMTP as SMTP_POLICY
from typing import Any

import pdfplumber
import pytest

from app.actions import pdf as pdf_module
from app.actions.figure import build_spec, render_figure
from app.actions.mail import MailAttachment, build_message
from app.actions.pdf import (
    PdfRenderError,
    attachment_filename,
    build_html,
    render_report_pdf,
    text_direction,
)
from app.actions.render import (
    UnsupportedSource,
    draft_sha256,
    render_short_email,
)
from tests.unit.report_pdf_samples import sample


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rendering must not open any connection (database, model, fonts or images)."""

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("network access while rendering")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def pdf_text(content: bytes) -> str:
    """The PDF's text with line wraps undone: a wrap after a hyphen joins directly (long
    evidence ids break there), any other wrap becomes a space."""

    with pdfplumber.open(io.BytesIO(content)) as doc:
        text = "\n".join(page.extract_text() or "" for page in doc.pages)
    return re.sub(r"\s*\n\s*", " ", re.sub(r"-\n", "-", text))


def displays(result: dict[str, Any], *columns: str) -> list[str]:
    return [c["display"] for row in result["table"]["rows"] for c in row if c["column"] in columns]


# -- the figure ---------------------------------------------------------------------------


def test_single_period_is_a_stacked_bar_labelled_with_the_table_strings() -> None:
    result = sample("single")
    spec = build_spec(result)
    assert spec.kind == "single_stacked" and spec.periods == ("Q1 2026",)
    net, tax, gross = spec.bars
    assert (net.column, tax.column, gross.column) == ("net_sales", "tax_amount", "gross_sales")
    assert net.value + tax.value == gross.value  # the full bar is the gross total
    assert spec.labels() == displays(result, "net_sales", "tax_amount", "gross_sales")
    assert spec.caption.startswith("Figure 1. Net sales and tax, Q1 2026 (USD).")
    assert "USD 92,265,198.90" in spec.caption
    # Order count is a count, not money: it stays in the table only.
    assert "41,208" not in spec.labels() and "order_count" not in {b.column for b in spec.bars}


def test_two_periods_are_grouped_net_and_gross_bars_for_exactly_those_periods() -> None:
    result = sample("comparison")
    spec = build_spec(result)
    assert spec.kind == "comparison"
    assert spec.periods == tuple(result["table"]["row_labels"]) == ("Q1 2026", "Q2 2026")
    assert {b.column for b in spec.bars} == {"net_sales", "gross_sales"}
    assert sorted(spec.labels()) == sorted(displays(result, "net_sales", "gross_sales"))
    for bar in spec.bars:  # each bar's length is its own cell's numeric value
        (cell,) = [
            c
            for label, row in zip(
                result["table"]["row_labels"], result["table"]["rows"], strict=True
            )
            for c in row
            if label == bar.period and c["column"] == bar.column
        ]
        assert bar.value == Decimal(str(cell["value"])) and bar.display == cell["display"]
    assert spec.caption == "Figure 1. Net and gross sales, Q1 2026 and Q2 2026 (USD)."


def test_only_periods_in_the_published_table_are_plotted() -> None:
    result = sample("single")
    # The run's period field never adds a bar: the table has one row, so one period.
    result["period"]["label"] = "Q1 2026"
    assert build_spec(result).periods == ("Q1 2026",)
    comparison = sample("comparison")
    comparison["period"] = {"label": "Q3 2026"}  # ignored when the table names its rows
    assert "Q3 2026" not in build_spec(comparison).periods


def test_all_zero_amounts_are_said_plainly() -> None:
    spec = build_spec(sample("zero"))
    assert spec.all_zero and "All amounts are zero" in spec.caption
    assert render_figure(sample("zero")).png.startswith(b"\x89PNG")
    comparison = sample("comparison")
    for row in comparison["table"]["rows"]:
        for cell in row:
            if cell["column"] != "order_count":
                cell["value"], cell["display"] = "0.00", "USD 0.00"
    zero = build_spec(comparison)
    assert zero.all_zero and zero.caption.endswith("All amounts are zero.")


def test_amounts_that_do_not_stack_are_drawn_as_separate_bars() -> None:
    result = sample("single")
    cells = result["table"]["rows"][0]
    cells[3]["value"], cells[3]["display"] = "92265199.90", "USD 92,265,199.90"  # not net + tax
    spec = build_spec(result)
    assert spec.kind == "single_separate" and "separate bars" in spec.caption
    result = sample("single")
    result["table"]["rows"][0][2]["value"] = "-1.00"  # a negative tax never stacks
    assert build_spec(result).kind == "single_separate"


def test_the_figure_is_deterministic_png() -> None:
    a, b = render_figure(sample("comparison")), render_figure(sample("comparison"))
    assert a.png == b.png and a.png.startswith(b"\x89PNG")


# -- the PDF ------------------------------------------------------------------------------


def test_single_period_pdf_holds_every_published_part() -> None:
    result = sample("single")
    rendered = render_report_pdf(result, "Finance Reader")
    assert rendered.content.startswith(b"%PDF-")
    assert rendered.sha256 == hashlib.sha256(rendered.content).hexdigest()
    assert rendered.filename == "verified-report-sales-summary-q1-2026.pdf"
    text = pdf_text(rendered.content)
    for expected in (
        "Sales summary, Q1 2026",
        "Currency: USD",
        *displays(result, "order_count", "net_sales", "tax_amount", "gross_sales"),
        "Figure 1. Net sales and tax, Q1 2026 (USD).",
        "fulfilled_at",
        "net is tax-exclusive; gross = net + tax",
        "figures_verified_structured_only",
        "FAKE INFERENCE",
        "ev-5a1f2c3d-q1-2026",
        "Prepared by Enterprise AI OS for Finance Reader",
    ):
        assert expected in text, expected
    assert re.search(r"Period:\s*Q1 2026", text)
    # The labels drawn on the chart are exactly the table's strings.
    assert list(rendered.figure_labels) == displays(
        result, "net_sales", "tax_amount", "gross_sales"
    )


def test_comparison_pdf_names_both_periods_and_carries_the_narrative() -> None:
    result = sample("comparison")
    rendered = render_report_pdf(result, "Finance Reader")
    text = pdf_text(rendered.content)
    for expected in (
        "Q1 2026 compared with Q2 2026",
        "Figure 1. Net and gross sales, Q1 2026 and Q2 2026 (USD).",
        "an increase of USD 3,578,555.50",
        "ev-9b7e6d5c-q2-2026",
        *displays(result, "order_count", "net_sales", "tax_amount", "gross_sales"),
    ):
        assert expected in text, expected
    assert sorted(rendered.figure_labels) == sorted(displays(result, "net_sales", "gross_sales"))


def test_arabic_text_is_laid_out_right_to_left_with_isolated_numbers() -> None:
    result = sample("arabic")
    html, labels = build_html(result, "Finance Reader")
    assert f'<h1 dir="rtl">{result["title"]}</h1>' in html
    # Each Arabic period keeps its own direction inside the English sentence around it.
    assert '<bdi dir="rtl">الربع الأول 2026</bdi> compared with <bdi dir="rtl">' in html
    assert '<td class="metric" dir="rtl">صافي المبيعات (بدون ضريبة)</td>' in html
    assert '<td class="num" dir="ltr">EGP 2,450,000.75</td>' in html  # amounts stay LTR
    assert '<p class="bidi" dir="rtl">ارتفع صافي المبيعات' in html
    assert sorted(labels) == sorted(displays(result, "net_sales", "gross_sales"))
    rendered = render_report_pdf(result, "Finance Reader")
    assert rendered.filename == "verified-sales-report.pdf"  # no Latin title to name it
    assert "EGP 2,711,250.00" in pdf_text(rendered.content)


def test_text_direction_follows_the_first_strong_character() -> None:
    assert text_direction("الربع الأول 2026") == "rtl"
    assert text_direction("2026 Q1") == "ltr"
    assert text_direction("EGP 1,234.50 صافي") == "ltr"
    assert text_direction("123") == "ltr"


def test_source_text_cannot_inject_markup_or_fetch_anything() -> None:
    result = sample("single")
    result["title"] = 'Q1 <img src="http://attacker.example/x.png"> 2026'
    result["narrative"] = [{"text": '<link rel="stylesheet" href="https://x.example/a.css">'}]
    html, _ = build_html(result, "Reader")
    assert '<img src="http' not in html and "&lt;img src=&quot;http" in html
    assert render_report_pdf(result, "Reader").content.startswith(b"%PDF-")


def test_any_external_url_stops_the_rendering(monkeypatch: pytest.MonkeyPatch) -> None:
    def with_remote_image(result: dict[str, Any], sender: str) -> tuple[str, tuple[str, ...]]:
        return '<html><body><img src="https://example.com/a.png"></body></html>', ()

    monkeypatch.setattr(pdf_module, "build_html", with_remote_image)
    with pytest.raises(PdfRenderError):
        render_report_pdf(sample("single"), "Reader")


def test_a_result_that_is_not_a_report_is_refused() -> None:
    with pytest.raises(PdfRenderError):
        render_report_pdf({"answer": "a documents answer"}, "Reader")
    with pytest.raises(UnsupportedSource):
        render_short_email({"answer": "x"}, "Reader", "x.pdf")


def test_attachment_file_names_are_safe_ascii() -> None:
    assert attachment_filename({"title": "Sales summary, Q1 2026"}) == (
        "verified-report-sales-summary-q1-2026.pdf"
    )
    assert attachment_filename({"title": '../../etc/passwd"; x'}) == (
        "verified-report-etc-passwd-x.pdf"
    )
    assert attachment_filename({"title": ""}) == "verified-sales-report.pdf"
    assert len(attachment_filename({"title": "A" * 500})) <= 120


# -- the message and the hash ---------------------------------------------------------------


def test_the_body_is_short_and_leaves_every_figure_to_the_pdf() -> None:
    result = sample("comparison")
    subject, body = render_short_email(result, "Finance Reader", "report.pdf")
    assert subject == "Verified report: Sales summary, Q1 2026 compared with Q2 2026"
    assert len(body.splitlines()) <= 12
    assert "Q1 2026 compared with Q2 2026, USD" in body and "Attachment: report.pdf" in body
    assert "Verification: figures_verified_sentences_calculated" in body
    for display in displays(result, "order_count", "net_sales", "tax_amount", "gross_sales"):
        assert display not in body


def test_the_draft_hash_binds_the_attachment_and_keeps_old_hashes() -> None:
    base: dict[str, Any] = {
        "tenant_id": uuid.uuid4(),
        "action_id": uuid.uuid4(),
        "version": 1,
        "recipient_user_id": uuid.uuid4(),
        "recipient_email": "reader@niletech.example",
        "subject": "s",
        "body": "b",
        "source_sha": "a" * 64,
    }
    legacy = draft_sha256(**base)
    import json

    old_formula = hashlib.sha256(
        json.dumps(
            {
                "tenant_id": str(base["tenant_id"]),
                "action_id": str(base["action_id"]),
                "version": 1,
                "recipient_user_id": str(base["recipient_user_id"]),
                "recipient_email": base["recipient_email"],
                "subject": "s",
                "body": "b",
                "source_sha256": "a" * 64,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    assert legacy == old_formula  # drafts stored before attachments still verify
    with_pdf = draft_sha256(**base, attachment_sha="1" * 64, attachment_filename="a.pdf")
    assert with_pdf != legacy
    assert draft_sha256(**base, attachment_sha="2" * 64, attachment_filename="a.pdf") != with_pdf
    assert draft_sha256(**base, attachment_sha="1" * 64, attachment_filename="b.pdf") != with_pdf
    with pytest.raises(ValueError):
        draft_sha256(**base, attachment_sha="1" * 64)


def test_the_message_carries_one_pdf_part_with_the_exact_bytes() -> None:
    rendered = render_report_pdf(sample("single"), "Finance Reader")
    message = build_message(
        sender="Enterprise AI OS <noreply@eaios.local>",
        recipient="reader@niletech.example",
        subject="Verified report",
        body="Hello,\n\nAttached.",
        message_id="<k@eaios.local>",
        attachment=MailAttachment(rendered.filename, rendered.content),
    )
    parsed = message_from_bytes(message.as_bytes(policy=SMTP_POLICY), policy=SMTP_POLICY)
    assert parsed.get_content_type() == "multipart/mixed"
    assert parsed["Message-ID"] == "<k@eaios.local>"
    body = parsed.get_body(preferencelist=("plain",))
    assert body is not None
    assert body.get_content().replace("\r\n", "\n").strip() == "Hello,\n\nAttached."
    (part,) = list(parsed.iter_attachments())
    assert part.get_content_type() == "application/pdf"
    assert part.get_filename() == rendered.filename
    assert hashlib.sha256(part.get_content()).hexdigest() == rendered.sha256
    # Without an attachment the message stays the single text part it always was.
    plain = build_message(
        sender="a@b", recipient="c@d", subject="s", body="b", message_id="<m@eaios.local>"
    )
    assert plain.get_content_type() == "text/plain"
