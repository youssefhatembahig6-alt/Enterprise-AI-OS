"""How the Consultant reads a sales question: what is asked of the records, over which dates, and
what stays open. The names, dates and wordings are made up here, in English and Arabic."""

from __future__ import annotations

import time
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.consultant import authority, calc, dates, sales, targets
from app.consultant import sales_text as say
from app.consultant.decide import Decision, Draft, SalesFact
from app.consultant.evidence import Item
from app.consultant.sales_answer import SalesRead
from app.consultant.understand import read_frame
from app.reporting import analysis as an
from app.reporting.router import span
from app.reporting.sales_request import SalesRequest, build, whole_data

FIRST, LAST = date(2023, 2, 1), date(2025, 9, 30)
VOCAB = an.vocab_from(
    [("region", "GULF"), ("region", "EUROPE"), ("country", "EG"), ("country", "AE"),
     ("product", "Tern Router"), ("product", "Heron Switch"), ("tier", "Hardware")],
    ["Palm Trading (AC-7)", "Delta Foods (AC-8)"],
)  # fmt: skip


def read(question: str) -> sales.Reading:
    frame = read_frame(question, None, company="Corvid")
    return sales.read(
        frame.question, frame.operation, frame.also, frame.gaps, VOCAB, FIRST, LAST, ("Corvid",)
    )


def one(question: str) -> SalesRequest:
    got = read(question)
    assert not got.gaps, (question, got)
    (request,) = got.requests
    return request


def labels(request: SalesRequest) -> list[str]:
    return [p.label for p in request.periods]


# -- order ---------------------------------------------------------------------------------------

RANKED: list[tuple[str, str, str, int | None, bool]] = [
    ("Rank our four largest accounts by net revenue.", "customer", "desc", 4, False),
    ("Which six clients buy the most from us?", "customer", "desc", 6, False),
    ("Who is our biggest customer?", "customer", "desc", None, True),
    ("Which product earned least in H1 2025?", "product", "asc", None, True),
    ("What are the three weakest products by sales?", "product", "asc", 3, False),
    ("Which market had the largest sales share?", "region", "desc", None, True),
    ("What was our strongest month for sales?", "month", "desc", None, True),
    ("Which quarter was our best?", "quarter", "desc", None, True),
    ("Which goods sell the worst?", "product", "asc", 5, False),
    ("Top 2 countries by revenue in 2024", "country", "desc", 2, False),
    ("من هم أكبر خمسة عملاء حسب المبيعات؟", "customer", "desc", 5, False),
    ("ما المنتج الأقل مبيعًا خلال شهر يونيو؟", "product", "asc", None, True),
    ("ما هي أفضل ثلاث مناطق من حيث المبيعات؟", "region", "desc", 3, False),
    ("List the top 4 products measured by sales.", "product", "desc", 4, False),
    ("Which product brings in the most money?", "product", "desc", None, True),
]


@pytest.mark.parametrize(("question", "dimension", "order", "limit", "single"), RANKED)
def test_an_order_of_customers_products_or_places(
    question: str, dimension: str, order: str, limit: int | None, single: bool
) -> None:
    request = one(question)
    assert (request.dimension, request.order) == (dimension, order)
    assert request.single is single
    if not single:
        assert request.limit == limit


# -- periods -------------------------------------------------------------------------------------

DATED = [
    ("Did revenue rise from the first quarter to the second quarter of 2025?",
     True, ["Q1 2025", "Q2 2025"]),
    ("Compare May with June 2025 sales.", True, ["May 2025", "June 2025"]),
    ("How much did we sell between January and March 2025 combined?", False, ["Q1 2025"]),
    ("What were net sales in Q4 2023?", False, ["Q4 2023"]),
    ("Why did our revenue fall in August 2025?", True, ["July 2025", "August 2025"]),
    ("Why did sales increase in January 2025?", True, ["December 2024", "January 2025"]),
    ("Did sales improve in Q1 2025?", True, ["Q4 2024", "Q1 2025"]),
    ("Were sales in May 2025 higher than the month before?", True, ["April 2025", "May 2025"]),
    ("How did sales in Q2 2025 compare with a year earlier?", True, ["Q2 2024", "Q2 2025"]),
    ("How did sales last quarter compare with the quarter before?", True, ["Q2 2025", "Q3 2025"]),
    ("How did Q3 2025 sales compare with Q3 2024?", True, ["Q3 2025", "Q3 2024"]),
    ("What were sales in 2024?", False, ["2024"]),
    ("What were our total sales?", False, []),
    ("هل ارتفعت المبيعات من الربع الأول إلى الربع الثاني من عام ٢٠٢٥؟",
     True, ["Q1 2025", "Q2 2025"]),
    ("لماذا انخفضت المبيعات في مارس 2025؟", True, ["February 2025", "March 2025"]),
    ("كم بلغت المبيعات من يناير إلى مارس 2025؟", False, ["Q1 2025"]),
]  # fmt: skip


@pytest.mark.parametrize(("question", "compared", "wanted"), DATED)
def test_the_dates_that_are_asked_and_no_others(
    question: str, compared: bool, wanted: list[str]
) -> None:
    request = one(question)
    assert (request.comparison, labels(request)) == (compared, wanted)


@pytest.mark.parametrize(
    ("question", "wanted"),
    [
        # Without a year: the latest that the records cover in full.
        ("What were sales in September?", ["September 2025"]),
        ("What were sales in October?", ["October 2024"]),
        ("What were sales in the fourth quarter?", ["Q4 2024"]),
        ("What were sales in January?", ["January 2025"]),
        ("Compare December with January sales.", ["December 2024", "January 2025"]),
    ],
)
def test_a_date_without_a_year_is_the_latest_one_covered(question: str, wanted: list[str]) -> None:
    got = read(question)
    assert labels(got.requests[0]) == wanted and got.dated.latest


@pytest.mark.parametrize(
    ("question", "start", "end"),
    [
        ("What were sales since March 2025?", date(2025, 3, 1), LAST),
        ("What were sales until March 2024?", FIRST, date(2024, 3, 31)),
        ("What were sales before March 2024?", FIRST, date(2024, 2, 29)),  # a leap year
        ("What were sales after Q2 2025?", date(2025, 7, 1), LAST),
    ],
)
def test_one_written_boundary(question: str, start: date, end: date) -> None:
    (period,) = one(question).periods
    assert (period.start, period.end) == (start, end)


def test_the_period_before_crosses_the_year_and_keeps_its_kind() -> None:
    asked = dates.resolve("Did sales change in Q1 2024?", FIRST, LAST, change=True)
    assert asked is not None and asked.before
    assert [(p.start, p.end) for p in asked.periods] == [
        (date(2023, 10, 1), date(2023, 12, 31)),
        (date(2024, 1, 1), date(2024, 3, 31)),
    ]
    assert dates.resolve("Sales in the spring of 2024", FIRST, LAST) is None


# -- part of the company -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "part"),
    [
        ("What were sales in the Gulf in Q1 2025?", ("region", "GULF")),
        ("How much did we sell in Egypt in Q1 2025?", ("country", "EG")),
        ("Sales of the Tern Router in Q1 2025", ("product", "Tern Router")),
        ("How much did Palm Trading buy in Q1 2025?", ("customer", "Palm Trading (AC-7)")),
        ("كم بلغت المبيعات في الخليج في الربع الأول من 2025؟", ("region", "GULF")),
    ],
)
def test_a_named_part_is_a_filter(question: str, part: tuple[str, str]) -> None:
    assert one(question).filters == (part,)


def test_the_names_written_with_capitals_are_looked_up() -> None:
    assert sales.customer_hints("Compare Palm Trading and Delta Foods sales in Q2 2025.") == [
        "Palm Trading",
        "Delta Foods",
    ]
    assert "Palm Trading" in sales.customer_hints("How much did Palm Trading buy in Q1 2025?")
    assert sales.customer_hints("What were sales in Q1 2025?") == []


# -- what stays open ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "gap"),
    [
        ("Which salesperson sold the most in Q1 2025?", "grouped_sales"),
        ("Which customer grew most from Q1 to Q2 2025?", "grouped_sales"),
        ("Which region grew fastest?", "two_periods"),
        ("What were sales to new customers in Q1 2025?", "sales_scope"),
        ("What were gross sales in Q1 2025?", "sales_scope"),
        ("What were sales excluding the Gulf in Q1 2025?", "sales_scope"),
        ("What were sales above USD 5,000 in Q1 2025?", "sales_scope"),
        ("What were sales after the launch?", "periods"),
        ("What were sales in the spring of 2025?", "periods"),
        ("What were sales to Falcon Shipping in Q1 2025?", "sales_scope"),
        ("Top customers in Q1 2025 excluding Palm Trading", "grouped_sales"),
        ("Are we meeting our 2025 sales target?", "target"),
    ],
)
def test_what_the_records_cannot_give_stays_open(question: str, gap: str) -> None:
    assert gap in read(question).gaps, read(question)


def test_a_plan_for_a_time_ahead_gets_history_and_a_question_about_it_does_not() -> None:
    planned = read("Which region should we prioritise in 2026?")
    assert planned.planned and [p.label for p in planned.ahead] == ["2026"]
    assert labels(planned.requests[0]) == []  # all the records, never a forecast
    asked = read("Which region will sell most in 2026?")
    assert not asked.ahead and all(labels(r) != [] for r in asked.requests)


# -- the plan the shared engine runs --------------------------------------------------------------


def test_a_request_is_a_plan_of_the_report_engine() -> None:
    q1, q2 = span((2025, 1), (2025, 3)), span((2025, 4), (2025, 6))
    assert q1 and q2
    order = SalesRequest(periods=(q1,), dimension="customer", order="desc", limit=3)
    plan = build(order, VOCAB, FIRST, LAST, ("FULFILLED",))
    assert isinstance(plan, an.Plan)
    assert plan.dims == ("customer",) and plan.periods == (q1,) and plan.order == "desc"
    assert "FULFILLED" in str(an.compile_sql(plan))
    everything = build(SalesRequest(), VOCAB, FIRST, LAST, ("FULFILLED",))
    assert everything.periods == (whole_data(FIRST, LAST),)
    two = build(SalesRequest(periods=(q1, q2), comparison=True), VOCAB, FIRST, LAST, ("FULFILLED",))
    assert two.compared and two.periods == (q1, q2)


# -- targets -------------------------------------------------------------------------------------


def line(text: str, status: str = "approved", context: Any = None, kind: str = "document") -> Item:
    return Item(id="e1", source_type=kind, title="Targets", quote=text, shown=text,
                status=status, context=context or authority.DocContext())  # fmt: skip


def against(*items: Item, sold: str = "900000", currency: str = "USD") -> tuple[Draft, SalesRead]:
    quarter = span((2025, 1), (2025, 3))
    assert quarter
    draft = Draft(Decision("conditional", "facts_only"), [], [], [], [], [], [], [], [], [])
    read = SalesRead(gaps=("target",), periods=(quarter,))
    fact = SalesFact("Net sales", "e9", ar="", values={"Q1 2025": (Decimal(sold), currency)})
    targets.compare(draft, items, [fact], read, (FIRST, LAST), date(2025, 11, 3), ("Corvid",))
    return draft, read


GOOD = "The net sales target for Q1 2025 is USD 1,000,000."


def test_an_approved_target_is_set_beside_the_actual_sales() -> None:
    draft, read = against(line(GOOD))
    assert read.gaps == () and [c.kind for c in draft.calculations] == ["difference", "share"]
    assert [str(c.result) for c in draft.calculations] == ["-100000.00", "90.0"]
    ((english, arabic),) = read.leads
    assert "USD 1,000,000" in english and "USD 100,000" in english and "90%" in english
    assert "USD 1,000,000" in arabic
    draft, read = against(line(GOOD), sold="1250000")
    assert str(draft.calculations[1].result) == "125.0"


@pytest.mark.parametrize(
    "item",
    [
        line(GOOD, "unknown"),
        line(GOOD, "draft"),
        line(GOOD, "superseded"),
        line(GOOD, "approved", authority.DocContext("draft")),
        line(GOOD, "approved", authority.DocContext("approved", authority.Dates(approved=date(2025, 11, 4)))),
        line(GOOD, "approved", authority.DocContext("approved", authority.Dates(expires=date(2024, 12, 31)))),
        line(GOOD, kind="slack"),
        line("The proposed net sales target for Q1 2025 is USD 1,000,000."),
        line("The net sales target for Q2 2025 is USD 1,000,000."),
        line("The net sales target for 2025 is USD 1,000,000."),
        line("The net sales target for Q1 is USD 1,000,000."),
        line("The Gulf net sales target for Q1 2025 is USD 1,000,000."),
        line("The gross sales target for Q1 2025 is USD 1,000,000."),
        line("The net sales target for Q1 2025 is EUR 1,000,000."),
        line("The net sales target for Q1 2025 is 1,000,000."),
        line("The net sales target for Q1 2025 is USD 1,000,000 to USD 1,200,000."),
        line("Net sales in Q1 2025 were USD 1,000,000."),
        line("The sales hiring target for Q1 2025 costs USD 1,000,000."),
    ],
)  # fmt: skip
def test_any_other_line_is_not_a_target_to_compare(item: Item) -> None:
    draft, read = against(item)
    assert read.gaps == ("target",) and not draft.calculations and not read.leads


def test_two_targets_that_disagree_are_not_chosen_between() -> None:
    other = line("The net sales target for Q1 2025 is USD 1,100,000.")
    assert against(line(GOOD), other)[1].gaps == ("target",)
    assert against(line(GOOD), line(GOOD))[1].gaps == ()


# -- arithmetic ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after", "difference", "percent", "ending"),
    [
        ("200", "250", "50.00", "25.0", "+25%"),
        ("400", "399", "-1.00", "-0.3", "-0.3%"),  # -0.25 is rounded away from zero
        ("3", "3", "0.00", "0.0", ": 0%"),
        ("90000", "90001", "1.00", "0.0", "<0.1%"),
        ("1000", "2150.555", "1150.56", "115.1", "+115.1%"),
    ],
)
def test_a_change_is_exact_and_rounded_once(
    before: str, after: str, difference: str, percent: str, ending: str
) -> None:
    a = calc.Input("a", Decimal(before), "money", "USD", "e1")
    b = calc.Input("b", Decimal(after), "money", "USD", "e1")
    assert Decimal(difference) == calc.difference("k1", a, b, "d").result
    change = calc.percent_change("k2", a, b, "c")
    assert change.result == Decimal(percent) and change.label.endswith(ending)


def test_no_percentage_from_zero_and_none_across_currencies() -> None:
    zero = calc.Input("a", Decimal(0), "money", "USD", "e1")
    five = calc.Input("b", Decimal(5), "money", "USD", "e1")
    euro = calc.Input("c", Decimal(5), "money", "EUR", "e1")
    with pytest.raises(calc.CalculationError):
        calc.percent_change("k1", zero, five, "c")
    with pytest.raises(calc.CurrencyMismatch):
        calc.difference("k1", five, euro, "d")
    with pytest.raises(calc.CurrencyMismatch):
        calc.share("k1", five, euro, "s")


# -- wording ---------------------------------------------------------------------------------------


def test_every_fixed_sentence_has_both_languages() -> None:
    pairs = [v for k, v in vars(say).items() if k.isupper() and not k.startswith("_")
             and isinstance(v, tuple)]  # fmt: skip
    flat = [p for v in pairs for p in (v if isinstance(v[0], tuple) else (v,))]
    assert len(flat) >= 8
    for english, arabic in flat:
        assert english.isascii() or "\u2019" in english, english
        assert any("\u0600" <= c <= "\u06ff" for c in arabic), arabic


def test_long_and_hostile_questions_are_read_quickly() -> None:
    started = time.monotonic()
    for text in (
        "sales " * 2000,
        "from Q1 to " * 900 + "2025",
        "Palm Trading and " * 700,
        "المبيعات من " * 900,
        "the month before " * 900,
    ):
        read(text[:6000])
    assert time.monotonic() - started < 6
