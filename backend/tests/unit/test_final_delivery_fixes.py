"""Deterministic regression tests for final delivery backend fixes (A-F).

All fixtures are synthetic and test general routing, date-range, ranking,
cross-document arithmetic, and percentage-share rules without referencing
any benchmark dataset or evaluation IDs.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.api.reports import _choose, _Read
from app.documents import ranking, worked
from app.reporting import requirements as req
from app.reporting.router import extract_periods


class TestOrderIdentityRouting:
    """Fix A: Individual order/invoice lookups route to documents even for SQL-granted users."""

    @pytest.mark.parametrize(
        "question",
        [
            "What was Acme Corp's largest fulfilled order, and what was the status of its invoice?",
            "On what date was Northwind Traders' largest fulfilled order placed?",
            "Is the invoice for the largest fulfilled order of Beta LLC (CUST-019) paid?",
            "What is the gross amount of invoice INV-009876 for Gamma Co?",
            "Which order was the largest fulfilled order for Delta Inc?",
            "What is the status of order SO-004321?",
        ],
    )
    def test_order_identity_routes_to_documents_even_when_sales_allowed(
        self, question: str
    ) -> None:
        assert req.is_order_identity_question(question) is True
        route, _asked, _clarify = _choose(
            question,
            _Read(english=question),
            enabled=None,
            planner=True,
            sales_allowed=lambda: True,
        )
        assert route.route == "documents"

    @pytest.mark.parametrize(
        "question",
        [
            "What were Q1 2026 fulfilled net sales?",
            "What was the value of the largest order in Q1 2026?",
            "What share of Q2 2026 sales came from the largest order?",
            "How many orders were fulfilled in 2025?",
            "What were total invoice amounts in Q3 2025?",
        ],
    )
    def test_aggregate_sales_questions_stay_on_report_route(self, question: str) -> None:
        assert req.is_order_identity_question(question) is False
        route, _asked, _clarify = _choose(
            question,
            _Read(english=question),
            enabled=None,
            planner=True,
            sales_allowed=lambda: True,
        )
        assert route.route == "report"

    def test_denied_aggregate_report_still_reaches_report_authorization(self) -> None:
        question = "What were Q1 2026 fulfilled net sales?"
        route, _asked, _clarify = _choose(
            question,
            _Read(english=question),
            enabled=None,
            planner=True,
            sales_allowed=lambda: False,
        )
        assert route.route == "report"


class TestFinancialDateRangeInterpretation:
    """Fix B: Inclusive cross-year/multi-month ranges stay one continuous period unless comparing."""

    def test_inclusive_cross_year_month_range_is_single_period(self) -> None:
        question = (
            "What were the fulfilled net sales of Acme Holdings (AC-042) "
            "from July 2024 to June 2026?"
        )
        periods = extract_periods(question)
        assert len(periods) == 1
        assert periods[0].kind == "range"
        assert periods[0].start == date(2024, 7, 1)
        assert periods[0].end == date(2026, 6, 30)

    def test_same_year_through_range_is_single_period(self) -> None:
        periods = extract_periods("Total net sales from January 2025 through May 2025")
        assert len(periods) == 1
        assert periods[0].start == date(2025, 1, 1)
        assert periods[0].end == date(2025, 5, 31)

    @pytest.mark.parametrize(
        "question",
        [
            "Compare July 2024 to June 2026 net sales",
            "What was the growth from July 2024 to June 2026?",
            "What was the change from January 2025 to December 2025?",
            "July 2024 versus June 2026 sales",
        ],
    )
    def test_explicit_comparison_keeps_two_endpoint_periods(self, question: str) -> None:
        periods = extract_periods(question)
        assert len(periods) == 2
        assert all(p.kind == "month" for p in periods)


class TestArabicRankingTieBreaker:
    """Fix C: Arabic preference is a bounded tie-breaker, never overriding stronger relevance."""

    @staticmethod
    def _terms(text: str) -> set[str]:
        return {w.lower() for w in text.split() if len(w) > 2}

    def test_arabic_breaks_close_tie_when_both_relevant(self) -> None:
        candidates = [
            ranking.Candidate(
                "doc-en", "[CORPUS/policy/en] Leave policy", "annual leave policy", False, 0.80
            ),
            ranking.Candidate(
                "doc-ar", "[CORPUS/policy/ar] سياسة الإجازة", "annual leave policy", False, 0.79
            ),
        ]
        order = ranking.rank("annual leave policy", candidates, self._terms, prefer_arabic=True)
        assert order[0] == 1

    def test_arabic_does_not_override_materially_more_relevant_english_source(self) -> None:
        candidates = [
            ranking.Candidate(
                "doc-en",
                "[CORPUS/dept/en] Engineering staffing",
                "engineering staffing headcount report",
                False,
                0.88,
            ),
            ranking.Candidate(
                "doc-ar",
                "[CORPUS/dept/ar] ملف التوظيف",
                "engineering general overview",
                False,
                0.76,
            ),
        ]
        order = ranking.rank(
            "engineering staffing headcount", candidates, self._terms, prefer_arabic=True
        )
        assert order[0] == 0


class TestCrossDocumentAndPercentageWorkedCalculations:
    """Fixes D & E: Cross-document arithmetic across cited passages and divide percentage shares."""

    def test_cross_document_subtraction_uses_all_cited_passages(self) -> None:
        p1 = "Department Alpha has 28 employees."
        p2 = "Department Beta has 60 employees."
        done, said = worked.check(
            {"op": "subtract", "args": ["60", "28"], "result": "32"},
            "Department Beta has 60 employees versus 28 employees in Alpha, a difference of 32 employees.",
            p1,
            "Which department has more employees, Alpha or Beta, and by how many?",
            cited=(p1, p2),
        )
        assert done.op == "subtract"
        assert str(done.result) == "32"
        assert "32" in said

    def test_divide_percentage_share_accepts_one_or_two_decimal_rounding(self) -> None:
        quote = "Allocated budget USD 603,596.00. Approved expenses USD 375,122.00."
        done, said = worked.check(
            {"op": "divide", "args": ["375122", "603596"], "result": "62.1%"},
            "Approved expenses of USD 375,122.00 represent 62.1% of the USD 603,596.00 budget.",
            quote,
            "What share of the allocated budget was approved as expenses?",
            cited=(quote,),
        )
        assert done.percent is True
        assert "62.1%" in said

    def test_divide_percentage_rejects_wrong_percentage(self) -> None:
        quote = "Allocated budget USD 603,596.00. Approved expenses USD 375,122.00."
        with pytest.raises(worked.NotWorked):
            worked.check(
                {"op": "divide", "args": ["375122", "603596"], "result": "75.0%"},
                "Approved expenses of USD 375,122.00 represent 75.0% of the USD 603,596.00 budget.",
                quote,
                "What share of the allocated budget was approved as expenses?",
                cited=(quote,),
            )
