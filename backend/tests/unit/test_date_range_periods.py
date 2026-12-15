"""Synthetic regression tests for Part 4: date-range interpretation and financial
reporting period handling.

All fixtures and examples are synthetic and test general parsing, planning, filter
preservation, Arabic/English parity, inclusive SQL bounds, and fallback safeguards.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import date
from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from app.chat import translation as tr
from app.reporting import analysis as an
from app.reporting import coverage as cov
from app.reporting import requirements as req
from app.reporting import router, snapshot
from app.reporting.contracts import AbstentionCode, Period, ReportProfile
from app.reporting.sql_guard import validate_sql
from app.reporting.workflow import ReportWorkflow, WorkflowDeps

FIRST = date(2024, 7, 1)
REF = date(2026, 6, 30)

PROFILE = ReportProfile(
    report_key="sales.fulfilled",
    resource_id=uuid.uuid4(),
    version=1,
    title="Fulfilled sales",
    currency="USD",
    date_basis="order_date",
    included_statuses=("FULFILLED",),
    status_domain=("FULFILLED", "PENDING", "CANCELLED"),
    net_measure="subtotal",
    tax_measure="tax",
    gross_measure="total",
    tax_treatment="net sales are tax-exclusive; gross = net + tax",
    periods=("quarter", "month"),
    fiscal_year_start_month=1,
)

VOCAB = an.Vocab(
    values={
        "region": ("GULF", "EUROPE", "NORTH_AFRICA"),
        "country": ("EG", "AE", "SA"),
        "tier": ("ENTERPRISE", "SMB"),
        "product": ("Analytics Workspace", "Cloud Gateway"),
        "customer": ("Acme Holdings (AC-042)", "Northwind Traders (NW-010)"),
        "sku": ("AW-1001",),
        "order_status": ("FULFILLED", "CANCELLED", "PENDING"),
        "invoice_status": ("PAID", "OPEN", "OVERDUE"),
    }
)


class TestExplicitAndCrossYearRanges:
    @pytest.mark.parametrize(
        ("question", "start", "end"),
        [
            ("Fulfilled net sales from January to June 2026", date(2026, 1, 1), date(2026, 6, 30)),
            ("Fulfilled net sales from Jan to Mar 2026", date(2026, 1, 1), date(2026, 3, 31)),
            (
                "Fulfilled net sales between January 2025 and May 2025",
                date(2025, 1, 1),
                date(2025, 5, 31),
            ),
            (
                "Fulfilled net sales between July 2024 and June 2026",
                date(2024, 7, 1),
                date(2026, 6, 30),
            ),
            (
                "Fulfilled net sales from November 2025 to February 2026",
                date(2025, 11, 1),
                date(2026, 2, 28),
            ),
            (
                "Fulfilled net sales from Q1 2025 to Q2 2026",
                date(2025, 1, 1),
                date(2026, 6, 30),
            ),
            ("Fulfilled net sales from Q1 to Q3 2025", date(2025, 1, 1), date(2025, 9, 30)),
            (
                "Fulfilled net sales between Q1 2025 and Q4 2025",
                date(2025, 1, 1),
                date(2025, 12, 31),
            ),
            ("Fulfilled net sales in H1 2026", date(2026, 1, 1), date(2026, 6, 30)),
            ("Fulfilled net sales in the first half of 2026", date(2026, 1, 1), date(2026, 6, 30)),
            (
                "Fulfilled net sales in the second half of 2025",
                date(2025, 7, 1),
                date(2025, 12, 31),
            ),
            (
                "Fulfilled net sales from 2025-07-01 through 2026-06-30",
                date(2025, 7, 1),
                date(2026, 6, 30),
            ),
        ],
    )
    def test_continuous_ranges_extract_as_single_inclusive_period(
        self, question: str, start: date, end: date
    ) -> None:
        periods = router.extract_periods(question)
        assert len(periods) == 1
        assert (periods[0].start, periods[0].end) == (start, end)
        # _named_periods must not double-add bare month/quarter tokens from inside the range.
        named = req._named_periods(question)
        assert len(named) == 1
        assert (named[0].start, named[0].end) == (start, end)

    @pytest.mark.parametrize(
        ("text", "start", "end"),
        [
            ("Q1 2025 to Q2 2026", date(2025, 1, 1), date(2026, 6, 30)),
            ("Q1 to Q3 2025", date(2025, 1, 1), date(2025, 9, 30)),
            ("H1 2026", date(2026, 1, 1), date(2026, 6, 30)),
            ("first half of 2026", date(2026, 1, 1), date(2026, 6, 30)),
        ],
    )
    def test_written_period_and_read_period_support_quarter_ranges_and_halves(
        self, text: str, start: date, end: date
    ) -> None:
        wp = router.written_period(text)
        rp = an.read_period(text)
        assert wp is not None and (wp.start, wp.end) == (start, end)
        assert rp is not None and (rp.start, rp.end) == (start, end)


class TestComparisonsVsContinuousRanges:
    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            (
                "Compare July 2024 to June 2025 with July 2025 to June 2026",
                [(date(2024, 7, 1), date(2025, 6, 30)), (date(2025, 7, 1), date(2026, 6, 30))],
            ),
            (
                "Compare January to June 2025 vs January to June 2026",
                [(date(2025, 1, 1), date(2025, 6, 30)), (date(2026, 1, 1), date(2026, 6, 30))],
            ),
            (
                "Compare Q1 2025 to Q2 2025 with Q1 2026 to Q2 2026",
                [(date(2025, 1, 1), date(2025, 6, 30)), (date(2026, 1, 1), date(2026, 6, 30))],
            ),
            (
                "What was the difference between July 2024 to June 2025 and July 2025 to June 2026?",
                [(date(2024, 7, 1), date(2025, 6, 30)), (date(2025, 7, 1), date(2026, 6, 30))],
            ),
        ],
    )
    def test_comparing_two_ranges_preserves_both_continuous_ranges(
        self, question: str, expected: list[tuple[date, date]]
    ) -> None:
        periods = router.extract_periods(question)
        assert [(p.start, p.end) for p in periods] == expected

    @pytest.mark.parametrize(
        ("question", "expected"),
        [
            (
                "Compare July 2024 to June 2026 net sales",
                [(date(2024, 7, 1), date(2024, 7, 31)), (date(2026, 6, 1), date(2026, 6, 30))],
            ),
            (
                "What was the growth from Q1 2025 to Q1 2026?",
                [(date(2025, 1, 1), date(2025, 3, 31)), (date(2026, 1, 1), date(2026, 3, 31))],
            ),
            (
                "What was the difference between July 2024 and June 2026?",
                [(date(2024, 7, 1), date(2024, 7, 31)), (date(2026, 6, 1), date(2026, 6, 30))],
            ),
        ],
    )
    def test_comparing_two_endpoints_keeps_endpoint_periods(
        self, question: str, expected: list[tuple[date, date]]
    ) -> None:
        periods = router.extract_periods(question)
        assert [(p.start, p.end) for p in periods] == expected


class TestRelativePeriodsAndFallbackPrevention:
    @pytest.mark.parametrize(
        ("question", "start", "end"),
        [
            (
                "What were fulfilled net sales for Acme Holdings last quarter?",
                date(2026, 4, 1),
                date(2026, 6, 30),
            ),
            (
                "What were fulfilled net sales for Acme Holdings quarter before last?",
                date(2026, 1, 1),
                date(2026, 3, 31),
            ),
            (
                "What were fulfilled net sales for Acme Holdings last month?",
                date(2026, 6, 1),
                date(2026, 6, 30),
            ),
            (
                "What were fulfilled net sales for Acme Holdings in the last 3 months?",
                date(2026, 4, 1),
                date(2026, 6, 30),
            ),
            (
                "What were fulfilled net sales for Acme Holdings in the past 6 months?",
                date(2026, 1, 1),
                date(2026, 6, 30),
            ),
            (
                "What were fulfilled net sales for Acme Holdings in the last 2 quarters?",
                date(2026, 1, 1),
                date(2026, 6, 30),
            ),
            (
                "What were fulfilled net sales for Acme Holdings YTD 2026?",
                date(2026, 1, 1),
                date(2026, 6, 30),
            ),
            (
                "What were fulfilled net sales for Acme Holdings last year?",
                date(2025, 1, 1),
                date(2025, 12, 31),
            ),
            (
                "What were fulfilled net sales for Acme Holdings in Q1 last year?",
                date(2025, 1, 1),
                date(2025, 3, 31),
            ),
            (
                "What were fulfilled net sales for Acme Holdings in the first half of last year?",
                date(2025, 1, 1),
                date(2025, 6, 30),
            ),
        ],
    )
    def test_rule_plan_resolves_relative_periods_instead_of_falling_back_to_annual_ytd(
        self, question: str, start: date, end: date
    ) -> None:
        needs = req.read_needs(question, VOCAB)
        raw = req.rule_plan(question, needs, REF, None)
        plan = an.read_plan(raw, question, VOCAB)
        assert len(plan.periods) == 1
        assert (plan.periods[0].start, plan.periods[0].end) == (start, end)
        assert dict(plan.filters) == {"customer": ("Acme Holdings (AC-042)",)}

    @pytest.mark.parametrize(
        "question",
        [
            "What were fulfilled net sales for Acme Holdings from 3 Feb to 17 Mar?",
            "What were fulfilled net sales for Acme Holdings in the last 2 weeks?",
            "What were fulfilled net sales for Acme Holdings yesterday?",
            "What were fulfilled net sales for Acme Holdings in the past 10 days?",
        ],
    )
    def test_undated_or_unsupported_relative_period_never_falls_back_to_ytd(
        self, question: str
    ) -> None:
        needs = req.read_needs(question, VOCAB)
        raw = req.rule_plan(question, needs, REF, None)
        assert json.loads(raw)["periods"] == {}
        with pytest.raises(an.PlanRejected):
            an.read_plan(raw, question, VOCAB)

        wf = ReportWorkflow(
            WorkflowDeps(
                app_engine=MagicMock(),
                settings=MagicMock(report_planner=True),
                model=MagicMock(),
                executor=MagicMock(),
            )
        )
        state: Any = {
            "question": question,
            "profile": PROFILE,
            "dataset": {"first_date": FIRST, "reference_date": REF},
        }
        result = wf.route(cast(Any, state))
        assert "terminal" in result
        assert result["terminal"]["code"] == AbstentionCode.CLARIFICATION_NEEDED


class TestArabicDateInterpretation:
    @pytest.mark.parametrize(
        ("question", "start", "end"),
        [
            (
                "ما هو صافي المبيعات من يوليو 2024 إلى يونيو 2026؟",
                date(2024, 7, 1),
                date(2026, 6, 30),
            ),
            ("ما هو صافي المبيعات من يناير إلى يونيو 2026؟", date(2026, 1, 1), date(2026, 6, 30)),
            (
                "ما هو صافي المبيعات من الربع الأول 2025 إلى الربع الثاني 2026؟",
                date(2025, 1, 1),
                date(2026, 6, 30),
            ),
            ("ما هو صافي المبيعات في النصف الأول من 2026؟", date(2026, 1, 1), date(2026, 6, 30)),
            (
                "ما هو صافي المبيعات من ١ يوليو ٢٠٢٥ حتى ٣٠ يونيو ٢٠٢٦؟",  # noqa: RUF001
                date(2025, 7, 1),
                date(2026, 6, 30),
            ),
        ],
    )
    def test_arabic_date_ranges_extract_directly(
        self, question: str, start: date, end: date
    ) -> None:
        periods = router.extract_periods(question)
        assert len(periods) == 1
        assert (periods[0].start, periods[0].end) == (start, end)

    @pytest.mark.parametrize(
        ("question", "start", "end"),
        [
            ("صافي المبيعات في الربع الماضي", date(2026, 4, 1), date(2026, 6, 30)),
            ("صافي المبيعات في الشهر الماضي", date(2026, 6, 1), date(2026, 6, 30)),
            ("صافي المبيعات في العام الماضي", date(2025, 1, 1), date(2025, 12, 31)),
            ("صافي المبيعات منذ بداية العام", date(2026, 1, 1), date(2026, 6, 30)),
            ("صافي المبيعات في آخر 3 أشهر", date(2026, 4, 1), date(2026, 6, 30)),
        ],
    )
    def test_arabic_relative_periods_resolve_against_reference(
        self, question: str, start: date, end: date
    ) -> None:
        period = router.natural_relative_period(question, REF)
        assert period is not None
        assert (period.start, period.end) == (start, end)

    @pytest.mark.parametrize(
        ("arabic", "english", "expected_error"),
        [
            (
                "ما هو صافي المبيعات من يوليو 2024 إلى يونيو 2026؟",
                "What were net sales from 2024-07-01 to 2026-06-30?",
                None,
            ),
            (
                "ما هو صافي المبيعات من 1 يناير 2025 إلى 31 مارس 2025؟",
                "What were net sales from 2025-01-01 to 2025-03-31?",
                None,
            ),
            (
                "ما هو صافي المبيعات في النصف الأول من 2026؟",
                "What were net sales in H1 2026?",
                None,
            ),
            (
                "ما هو صافي المبيعات من الربع الأول 2025 إلى الربع الثالث 2025؟",
                "What were net sales from Q1 2025 to Q3 2025?",
                None,
            ),
            (
                "ما هو صافي المبيعات في الربع الأول 2026؟",
                "What were net sales in Q2 2026?",
                "period_changed",
            ),
        ],
    )
    def test_arabic_translation_period_verification(
        self, arabic: str, english: str, expected_error: str | None
    ) -> None:
        assert tr.check_translation(arabic, english) == expected_error


class TestFilterPreservationAndFiscalSafeguards:
    def test_department_filter_is_never_silently_dropped(self) -> None:
        for q in (
            "What were fulfilled net sales for the Finance department in Q1 2026?",
            "What were fulfilled net sales by department from January to June 2026?",
        ):
            assert router.route(q, PROFILE, REF).kind == "unsupported"
            assert req.outside_the_data(q) is True
            needs = req.read_needs(q, VOCAB)
            assert needs.department_filter is True
            assert needs.beyond_totals is True
            company_plan = an.read_plan(
                json.dumps(
                    {
                        "measures": ["net_sales"],
                        "group_by": [],
                        "periods": {"one": "Q1 2026"},
                        "filters": {},
                        "sort": None,
                        "top": None,
                        "chart": "table",
                    }
                ),
                q,
                VOCAB,
            )
            assert any("department" in m for m in req.unmet(company_plan, needs))

    def test_explicit_covered_fiscal_year_preserves_customer_and_product_filters(self) -> None:
        q = "What were fulfilled net sales for Acme Holdings in FY 2026 (July 2025 to June 2026)?"
        fy = snapshot.fiscal_span(q, FIRST, REF)
        assert fy is not None
        assert (fy.start, fy.end) == (date(2025, 7, 1), date(2026, 6, 30))

        needs = req.read_needs(q, VOCAB)
        plan = an.read_plan(req.rule_plan(q, needs, REF, None), q, VOCAB)
        assert (plan.periods[0].start, plan.periods[0].end) == (date(2025, 7, 1), date(2026, 6, 30))
        assert dict(plan.filters) == {"customer": ("Acme Holdings (AC-042)",)}

    def test_unbounded_or_uncovered_fiscal_year_is_still_refused(self) -> None:
        assert snapshot.fiscal_span("What were fulfilled net sales in FY 2026?", FIRST, REF) is None
        assert (
            snapshot.fiscal_span(
                "What were fulfilled net sales in FY 2027 (July 2026 to June 2027)?", FIRST, REF
            )
            is None
        )
        assert (
            snapshot.fiscal_span(
                "What were fulfilled net sales in FY 2026 (July 2025 to May 2026)?", FIRST, REF
            )
            is None
        )


class TestInclusiveSqlBoundsAndCoverage:
    def test_sql_date_bounds_are_strictly_inclusive_at_both_ends(self) -> None:
        period = Period(
            kind="range",
            start=date(2025, 7, 1),
            end=date(2026, 6, 30),
            label="July 2025 to June 2026",
        )
        plan = an.Plan(
            measures=("net_sales", "orders"),
            dims=(),
            periods=(period,),
            filters=(("customer", ("Acme Holdings (AC-042)",)),),
            statuses=("FULFILLED",),
            source="orders",
            top=None,
            order=None,
            chart="table",
        )
        sql, _total = an.compile_sql(plan)
        validate_sql(sql)
        assert "DATE '2025-07-01'" in sql and "DATE '2026-06-30'" in sql

        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(
                """
                ATTACH ':memory:' AS reporting;
                CREATE TABLE reporting.sales_customers(id, name, country, region, tier);
                CREATE TABLE reporting.sales_orders(id, customer_id, order_date, status, subtotal, tax, total);
                INSERT INTO reporting.sales_customers VALUES (1, 'Acme Holdings (AC-042)', 'EG', 'NORTH_AFRICA', 'ENTERPRISE');
                INSERT INTO reporting.sales_orders VALUES
                    (1, 1, '2025-06-30', 'FULFILLED', 100.00, 14.00, 114.00),
                    (2, 1, '2025-07-01', 'FULFILLED', 200.00, 28.00, 228.00),
                    (3, 1, '2026-06-30', 'FULFILLED', 300.00, 42.00, 342.00),
                    (4, 1, '2026-07-01', 'FULFILLED', 400.00, 56.00, 456.00);
                """
            )
            net_sales, orders = db.execute(sql.replace("DATE '", "'")).fetchone()
            assert Decimal(str(net_sales)) == Decimal("500")
            assert orders == 2

    def test_coverage_safeguards_distinguish_uncovered_and_partial_ranges(self) -> None:
        future = router.extract_periods("Sales from July 2026 to December 2026")[0]
        assert cov.cover(future, FIRST, REF).covered is None
        partial = router.extract_periods("Sales from January 2026 to September 2026")[0]
        res = cov.cover(partial, FIRST, REF)
        assert res.partial is True
        assert res.covered is not None
        assert (res.covered.start, res.covered.end) == (date(2026, 1, 1), date(2026, 6, 30))
