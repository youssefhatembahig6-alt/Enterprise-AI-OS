"""Synthetic regression tests for Part 5: Arabic document ranking and retrieval quality.

All fixtures are synthetic and verify bilingual edition tie-breaking, incidental Arabic
rejection, exact identifier preservation, bilingual deduplication, determinism, source
restrictions, and authorization enforcement.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.chat import arabic as ar_out
from app.chat.translation import needs_translation
from app.documents import access, ranking, store
from app.documents.answers import significant_terms, unsupported_number
from app.documents.qdrant import Hit


class TestBilingualArabicTieBreaker:
    def test_pure_arabic_edition_wins_tie_after_english_translation(self) -> None:
        en = ranking.Candidate(
            "doc-en",
            "[CORPUS/policy-leave/en] Annual Leave Policy",
            "Employees receive 21 days of annual leave per calendar year.",
            False,
            0.80,
        )
        ar = ranking.Candidate(
            "doc-ar",
            "[CORPUS/policy-leave/ar] سياسة الإجازة السنوية",
            "يحصل الموظفون على 21 يوماً من الإجازة السنوية في كل عام ميلادي.",
            False,
            0.80,
        )
        order_ar = ranking.rank(
            "What is the annual leave policy?", [en, ar], significant_terms, prefer_arabic=True
        )
        order_en = ranking.rank(
            "What is the annual leave policy?", [en, ar], significant_terms, prefer_arabic=False
        )
        assert order_ar[0] == 1
        assert order_en[0] == 0

    def test_materially_stronger_english_evidence_still_wins(self) -> None:
        en = ranking.Candidate(
            "doc-en",
            "[CORPUS/policy-leave/en] Annual Leave Policy",
            "Employees receive 21 days of annual leave per calendar year.",
            False,
            0.88,
        )
        ar = ranking.Candidate(
            "doc-ar",
            "[CORPUS/policy-leave/ar] سياسة الإجازة السنوية",
            "يحصل الموظفون على 21 يوماً من الإجازة السنوية في كل عام ميلادي.",
            False,
            0.76,
        )
        order = ranking.rank(
            "What is the annual leave policy?", [en, ar], significant_terms, prefer_arabic=True
        )
        assert order[0] == 0

    def test_wrong_reporting_period_arabic_edition_never_beats_matching_english_period(
        self,
    ) -> None:
        en_q1 = ranking.Candidate(
            "doc-en",
            "[CORPUS/sales/en] Revenue Q1 2026",
            "Revenue in Q1 2026 was USD 10M.",
            False,
            0.80,
        )
        ar_q2 = ranking.Candidate(
            "doc-ar",
            "[CORPUS/sales/ar] Q2 2025",
            "إيرادات الربع الثاني 2025 كانت 8 مليون.",
            False,
            0.80,
        )
        order = ranking.rank(
            "What was revenue in Q1 2026?", [en_q1, ar_q2], significant_terms, prefer_arabic=True
        )
        assert order[0] == 0

        # Even an undated Arabic title must not inherit English's Q1 2026 period bonus.
        ar_undated = ranking.Candidate(
            "doc-ar-u",
            "[CORPUS/sales/ar] تقرير المبيعات",
            "إيرادات المبيعات كانت 10 مليون.",
            False,
            0.80,
        )
        order_undated = ranking.rank(
            "What was revenue in Q1 2026?",
            [en_q1, ar_undated],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_undated[0] == 0

    def test_unrelated_arabic_chunk_in_same_document_never_inherits_english_lexical_relevance(
        self,
    ) -> None:
        # Case A: shared numeric anchor ("21") identifies the matching Arabic leave chunk.
        en_leave = ranking.Candidate(
            "doc-en",
            "[CORPUS/handbook/en] Employee Handbook",
            "Annual leave: employees receive 21 days of annual leave per year.",
            False,
            0.80,
        )
        ar_wfh = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "العمل من المنزل: يمكن للموظفين العمل عن بعد يومين أسبوعياً.",
            False,
            0.81,
        )
        ar_leave = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "الإجازة السنوية: يحصل الموظفون على 21 يوماً من الإجازة السنوية سنوياً.",
            False,
            0.80,
        )
        order_anchored = ranking.rank(
            "What is the annual leave policy?",
            [en_leave, ar_wfh, ar_leave],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_anchored[0] == 2  # ar_leave wins, never ar_wfh

        # Case B: without ordinals or shared anchors, be conservative so unrelated ar_wfh never wins.
        en_plain = ranking.Candidate(
            "doc-en",
            "[CORPUS/handbook/en] Employee Handbook",
            "Annual leave requests require line manager approval.",
            False,
            0.80,
        )
        ar_wfh_plain = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "العمل من المنزل يتطلب موافقة المدير المباشر.",
            False,
            0.81,
        )
        ar_leave_plain = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "طلبات الإجازة السنوية تتطلب موافقة المدير المباشر.",
            False,
            0.80,
        )
        order_conservative = ranking.rank(
            "What is the annual leave policy?",
            [en_plain, ar_wfh_plain, ar_leave_plain],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_conservative[0] == 0  # en_plain wins; unrelated ar_wfh_plain does not

        # Case C: chunk ordinals establish exact passage-level correspondence.
        en_ord = ranking.Candidate(
            "doc-en",
            "[CORPUS/handbook/en] Employee Handbook",
            "Annual leave requests require line manager approval.",
            False,
            0.80,
            ordinal=2,
        )
        ar_wfh_ord = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "العمل من المنزل يتطلب موافقة المدير المباشر.",
            False,
            0.81,
            ordinal=5,
        )
        ar_leave_ord = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "طلبات الإجازة السنوية تتطلب موافقة المدير المباشر.",
            False,
            0.80,
            ordinal=2,
        )
        order_ordinal = ranking.rank(
            "What is the annual leave policy?",
            [en_ord, ar_wfh_ord, ar_leave_ord],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_ordinal[0] == 2  # ar_leave_ord (ordinal 2) wins; ar_wfh_ord (ordinal 5) loses

    def test_mismatched_chunk_boundaries_and_conflicting_anchors(self) -> None:
        # Equal ordinals with conflicting numeric anchors must be rejected, while
        # an adjacent Arabic chunk with a distinctive shared anchor ("21") matches.
        en_ord2 = ranking.Candidate(
            "doc-en",
            "[CORPUS/handbook/en] Employee Handbook",
            "Annual leave policy provides 21 days.",
            False,
            0.80,
            ordinal=2,
        )
        ar_wfh_ord2 = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "يسمح بالعمل من المنزل 3 أيام.",
            False,
            0.81,
            ordinal=2,
        )
        ar_leave_ord3 = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "الإجازة السنوية 21 يوماً",
            False,
            0.80,
            ordinal=3,
        )
        order = ranking.rank(
            "What is the annual leave policy?",
            [en_ord2, ar_wfh_ord2, ar_leave_ord3],
            significant_terms,
            prefer_arabic=True,
        )
        assert order[0] == 2  # ar_leave_ord3 wins; ar_wfh_ord2 does not

        # With only conflicting equal-ordinal chunks, conservative English wins.
        order_conflict = ranking.rank(
            "What is the annual leave policy?",
            [en_ord2, ar_wfh_ord2],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_conflict[0] == 0

        # A non-distinctive number ("2026") shared by multiple Arabic chunks does not
        # prove passage equivalence across shifted ordinals: conservative English wins.
        en_year = ranking.Candidate(
            "doc-en",
            "[CORPUS/handbook/en] Employee Handbook",
            "Annual leave policy updated for 2026.",
            False,
            0.80,
            ordinal=2,
        )
        ar_wfh_year = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "سياسة العمل من المنزل لعام 2026.",
            False,
            0.81,
            ordinal=3,
        )
        ar_leave_year = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "سياسة الإجازة السنوية لعام 2026.",
            False,
            0.80,
            ordinal=4,
        )
        order_shared_year = ranking.rank(
            "What is the annual leave policy?",
            [en_year, ar_wfh_year, ar_leave_year],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_shared_year[0] == 0

    def test_shared_year_never_masks_conflicting_quantities_percentages_or_amounts(self) -> None:
        # Shared year 2026 must not mask 3 vs 21 at equal ordinal 2.
        en_qty = ranking.Candidate(
            "doc-en",
            "[CORPUS/handbook/en] Employee Handbook",
            "2026 Annual leave policy provides 21 days.",
            False,
            0.80,
            ordinal=2,
        )
        ar_wfh_qty = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "2026 يسمح بالعمل من المنزل 3 أيام.",
            False,
            0.81,
            ordinal=2,
        )
        ar_leave_qty = ranking.Candidate(
            "doc-ar",
            "[CORPUS/handbook/ar] دليل الموظف",
            "2026 الإجازة السنوية 21 يوماً",
            False,
            0.80,
            ordinal=3,
        )
        order_qty = ranking.rank(
            "What is the annual leave policy?",
            [en_qty, ar_wfh_qty, ar_leave_qty],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_qty[0] == 2

        # Shared year 2026 must not mask conflicting percentages (15% vs 30%).
        en_pct = ranking.Candidate(
            "doc-en",
            "[CORPUS/discount/en] Discount Policy",
            "In 2026, regional managers approve discounts up to 15%.",
            False,
            0.80,
            ordinal=1,
        )
        ar_wrong_pct = ranking.Candidate(
            "doc-ar",
            "[CORPUS/discount/ar] سياسة الخصومات",
            "في 2026 يوافق نائب الرئيس على خصم 30%.",
            False,
            0.81,
            ordinal=1,
        )
        ar_right_pct = ranking.Candidate(
            "doc-ar",
            "[CORPUS/discount/ar] سياسة الخصومات",
            "في 2026 يوافق المدير الإقليمي على خصم 15%.",
            False,
            0.80,
            ordinal=2,
        )
        order_pct = ranking.rank(
            "What discount percentage can a regional manager approve?",
            [en_pct, ar_wrong_pct, ar_right_pct],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_pct[0] == 2

        # Financial amounts (1,500.00 == 1500) match while conflicting amounts (250) reject.
        en_amt = ranking.Candidate(
            "doc-en",
            "[CORPUS/expense/en] Expense Policy",
            "In 2026, travel expenses above USD 1,500.00 require CFO sign-off.",
            False,
            0.80,
            ordinal=1,
        )
        ar_wrong_amt = ranking.Candidate(
            "doc-ar",
            "[CORPUS/expense/ar] سياسة المصروفات",
            "في 2026 تتطلب الوجبات فوق 250 دولار إيصالاً.",
            False,
            0.81,
            ordinal=1,
        )
        ar_right_amt = ranking.Candidate(
            "doc-ar",
            "[CORPUS/expense/ar] سياسة المصروفات",
            "في 2026 تتطلب مصروفات السفر فوق 1500 دولار موافقة المدير المالي.",
            False,
            0.80,
            ordinal=2,
        )
        order_amt = ranking.rank(
            "What travel expense amount requires CFO sign-off?",
            [en_amt, ar_wrong_amt, ar_right_amt],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_amt[0] == 2

        # Full ISO dates and exact identifiers remain substantive evidence across shifted ordinals.
        en_date_id = ranking.Candidate(
            "doc-en",
            "[CORPUS/close/en] Close Schedule",
            "In 2026, invoice INV-004210 closes on 2026-06-30.",
            False,
            0.80,
            ordinal=1,
        )
        ar_other_date = ranking.Candidate(
            "doc-ar",
            "[CORPUS/close/ar] جدول الإغلاق",
            "في 2026 تغلق الفاتورة INV-009999 في 2026-03-31.",
            False,
            0.81,
            ordinal=1,
        )
        ar_match_date = ranking.Candidate(
            "doc-ar",
            "[CORPUS/close/ar] جدول الإغلاق",
            "في 2026 تغلق الفاتورة INV-004210 في 2026-06-30.",
            False,
            0.80,
            ordinal=2,
        )
        order_date = ranking.rank(
            "When does invoice INV-004210 close?",
            [en_date_id, ar_other_date, ar_match_date],
            significant_terms,
            prefer_arabic=True,
        )
        assert order_date[0] == 2


class TestTypedFinancialEvidenceAndArabicNumerals:
    @pytest.mark.parametrize(
        ("text", "expected_anchors"),
        [
            ("15%", {"15%"}),
            ("15", {"15"}),
            ("١٥٪", {"15%"}),  # noqa: RUF001
            ("١٬٥٠٠٫٠٠", {"1500"}),  # noqa: RUF001
            ("USD 1,500.00", {"USD 1500"}),
            ("١٬٥٠٠٫٠٠ دولار", {"USD 1500"}),  # noqa: RUF001
            ("250 يورو", {"EUR 250"}),
            ("15 بالمائة", {"15%"}),
        ],
    )
    def test_numeric_and_percentage_normalization(
        self, text: str, expected_anchors: set[str]
    ) -> None:
        assert ranking._passage_anchors(text) == expected_anchors

    def test_shared_identifier_never_masks_conflicting_financial_amounts(self) -> None:
        en = ranking.Candidate(
            "doc-en",
            "[CORPUS/inv/en] Invoice",
            "Total amount due on invoice INV-004210: USD 1,500.00.",
            False,
            0.80,
            ordinal=2,
        )
        ar_conflict = ranking.Candidate(
            "doc-ar",
            "[CORPUS/inv/ar] فاتورة",
            "المبلغ المستحق للفاتورة INV-004210: 250 دولار.",
            False,
            0.80,
            ordinal=2,
        )
        q = "What is the total amount due on invoice INV-004210?"
        assert ranking.rank(q, [en, ar_conflict], significant_terms, prefer_arabic=False) == [0, 1]
        assert ranking.rank(q, [en, ar_conflict], significant_terms, prefer_arabic=True) == [0, 1]

        # Do not assume English is automatically correct: a materially higher-scoring
        # Arabic candidate still wins on its own dense score without artificial penalty.
        ar_strong = ranking.Candidate(
            "doc-ar",
            "[CORPUS/inv/ar] فاتورة",
            "المبلغ المستحق للفاتورة INV-004210: 250 دولار.",
            False,
            0.98,
            ordinal=2,
        )
        en_weak = ranking.Candidate(
            "doc-en",
            "[CORPUS/inv/en] Invoice",
            "Total amount due on invoice INV-004210: USD 1,500.00.",
            False,
            0.60,
            ordinal=2,
        )
        assert ranking.rank(q, [en_weak, ar_strong], significant_terms, prefer_arabic=True)[0] == 1

    @pytest.mark.parametrize(
        ("en_text", "ar_text", "en_ord", "ar_ord", "expect_ar_wins"),
        [
            # Legitimate bilingual match with Arabic numerals, thousands & decimal separators.
            (
                "Total amount due on invoice INV-004210: USD 1,500.00.",
                "المبلغ المستحق للفاتورة INV-004210: ١٬٥٠٠٫٠٠ دولار.",  # noqa: RUF001
                2,
                2,
                True,
            ),
            # Shifted ordinal with matching ID + matching amount + matching ISO date.
            (
                "Invoice INV-004210 due 2026-06-30 for USD 1,500.00.",
                "الفاتورة INV-004210 تستحق في 2026-06-30 بمبلغ ١٬٥٠٠ دولار.",  # noqa: RUF001
                2,
                3,
                True,
            ),
            # Currency conflict (USD vs EUR) on same ID and value.
            (
                "Total amount due on invoice INV-004210: USD 1,500.00.",
                "المبلغ المستحق للفاتورة INV-004210: 1500 يورو.",
                2,
                2,
                False,
            ),
            # Shared ID with conflicting ISO dates.
            (
                "Invoice INV-004210 closes on 2026-06-30.",
                "الفاتورة INV-004210 تغلق في 2026-03-31.",
                2,
                2,
                False,
            ),
            # Matching Arabic percent sign across shifted ordinals.
            (
                "Regional discount limit is 15%.",
                "حد الخصم الإقليمي هو ١٥٪.",  # noqa: RUF001
                1,
                2,
                True,
            ),
            # Conflicting percentages at equal ordinal.
            (
                "Regional discount limit is 15%.",
                "حد الخصم الإقليمي هو ٣٠٪.",
                1,
                1,
                False,
            ),
        ],
    )
    def test_parameterized_typed_evidence_correspondence(
        self,
        en_text: str,
        ar_text: str,
        en_ord: int,
        ar_ord: int,
        expect_ar_wins: bool,
    ) -> None:
        en = ranking.Candidate(
            "doc-en", "[CORPUS/fin/en] Financial Record", en_text, False, 0.80, ordinal=en_ord
        )
        ar = ranking.Candidate(
            "doc-ar", "[CORPUS/fin/ar] سجل مالي", ar_text, False, 0.80, ordinal=ar_ord
        )
        order = ranking.rank(
            "What is the total amount due on invoice INV-004210 or discount limit?",
            [en, ar],
            significant_terms,
            prefer_arabic=True,
        )
        assert (order[0] == 1) is expect_ar_wins

    def test_percentage_semantics_distinct_from_bare_quantity_in_multi_chunk_doc(self) -> None:
        en_pct = ranking.Candidate(
            "doc-en",
            "[CORPUS/policy/en] Policy",
            "Regional discount limit is 15%.",
            False,
            0.80,
            ordinal=1,
        )
        ar_bare_qty = ranking.Candidate(
            "doc-ar",
            "[CORPUS/policy/ar] سياسة",
            "مدة الإشعار هي 15 يوماً.",
            False,
            0.81,
            ordinal=1,
        )
        ar_pct = ranking.Candidate(
            "doc-ar",
            "[CORPUS/policy/ar] سياسة",
            "حد الخصم الإقليمي هو ١٥٪.",  # noqa: RUF001
            False,
            0.80,
            ordinal=2,
        )
        order = ranking.rank(
            "What is the regional discount limit?",
            [en_pct, ar_bare_qty, ar_pct],
            significant_terms,
            prefer_arabic=True,
        )
        assert order[0] == 2  # 15% matches Arabic percent, not bare quantity 15 days

    def test_downstream_number_and_arabic_translation_safeguards_remain_intact(self) -> None:
        # Downstream Arabic number extraction handles Arabic thousands/decimal separators.
        assert ar_out._numbers("المبلغ ١٬٥٠٠٫٠٠ دولار") == {"1500.00"}  # noqa: RUF001
        # Downstream citation number check rejects a conflicting amount not in the cited quote.
        quote = "Total amount due on invoice INV-004210: USD 1,500.00."
        passage = {
            "title": "Invoice INV-004210",
            "prefix": "",
            "heading_path": [],
            "span_text": quote,
        }
        assert (
            unsupported_number(
                "Invoice INV-004210 due amount is USD 250.",
                passage,
                quote,
                "What is the total amount due on invoice INV-004210?",
            )
            == "250"
        )


class TestMultiValueConflictsAndSignedEvidence:
    @pytest.mark.parametrize(
        ("text", "expected_anchors"),
        [
            ("-250 دولار", {"USD -250"}),
            ("250 دولار", {"USD 250"}),
            ("USD -250", {"USD -250"}),
            ("-$250.00", {"USD -250"}),
            ("(USD 250.00)", {"USD -250"}),
            ("USD (250.00)", {"USD -250"}),
            ("(250 دولار)", {"USD -250"}),
            ("250- دولار", {"USD -250"}),
            ("سالب 250 دولار", {"USD -250"}),
            ("-15%", {"-15%"}),
            ("−١٥٪", {"-15%"}),  # noqa: RUF001
            ("(15%)", {"-15%"}),
            ("(1,500.00)", {"-1500"}),
            ("3-5 days", {"3", "5"}),
        ],
    )
    def test_signed_and_accounting_numeric_normalization(
        self, text: str, expected_anchors: set[str]
    ) -> None:
        assert ranking._passage_anchors(text) == expected_anchors

    def test_partial_overlap_shared_fee_never_masks_conflicting_total(self) -> None:
        en = ranking.Candidate(
            "doc-en",
            "[CORPUS/inv/en] Invoice",
            "Total amount due on invoice INV-004210: USD 1,500.00. Fee: USD 25.",
            False,
            0.80,
            ordinal=2,
        )
        ar = ranking.Candidate(
            "doc-ar",
            "[CORPUS/inv/ar] فاتورة",
            "المبلغ المستحق للفاتورة INV-004210: 250 دولار. الرسوم: 25 دولار.",
            False,
            0.80,
            ordinal=2,
        )
        q = "What is the total amount due on invoice INV-004210?"
        assert ranking.rank(q, [en, ar], significant_terms, prefer_arabic=False) == [0, 1]
        assert ranking.rank(q, [en, ar], significant_terms, prefer_arabic=True) == [0, 1]

    @pytest.mark.parametrize(
        ("en_text", "ar_text", "expect_ar_wins"),
        [
            # Incomplete subset (Arabic summary omits fee) is not a contradiction.
            (
                "Total amount due on invoice INV-004210: USD 1,500.00. Fee: USD 25.",
                "المبلغ المستحق للفاتورة INV-004210: 1500 دولار.",
                True,
            ),
            # Multiple matching amounts including Arabic numerals.
            (
                "Total amount due on invoice INV-004210: USD 1,500.00. Fee: USD 25.",
                "المبلغ المستحق للفاتورة INV-004210: ١٬٥٠٠٫٠٠ دولار. الرسوم: ٢٥ دولار.",  # noqa: RUF001
                True,
            ),
            # Matching refund / credit memo with negative sign.
            (
                "Credit memo INV-004210 adjustment: USD -250.00.",
                "تسوية إشعار دائن INV-004210: -250 دولار.",
                True,
            ),
            # Matching accounting parentheses vs RTL trailing minus.
            (
                "Refund on INV-004210: (USD 250.00).",
                "استرداد الفاتورة INV-004210: 250- دولار.",
                True,
            ),
            # Sign conflict: credit/refund (-250) vs positive charge (+250).
            (
                "Credit memo INV-004210 adjustment: USD -250.00.",
                "تسوية إشعار دائن INV-004210: 250 دولار.",
                False,
            ),
            # Shared percentage tier (10%) must not mask conflicting tier (15% vs 30%).
            (
                "Discount tiers for INV-004210: 10% standard and 15% maximum.",
                "شرائح الخصم للفاتورة INV-004210: 10% قياسي و30% حد أقصى.",
                False,
            ),
            # Shared start date must not mask conflicting end date.
            (
                "Coverage for INV-004210: 2026-01-01 to 2026-06-30.",
                "تغطية الفاتورة INV-004210: من 2026-01-01 إلى 2026-03-31.",
                False,
            ),
        ],
    )
    def test_parameterized_multi_value_and_signed_correspondence(
        self, en_text: str, ar_text: str, expect_ar_wins: bool
    ) -> None:
        en = ranking.Candidate("doc-en", "[CORPUS/inv/en] Invoice", en_text, False, 0.80, ordinal=2)
        ar = ranking.Candidate("doc-ar", "[CORPUS/inv/ar] فاتورة", ar_text, False, 0.80, ordinal=2)
        order = ranking.rank(
            "What is the total amount due or adjustment on invoice INV-004210?",
            [en, ar],
            significant_terms,
            prefer_arabic=True,
        )
        assert (order[0] == 1) is expect_ar_wins


class TestIncidentalArabicAndExactIdentifiers:
    def test_incidental_arabic_in_english_doc_never_triggers_boost(self) -> None:
        en_plain = ranking.Candidate(
            "doc-en-1",
            "[CORPUS/office-a/en] Cairo Office Policy",
            "The Cairo office opens at 09:00 for annual leave requests.",
            False,
            0.81,
        )
        en_incidental = ranking.Candidate(
            "doc-en-2",
            "[CORPUS/office-b/en] Cairo Office Policy",
            "The Cairo (القاهرة) office opens at 09:00 for annual leave requests.",
            False,
            0.80,
        )
        untagged_incidental = ranking.Candidate(
            "doc-en-3",
            "Cairo Office Policy",
            "The Cairo (القاهرة) office opens at 09:00 for annual leave requests.",
            False,
            0.80,
        )
        order = ranking.rank(
            "What is the Cairo office annual leave policy?",
            [en_plain, en_incidental, untagged_incidental],
            significant_terms,
            prefer_arabic=True,
        )
        assert order[0] == 0

    def test_multi_segment_exact_identifier_beats_arabic_preference(self) -> None:
        wrong_prj = ranking.Candidate(
            "doc-ar",
            "[CORPUS/prj-99/ar] PRJ-26-99",
            "Project PRJ-26-99 status update for client rollout.",
            False,
            0.80,
        )
        right_prj = ranking.Candidate(
            "doc-en",
            "[CORPUS/prj-17/en] PRJ-26-17",
            "Project PRJ-26-17 status update for client rollout.",
            False,
            0.79,
        )
        order = ranking.rank(
            "What is the status of project PRJ-26-17?",
            [wrong_prj, right_prj],
            significant_terms,
            prefer_arabic=True,
        )
        assert order[0] == 1

    def test_exact_order_id_in_english_beats_arabic_edition_without_id(self) -> None:
        ar_general = ranking.Candidate(
            "doc-ar",
            "[CORPUS/acct/ar] ملخص الحساب",
            "ملخص طلبات العميل خلال العام الماضي.",
            False,
            0.80,
        )
        en_exact = ranking.Candidate(
            "doc-en",
            "[CORPUS/acct/en] Account Summary",
            "Order SO-009876 for Acme Holdings was fulfilled on 2026-03-10.",
            False,
            0.79,
        )
        order = ranking.rank(
            "What is the status of order SO-009876 for Acme Holdings?",
            [ar_general, en_exact],
            significant_terms,
            prefer_arabic=True,
        )
        assert order[0] == 1


class TestDeduplicationDeterminismAndMixedQuestions:
    def test_bilingual_duplicate_edition_does_not_crowd_out_complementary_doc(self) -> None:
        en_leave = ranking.Candidate(
            "doc-1-en",
            "[CORPUS/policy-leave/en] Annual Leave Policy",
            "Employees receive 21 days of annual leave per calendar year.",
            False,
            0.80,
        )
        ar_leave = ranking.Candidate(
            "doc-1-ar",
            "[CORPUS/policy-leave/ar] سياسة الإجازة السنوية",
            "يحصل الموظفون على 21 يوماً من الإجازة السنوية في كل عام ميلادي.",
            False,
            0.80,
        )
        complementary = ranking.Candidate(
            "doc-2-en",
            "[CORPUS/policy-carry/en] Leave Carryover Policy",
            "Unused annual leave up to 5 days may carry over into Q1.",
            False,
            0.78,
        )
        order = ranking.rank(
            "What is the annual leave policy?",
            [en_leave, ar_leave, complementary],
            significant_terms,
            prefer_arabic=True,
        )
        # Primary picks the preferred Arabic edition + complementary doc; duplicate EN moves to secondary.
        assert order[:2] == [1, 2]
        assert order[2] == 0

    def test_equal_score_tie_break_is_deterministic_independent_of_input_order(self) -> None:
        a = ranking.Candidate(
            "doc-a", "[CORPUS/a/en] Policy A", "annual leave policy rules", False, 0.80
        )
        b = ranking.Candidate(
            "doc-b", "[CORPUS/b/en] Policy B", "annual leave policy rules", False, 0.80
        )
        o1 = [
            [a, b][i].document
            for i in ranking.rank("annual leave policy rules", [a, b], significant_terms)
        ]
        o2 = [
            [b, a][i].document
            for i in ranking.rank("annual leave policy rules", [b, a], significant_terms)
        ]
        assert o1 == o2 == ["doc-a", "doc-b"]

    def test_same_document_same_title_same_score_chunks_are_ordered_deterministically(self) -> None:
        c1 = ranking.Candidate(
            "doc-1", "[CORPUS/p/en] Policy", "Section A: annual leave policy rules.", False, 0.80
        )
        c2 = ranking.Candidate(
            "doc-1", "[CORPUS/p/en] Policy", "Section B: annual leave policy rules.", False, 0.80
        )
        f1 = [
            [c1, c2][i].text
            for i in ranking.rank("annual leave policy rules", [c1, c2], significant_terms)
        ]
        f2 = [
            [c2, c1][i].text
            for i in ranking.rank("annual leave policy rules", [c2, c1], significant_terms)
        ]
        assert f1 == f2

        o1 = ranking.Candidate(
            "doc-1",
            "[CORPUS/p/en] Policy",
            "Section B: annual leave policy rules.",
            False,
            0.80,
            ordinal=1,
        )
        o2 = ranking.Candidate(
            "doc-1",
            "[CORPUS/p/en] Policy",
            "Section A: annual leave policy rules.",
            False,
            0.80,
            ordinal=2,
        )
        r1 = [
            [o1, o2][i].ordinal
            for i in ranking.rank("annual leave policy rules", [o1, o2], significant_terms)
        ]
        r2 = [
            [o2, o1][i].ordinal
            for i in ranking.rank("annual leave policy rules", [o2, o1], significant_terms)
        ]
        assert r1 == r2 == [1, 2]

    def test_mixed_arabic_english_language_detection(self) -> None:
        assert needs_translation("ما هي حالة الطلب SO-001815 لعميل Acme؟") is True
        assert needs_translation("What is the status of order SO-001815 in القاهرة?") is False


class TestAuthorizationAndSourceRestrictions:
    def test_arabic_preference_never_overrides_source_restriction(self) -> None:
        wrong_source_ar = ranking.Candidate(
            "doc-ar",
            "[CORPUS/memo/ar] مذكرة المبيعات",
            "revenue in Q3 2026 summary memo",
            False,
            0.82,
        )
        requested_en = ranking.Candidate(
            "doc-en",
            "[CORPUS/qsr/en] Quarterly Sales Report Q3 2026",
            "revenue in Q3 2026 stated in the quarterly sales report",
            False,
            0.78,
        )
        order = ranking.rank(
            "What revenue was stated in the quarterly sales report for Q3 2026?",
            [wrong_source_ar, requested_en],
            significant_terms,
            prefer_arabic=True,
        )
        assert order[0] == 1

    def test_select_enforces_authorization_and_active_generation_for_arabic_docs(self) -> None:
        allowed_doc_id = uuid.uuid4()
        forbidden_doc_id = uuid.uuid4()
        allowed_point = uuid.uuid4()
        forbidden_point = uuid.uuid4()
        stale_point = uuid.uuid4()

        tenant_id = uuid.uuid4()
        now = datetime.now(UTC)
        eligible = access.Eligibility(
            policy_epoch=1,
            document_ids=(allowed_doc_id,),
            point_ids=(allowed_point,),
            candidates={
                allowed_doc_id: store.DocumentRow(
                    id=allowed_doc_id,
                    tenant_id=tenant_id,
                    title="[CORPUS/policy/en] Leave Policy",
                    source="upload",
                    current_version=2,
                    active_generation=2,
                    deleted_at=None,
                    created_by=None,
                    created_at=now,
                    department="hr",
                    classification="INTERNAL",
                    permission_state="ACTIVE",
                    resource_status="ACTIVE",
                    required_dataset_id=None,
                )
            },
            denied={forbidden_doc_id: "no_grant"},
        )
        chunks = {
            allowed_point: store.ChunkRow(
                point_id=allowed_point,
                document_id=allowed_doc_id,
                version=2,
                generation=2,
                ordinal=0,
                element_type="paragraph",
                page=1,
                char_start=0,
                char_end=40,
                heading_path=[],
                prefix="",
                text="Annual leave is 21 days per year.",
            ),
            forbidden_point: store.ChunkRow(
                point_id=forbidden_point,
                document_id=forbidden_doc_id,
                version=1,
                generation=1,
                ordinal=0,
                element_type="paragraph",
                page=1,
                char_start=0,
                char_end=40,
                heading_path=[],
                prefix="",
                text="يحصل الموظفون على 21 يوماً من الإجازة السنوية.",
            ),
            stale_point: store.ChunkRow(
                point_id=stale_point,
                document_id=allowed_doc_id,
                version=1,
                generation=1,
                ordinal=0,
                element_type="paragraph",
                page=1,
                char_start=0,
                char_end=40,
                heading_path=[],
                prefix="",
                text="يحصل الموظفون على 21 يوماً من الإجازة السنوية.",
            ),
        }
        hits = [
            Hit(str(forbidden_point), 0.99, {}),
            Hit(str(stale_point), 0.98, {}),
            Hit(str(allowed_point), 0.75, {}),
        ]
        selected = ranking.select(
            "What is the annual leave policy?",
            hits,
            chunks,
            eligible,
            significant_terms,
            bounds=None,
            limit=5,
            fused=[],
            prefer_arabic=True,
        )
        assert [h.point_id for h in selected] == [str(allowed_point)]
