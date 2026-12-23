"""What a report says of its sales total beside the amount: "(forecast)", "(gross)", "(North
America only)" (plan PR 7, second review of PR 125). Such a figure is never stated as the plain
total, never loses those words in a sentence that a model wrote, and is never compared with the
order register's net sales."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.documents import checked, named_report, report_total
from app.documents.checked import Plan, Scan
from app.documents.parsers import parse_markdown
from app.reporting.router import extract_periods
from tests.unit.test_report_total import ASKED, STATED, TITLE, answer, plan, source

TOTAL = "Total revenue was $125,000.00"
Q3 = extract_periods("Q3 2026")[0]
COMPARED = (
    "What was Q3 2026 revenue according to the quarterly sales report, and does it match the"
    " order register?"
)
REVIEWED = [
    "(forecast)",
    "(target)",
    "(budget)",
    "(projected)",
    "(gross)",
    "(North America only)",
    "(not actual)",
]


def as_stored(text: str) -> str:
    """The text as the application keeps it: headings without their "#"."""

    return parse_markdown(text.encode()).text


def beside_the_register(body: str, *, stored: bool = False) -> Plan:
    both = named_report.split_register(COMPARED)
    assert both is not None
    question = both[0]
    ask = named_report.asked(question)
    assert ask is not None
    text = f"# {TITLE}\n\n{body}\n"
    scan = Scan((source(TITLE, as_stored(text) if stored else text),))
    found = named_report.plan(ask, scan, date(2026, 12, 23), question, "NileTech", compare=True)
    assert found is not None
    return found


# -- extraction -----------------------------------------------------------------------------

AFTER = [
    *(f"{TOTAL} {q}." for q in REVIEWED),
    *(f"Total revenue: $125,000.00 {q}" for q in REVIEWED),
    *(f"| Metric | Value |\n|---|---|\n| Total revenue | $125,000.00 {q} |" for q in REVIEWED),
    f"{TOTAL}, forecast.",
    f"{TOTAL}, a forecast.",
    f"{TOTAL} \u2014 forecast.",
    f"{TOTAL} - budget.",
    f"{TOTAL} [forecast].",
    f"{TOTAL} (Q3 2026, forecast).",
    f"{TOTAL} (USD, gross).",
    f"{TOTAL}, on a gross basis.",
    f"{TOTAL}, on a forecast basis.",
    f"{TOTAL}, excluding VAT.",
    f"{TOTAL} (incl. VAT).",
    f"{TOTAL}, net of returns.",
    f"{TOTAL}, less $5,000.00.",
    f"{TOTAL}, with VAT of 14%.",
    f"{TOTAL} (net).",
    f"{TOTAL}, North America only.",
    f"{TOTAL}, mostly from EMEA.",
    f"{TOTAL} (Gulf).",
    f"{TOTAL} from online sales.",
    f"{TOTAL} (from 97 enterprise orders).",
    f"{TOTAL}, which is the target.",
    f"{TOTAL}, and this is a forecast.",
    f"{TOTAL}; the figure is gross.",
    f"{TOTAL}, if all orders close.",
    f"{TOTAL} under the base case.",
    f"{TOTAL} (restated).",
    f"{TOTAL} (unaudited).",
    f"{TOTAL}, subject to audit.",
    # Nobody can tell what these say, so they are not taken as harmless.
    f"{TOTAL} (see note 3).",
    f"{TOTAL} (LE).",
    f"{TOTAL} (a).",
    f"{TOTAL} (?).",
    f"{TOTAL}\u00b9.",
    f"{TOTAL}*.\n\n* Excludes the Gulf.",
]
ELSEWHERE = [
    f"{TOTAL}. This is a forecast.",
    f"{TOTAL}. This figure is gross.",
    f"{TOTAL}. It is not an actual figure.",
    f"{TOTAL}. North America only.",
    f"{TOTAL}. (Forecast.)",
    f"{TOTAL}. It covers the Gulf.",
    f"{TOTAL}.\nNote: figures are forecasts.",
    f"{TOTAL}.\n\nN.B. these are budget numbers.",
    f"{TOTAL}.\n\nRevenue includes VAT.",
    f"{TOTAL}.\n\nRevenue excludes refunds of $5,000.00.",
    f"{TOTAL}.\n\nThe Gulf is not included.",
    f"{TOTAL}.\n\nReturns have not been deducted.",
    f"{TOTAL}.\n\nThese totals cover 10 of 12 branches.",
    f"{TOTAL}.\n\nThe Cairo branch has not reported yet.",
    f"{TOTAL}.\n\nWe show sales before discounts throughout.",
    f"{TOTAL}.\n\nBy revenue we mean invoiced sales including tax.",
    f"{TOTAL}. Please treat this as an estimate.",
    f"{TOTAL}. Consider it a ceiling.",
    f"{TOTAL}. Actuals will be published later.",
    f"{TOTAL}. Actual revenue was $110,000.00.",
    f"{TOTAL}. The actual figure was $110,000.00.",
    f"{TOTAL}. {TOTAL} (forecast).",
    f"This is our forecast for Q3 2026.\n\n{TOTAL}.",
    f"The figures below are forecasts.\n\n{TOTAL}.",
    f"Figures cover North America only.\n\n{TOTAL}.",
    f"This report covers EMEA.\n\n{TOTAL}.",
    f"Scope: North America\n\n{TOTAL}.",
    f"Basis: gross\n\n{TOTAL}.",
    f"Status: Forecast\n\n{TOTAL}.",
]
CELLS = [
    "| Metric | Value | Basis |\n|---|---|---|\n| Total revenue | $125,000.00 | Forecast |",
    "| Metric | Value | Note |\n|---|---|---|\n| Total revenue | $125,000.00 | North America only |",
    "| Metric | Forecast |\n|---|---|\n| Total revenue | $125,000.00 |",
    "| Metric | Value |\n|---|---|\n| Total revenue (forecast) | $125,000.00 |",
    "| Region | Amount |\n|---|---|\n| Total revenue | $125,000.00 |",
    "| Total revenue | $125,000.00 | gross |",
]


SECTIONS = [
    f"## {heading}\n\n{between}{TOTAL}."
    for heading in ("Forecast", "Budget", "Prior year", "North America region")
    for between in ("", "The board approved it on 3 July after a long review of the regions.\n\n")
]


@pytest.mark.parametrize("stored", [False, True])
@pytest.mark.parametrize("body", [*AFTER, *ELSEWHERE, *CELLS, *SECTIONS])
def test_a_qualified_amount_is_not_the_plain_total(body: str, stored: bool) -> None:
    found = beside_the_register(body, stored=stored)
    assert found.only and not found.statements and found.stated is None
    assert named_report.not_compared(Q3) in found.gaps


PLAIN = [
    f"{TOTAL}.",
    f"{TOTAL} (Q3 2026).",
    f"{TOTAL} (USD).",
    f"{TOTAL} (actual).",
    f"{TOTAL} (from 97 orders).",
    f"{TOTAL} for the whole company.",
    "Actual total revenue was $125,000.00.",
    # A comparison names another amount, period or goal; the total stays what it is.
    f"{TOTAL} (+5%).",
    f"{TOTAL} (up 5% year on year).",
    f"{TOTAL} (Q2 2026: $110,000.00).",
    f"{TOTAL} (target: $120,000.00).",
    f"{TOTAL} against a forecast of $120,000.00.",
    f"{TOTAL}, up 5% on the forecast.",
    f"{TOTAL}, up from $110,000.00 in Q3 2025.",
    f"{TOTAL}, 13.6% higher than in Q3 2025.",
    f"{TOTAL}, reaching 101.6% of the combined quarterly target of $123,000.00.",
    f"{TOTAL}, beating the target by 4%.",
    f"{TOTAL}, and the forecast was $120,000.00.",
    f"{TOTAL} and gross profit was $5,000.00.",
    f"{TOTAL} and the Gulf grew 12%.",
    f"{TOTAL}, driven by renewals in EMEA and the Gulf.",
    f"{TOTAL}, our best quarter so far.",
    f"{TOTAL}. This was 5% above Q2 2026.",
    f"{TOTAL}. The meeting asked for a forecast.",
    # What the text says of other figures, periods and matters.
    f"{TOTAL}.\n\nAll figures are in USD.",
    f"{TOTAL}.\n\nFigures may not sum due to rounding.",
    f"{TOTAL}.\n\nQ4 2026 figures are forecasts.",
    f"{TOTAL}.\n\nSales were better than expected.",
    f"{TOTAL}.\n\nThis document is for internal use only.",
    f"{TOTAL}.\n\n## Outlook\n\nThe figures below are forecasts.\n\nQ4 revenue: $130,000.00",
    f"This report shows NileTech's sales for Q3 2026.\n\n{TOTAL}.",
    f"Scope: whole company\n\n{TOTAL}.",
    f"Basis: actual\n\n{TOTAL}.",
    "| Metric | Q3 2026 | Q3 2025 | Change |\n|---|---|---|---|\n"
    "| Total revenue | $125,000.00 | $110,000.00 | +13.6% |",
]


@pytest.mark.parametrize("stored", [False, True])
@pytest.mark.parametrize("body", PLAIN)
def test_a_plain_total_is_still_stated_and_compared(body: str, stored: bool) -> None:
    text = answer(body)
    assert text is not None and " of $125,000.00 for Q3 2026" in text
    found = beside_the_register(body, stored=stored)
    assert len(found.statements) == 1 and found.stated is not None and not found.gaps
    assert found.stated.quote and named_report.comparable(found.stated)
    assert named_report.compared(found.stated, Decimal("90000"), "USD")


@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize(
    "note",
    [
        "Q3 2026 figures are\npreliminary until the year-end audit.",
        "Note: all figures are unaudited.",
        "These figures are not final.",
        "**Status:** Preliminary",
        # What the order register counts, too.
        "Pending and cancelled orders are excluded from this figure.",
        "Sales figures include only fulfilled orders.",
    ],
)
def test_what_the_report_adds_to_an_actual_total_is_repeated(note: str, before: bool) -> None:
    parts = [f"{TOTAL}.", note]
    body = "\n\n".join(reversed(parts) if before else parts)
    found = beside_the_register(body, stored=True)
    total, told = found.statements
    quoted = " ".join(note.replace("**", "").split())
    assert (
        checked.problem({"text": told.text, "facts": list(told.facts), "worked": []}, [note])
        is None
    )
    assert "$125,000.00" in total.text and quoted in told.text and quoted in (told.arabic or "")
    assert [s.quote for s in told.spans] == [note.lstrip("*")]  # cited like any other
    assert found.stated is not None


def test_what_the_report_says_of_its_figures_reaches_an_answer_by_the_model() -> None:
    note = "The figures below are forecasts."
    found = plan(ASKED, source(TITLE, f"# {TITLE}\n\n{note}\n\n{TOTAL}.\n"))
    assert found.only and not found.statements
    ((english, arabic),) = found.gaps
    assert note in english and note in arabic
    assert [d.document_id for d in found.consulted] == list(found.only)  # permission is rechecked


# -- verification ---------------------------------------------------------------------------


@pytest.mark.parametrize("qualifier", REVIEWED)
def test_a_models_sentence_keeps_the_qualification(qualifier: str) -> None:
    source_says = f"{TOTAL} {qualifier}."
    wrong = report_total.misread(f"{TOTAL}.", source_says)
    assert wrong is not None and qualifier.strip("()") in wrong
    assert report_total.misread(source_says, source_says) is None
    # The model may quote less than the sentence.
    passage = f"# {TITLE}\n\n{source_says}\n"
    assert report_total.misread(f"{TOTAL}.", TOTAL, passage) == wrong
    assert report_total.misread(f"{TOTAL} {qualifier}.", TOTAL, passage) is None


@pytest.mark.parametrize(
    ("said", "quote"),
    [
        (f"{TOTAL}.", f"{TOTAL}, forecast."),
        (f"{TOTAL}.", f"{TOTAL}, excluding EMEA."),
        (f"{TOTAL}.", f"{TOTAL} (see note 3)."),
        (f"{TOTAL}.", f"{TOTAL}. This is a forecast."),
        (f"{TOTAL}.", "In North America, total revenue was $125,000.00."),
        (f"{TOTAL}.", "Gulf revenue was $125,000.00."),
        (f"{TOTAL}.", "Forecast total revenue was $125,000.00."),
        (f"{TOTAL}.", "Revenue was $130,000.00 against a target of $125,000.00."),
        (f"{TOTAL}.", "| Metric | Forecast |\n|---|---|\n| Total revenue | $125,000.00 |"),
        (f"{TOTAL}.", "| Total revenue | $125,000.00 | Forecast |"),
        (f"{TOTAL}.", "| Region | Q3 total |\n|---|---|\n| Gulf | $125,000.00 |"),
        ("Actual total revenue was $125,000.00.", f"{TOTAL} (not actual)."),
        ("Forecast revenue was $125,000.00.", f"{TOTAL} (North America only)."),
    ],
)
def test_a_dropped_or_changed_qualification_is_refused(said: str, quote: str) -> None:
    assert report_total.misread(said, quote) is not None


@pytest.mark.parametrize(
    ("said", "quote"),
    [
        ("The forecast total revenue was $125,000.00.", f"{TOTAL} (forecast)."),
        ("Total revenue was projected at $125,000.00.", f"{TOTAL} (projection)."),
        ("In North America, revenue was $125,000.00.", f"{TOTAL} (North America only)."),
        ("Total revenue of $125,000.00 is not an actual figure.", f"{TOTAL} (not actual)."),
        ("The revenue target was $125,000.00.", "Revenue was $5.00 of a target of $125,000.00."),
        (
            "Gulf revenue was $125,000.00.",
            "| Region | Q3 total |\n|---|---|\n| Gulf | $125,000.00 |",
        ),
        *((f"{TOTAL} in Q3 2026.", body) for body in PLAIN[:24]),
    ],
)
def test_a_sentence_that_keeps_it_or_has_none_to_keep_passes(said: str, quote: str) -> None:
    assert report_total.misread(said, quote) is None


@pytest.mark.parametrize("stored", [False, True])
@pytest.mark.parametrize(
    "body",
    [
        *(body for body, _ in STATED),
        *PLAIN,
        f"{TOTAL} for the third quarter of 2026.",
        f"{TOTAL} for the quarter from 97 orders.",
        f"{TOTAL} for the period 1 July 2026 to 30 September 2026.",
        "Total revenue was $1,234,567.00, or about $1.2 million.",
        "- Total revenue: **$125,000.00**\n- Orders: 97",
    ],
)
def test_what_the_rules_state_passes_the_check_before_publication(body: str, stored: bool) -> None:
    """The check reads the same words again; it may not refuse a total that is certain."""

    found = beside_the_register(body, stored=stored)
    assert found.statements
    for statement in found.statements:
        for span in statement.spans:
            assert report_total.misread(statement.text, span.quote) is None
    if found.stated is not None:
        assert named_report.comparable(found.stated)


# -- beside the register --------------------------------------------------------------------


@pytest.mark.parametrize("qualifier", REVIEWED)
def test_a_qualified_figure_is_not_compared_with_net_sales(qualifier: str) -> None:
    """The comparison reads the cited words itself, whatever took the amount from them."""

    plain = checked.Stated("$125,000.00", "total revenue", Q3, f"{TOTAL}.")
    stated = replace(plain, quote=f"{TOTAL} {qualifier}.")
    assert named_report.comparable(plain) and not named_report.comparable(stated)
    for register in ("90000", "125000"):  # not even when the two happen to be equal
        assert named_report.compared(plain, Decimal(register), "USD")
        assert named_report.compared(stated, Decimal(register), "USD") == []
    assert named_report.why_not(stated) == named_report.not_compared(Q3)


def test_net_sales_are_compared_and_gross_sales_or_another_currency_are_not() -> None:
    net = checked.Stated("$5.00", "net sales", Q3, "Net sales were $5.00.")
    gross = checked.Stated("$5.00", "gross sales", Q3, "Gross sales were $5.00.")
    euro = checked.Stated("EUR 5.00", "net sales", Q3, "Net sales were EUR 5.00.")
    assert named_report.compared(net, Decimal("7.50"), "USD")
    assert named_report.compared(gross, Decimal("7.50"), "USD") == []
    assert named_report.compared(euro, Decimal("7.50"), "USD") == []
    assert named_report.why_not(gross) == named_report.NOT_COMPARABLE
