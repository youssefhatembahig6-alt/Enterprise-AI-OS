"""Synthetic regression tests for Part 5.10: signed financial answer verification,
Arabic translation sign preservation, and publication safeguards.
"""

from __future__ import annotations

import json

import pytest

from app.chat.arabic import check_arabic, to_arabic
from app.documents.answers import unsupported_number
from app.reporting.model_client import FakeModelClient
from tests.unit.test_documents_windows_and_services import passage, run_verify


def _passage(text: str, title: str = "Account Statement") -> dict[str, object]:
    return {
        "title": title,
        "prefix": "",
        "heading_path": [],
        "span_text": text,
    }


class TestSignedAnswerVerification:
    @pytest.mark.parametrize(
        ("source", "answer", "should_accept"),
        [
            # A number elsewhere in the same quote cannot substantiate a different field.
            ("Balance: USD -250. Fee: USD 30.", "The balance is USD 30.", False),
            ("Balance: USD -250. Fee: USD 30.", "The fee is USD 30.", True),
            ("Balance: USD -250. Fee: USD 250.", "Balance: USD +250.", False),
            ("Tax is 15%, discount is 10%.", "The tax is 10%.", False),
            ("Tax is 15%, discount is 10%.", "The discount is 10% and tax is 15%.", True),
            # Direct sign reversals must be rejected.
            ("The balance is USD -250.", "The balance is USD 250.", False),
            ("The balance is USD -250.", "The balance is USD +250.", False),
            ("The balance is USD 250.", "The balance is USD -250.", False),
            ("The balance is USD 250.", "The balance is (USD 250).", False),
            ("The change is -15%.", "The change is +15%.", False),
            ("The change is -15%.", "The change is 15%.", False),
            ("The balance is USD -250.", "الرصيد ٢٥٠ دولار.", False),
            # Matching signed representations must be accepted.
            ("The balance is USD -250.", "The balance is USD -250.", True),
            ("The balance is USD -250.", "The balance is -$250.", True),
            ("The balance is USD -250.", "The balance is USD \u2212250.", True),
            ("The balance is USD -250.", "The balance is (USD 250).", True),
            ("The balance is USD -250.", "الرصيد سالب ٢٥٠ دولار.", True),
            ("The balance is USD -250.", "الرصيد 250- دولار.", True),
            ("The balance is (USD 1,500.00).", "The balance is USD -1,500.00.", True),
            ("The balance is USD -0.00.", "The balance is USD 0.", True),
            # Legitimate contextual restatements of negative values must be accepted.
            ("The balance is USD -250.", "There is a credit of USD 250.", True),
            ("The adjustment is USD -250.", "A refund of USD 250 was recorded.", True),
            ("The variance is -15%.", "Revenue decreased by 15%.", True),
            ("Budget variance is -35.5%.", "Spend was under budget by 35.5%.", True),
            # Explicit '+' is never accepted as a negative restatement even with context words.
            ("The variance is -15%.", "Revenue decreased by +15%.", False),
            # Multiple figures: a matching positive fee must not conceal a reversed negative total.
            (
                "Fee: USD 25. Balance: USD -250.",
                "The fee is USD 25 and the balance is USD 250.",
                False,
            ),
            (
                "Fee: USD 25. Balance: USD -250.",
                "The fee is USD 25 and the balance is USD -250.",
                True,
            ),
            # False-positive guards: dates, IDs, product codes, ranges, lists, references.
            (
                "Invoice INV-004210 closes on 2026-06-30.",
                "Invoice INV-004210 closes on 2026-06-30.",
                True,
            ),
            (
                "Delivery window is 3-5 days for SKU-1001.",
                "Delivery takes 3 to 5 days for SKU-1001.",
                True,
            ),
            (
                "Approvers: Manager and Director. See section (2) of (2026).",
                "1. Manager and 2. Director under section (2) of (2026).",
                True,
            ),
            (
                "Project PRJ-26-17 covers 2025-07-01 to 2026-06-30.",
                "Project PRJ-26-17 spans 2025-07-01 to 2026-06-30.",
                True,
            ),
            # Part 5.11: multiple opposite-sign figures, exact identifiers, and complete dates.
            (
                "The balance is USD -250. The fee is USD 250.",
                "The balance is USD +250.",
                False,
            ),
            (
                "The balance is USD -250. The fee is USD 250.",
                "The balance is USD 250.",
                False,
            ),
            (
                "The balance is USD -250. The fee is USD 250.",
                "The balance is USD 250 and the fee is USD -250.",
                False,
            ),
            (
                "The balance is USD -250. The fee is USD 250.",
                "The fee is USD 250.",
                True,
            ),
            (
                "The balance is USD -250. The fee is USD 250.",
                "The balance is USD -250.",
                True,
            ),
            (
                "The balance is USD -250. The fee is USD 250.",
                "The fee is USD 250 and the balance is USD -250.",
                True,
            ),
            (
                "The balance is USD -250. The fee is USD 250.",
                "The balance has a credit of USD 250 and the fee is USD 250.",
                True,
            ),
            (
                "Travel variance was -15% and Marketing variance was 15%.",
                "Travel variance was +15%.",
                False,
            ),
            (
                "Invoice INV-12345 is due.",
                "Invoice INV-98765 is due.",
                False,
            ),
            (
                "Invoice INV-12345 is due.",
                "Invoice INV-12345 is due.",
                True,
            ),
            (
                "Due on 2026-06-30.",
                "Due on 2027-09-15.",
                False,
            ),
            (
                "Due on 2026-05-06.",
                "Due on 2026-06-05.",
                False,
            ),
            (
                "Due on 2026-06-30.",
                "Due on July 30, 2026.",
                False,
            ),
            (
                "Due on 2026-06-30.",
                "Due on June 30, 2026.",
                True,
            ),
            (
                "Due on June 30, 2026.",
                "Due on 2026-06-30.",
                True,
            ),
        ],
    )
    def test_unsupported_number_signed_cases(
        self, source: str, answer: str, should_accept: bool
    ) -> None:
        result = unsupported_number(answer, _passage(source), source, "What is the figure?")
        assert (result is None) is should_accept, (
            f"source={source!r} answer={answer!r} got={result}"
        )


class TestSignedArabicTranslationVerification:
    @pytest.mark.parametrize(
        ("english", "arabic", "expected"),
        [
            (
                "The balance is USD -250. The fee is USD 30.",
                "الرصيد 30 دولار. الرسوم -250 دولار.",
                "numbers_changed",
            ),
            (
                "The balance is USD -250. The fee is USD 30.",
                "الرسوم 30 دولار والرصيد -250 دولار.",
                None,
            ),
            ("Tax: 15%, discount: 10%.", "الضريبة: 10%، الخصم: 15%.", "numbers_changed"),
            ("Tax: 15%, discount: 10%.", "الخصم: 10%، الضريبة: 15%.", None),
            (
                "The balance is USD 250. The fee is USD 250.",
                "الرصيد 250 دولار.",
                "numbers_changed",
            ),
            # Sign reversals must be rejected.
            ("The balance is -250 dollars.", "الرصيد 250 دولار.", "numbers_changed"),
            ("The balance is USD -250.", "الرصيد ٢٥٠ دولار.", "numbers_changed"),
            ("The balance is 250 dollars.", "الرصيد -250 دولار.", "numbers_changed"),
            ("The balance is 250 dollars.", "الرصيد سالب 250 دولار.", "numbers_changed"),
            ("The change is -15%.", "التغير هو 15%.", "numbers_changed"),
            ("The change is -15%.", "التغير هو +15%.", "numbers_changed"),
            # Matching negative representations in Arabic must be accepted.
            ("The balance is -250 dollars.", "الرصيد -250 دولار.", None),
            ("The balance is -250 dollars.", "الرصيد \u2212250 دولار.", None),
            ("The balance is -250 dollars.", "الرصيد سالب 250 دولار.", None),
            ("The balance is USD -250.", "الرصيد سالب ٢٥٠ دولار.", None),
            ("The balance is -250 dollars.", "الرصيد 250- دولار.", None),
            ("The balance is (USD 250).", "الرصيد (250 دولار).", None),
            ("The balance is USD -1,500.00.", "الرصيد -١٬٥٠٠٫٠٠ دولار.", None),  # noqa: RUF001
            ("The change is -15%.", "التغير هو −١٥٪.", None),  # noqa: RUF001
            # Legitimate Arabic directional restatement of a negative figure.
            ("The change is -15%.", "انخفض التغير بنسبة 15%.", None),
            # Multiple figures: matching fee must not conceal reversed balance.
            (
                "The fee is 25 dollars and the balance is -250 dollars.",
                "الرسوم 25 دولار والرصيد 250 دولار.",
                "numbers_changed",
            ),
            (
                "The fee is 25 dollars and the balance is -250 dollars.",
                "الرسوم 25 دولار والرصيد -250 دولار.",
                None,
            ),
            # Dates, identifiers, and ranges must not trigger false positives.
            (
                "Invoice INV-004210 closes on 2026-06-30.",
                "تغلق الفاتورة INV-004210 في 2026-06-30.",
                None,
            ),
            ("Delivery takes 3-5 days.", "يستغرق التسليم 3-5 أيام.", None),
            # Part 5.11: swapped signs, exact identifiers, and complete dates in Arabic.
            (
                "The balance is USD -250. The fee is USD 250.",
                "الرصيد 250 دولار. الرسوم -250 دولار.",
                "numbers_changed",
            ),
            (
                "The balance is USD -250. The fee is USD 250.",
                "الرصيد سالب ٢٥٠ دولار. الرسوم ٢٥٠ دولار.",
                None,
            ),
            (
                "The balance is USD -250. The fee is USD 250.",
                "الرسوم 250 دولار والرصيد -250 دولار.",
                None,
            ),
            (
                "The balance is USD -250. The fee is USD 250.",
                "الرصيد دائن بمقدار 250 دولار. الرسوم 250 دولار.",
                None,
            ),
            (
                "Alpha is -250 and Beta is 250.",
                "ألفا 250 وبيتا -250.",
                "numbers_changed",
            ),
            (
                "Alpha is -250 and Beta is 250.",
                "ألفا -250 وبيتا 250.",
                None,
            ),
            (
                "The balance is USD -250, refund is USD -250, fee is USD 250.",
                "الرصيد 250 دولار، الاسترداد -250 دولار، الرسوم 250 دولار.",
                "numbers_changed",
            ),
            (
                "Invoice INV-12345 is due.",
                "الفاتورة INV-98765 مستحقة.",
                "numbers_changed",
            ),
            (
                "Invoice INV-12345 is due.",
                "الفاتورة مستحقة.",
                "numbers_changed",
            ),
            (
                "Invoice INV-12345 is due.",
                "الفاتورة INV-١٢٣٤٥ مستحقة.",
                None,
            ),
            (
                "Due on 2026-06-30.",
                "مستحقة في 2027-09-15.",
                "numbers_changed",
            ),
            (
                "Due on 2026-05-06.",
                "مستحقة في 2026-06-05.",
                "numbers_changed",
            ),
            (
                "Due on 2026-06-30.",
                "مستحقة في 30 يونيو 2026.",
                None,
            ),
            (
                "Due on 2026-06-30. Amount is USD 6.",
                "مستحقة في 30 يونيو 2026.",
                "numbers_changed",
            ),
            (
                "Due on 2026-06-30. Amount is USD 6.",
                "مستحقة في 30 يونيو 2026. المبلغ 6 دولار.",
                None,
            ),
        ],
    )
    def test_check_arabic_signed_cases(
        self, english: str, arabic: str, expected: str | None
    ) -> None:
        assert check_arabic(english, arabic) == expected


class TestSignedPublicationSafeguards:
    def test_workflow_verify_blocks_reversed_sign_answer_and_publishes_matching_sign(self) -> None:
        from types import SimpleNamespace
        from typing import Any

        from app.documents.answers import DocumentAnswerWorkflow
        from app.reporting.model_client import CheckResult

        src = passage("The balance is USD -250.", title="Account Statement")
        stub: Any = SimpleNamespace(
            kind="documents",
            max_drafts=3,
            deps=SimpleNamespace(
                model=SimpleNamespace(
                    check=lambda pairs, cancel=None: [CheckResult(0.97, 0, 0)] * len(pairs)
                ),
                settings=SimpleNamespace(checker_entailment_threshold=0.5),
            ),
            _stat=lambda state, key, value: None,
            _stats_for=lambda state: {},
            _status=lambda *a, **k: None,
            _token=lambda state: None,
            _similarity=lambda state: None,
        )
        stub._without_unconfirmed_verdicts = (
            lambda *a: DocumentAnswerWorkflow._without_unconfirmed_verdicts(stub, *a)
        )

        bad_state: dict[str, Any] = {
            "question": "What is the balance?",
            "passages": [src],
            "sentences": [
                {
                    "text": "The balance is USD 250.",
                    "cites": ["s1"],
                    "quote": "The balance is USD -250.",
                }
            ],
            "answer_attempt": 1,
        }
        bad_res = DocumentAnswerWorkflow.verify(stub, bad_state)  # type: ignore[arg-type]
        assert bad_res["answer_feedback"]
        assert any("number 250 is not in the quote" in fb for fb in bad_res["answer_feedback"])
        assert "sentences" not in bad_res

        good_sentences = [
            {
                "text": "The balance is USD -250.",
                "cites": ["s1"],
                "quote": "The balance is USD -250.",
            }
        ]
        good_answer = run_verify("What is the balance?", good_sentences, src)
        assert [a["text"] for a in good_answer] == ["The balance is USD -250."]

    def test_to_arabic_rejects_dropped_minus_sign_and_accepts_signed_arabic(self) -> None:
        rejected_codes: list[str] = []
        model = FakeModelClient(
            {
                "translate": [
                    json.dumps({"arabic": ["الرصيد 250 دولار."]}),
                    json.dumps({"arabic": ["الرصيد سالب ٢٥٠ دولار."]}),
                ]
            }
        )
        translated = to_arabic(
            model, ["The balance is -250 dollars."], rejected=rejected_codes.append
        )
        assert rejected_codes == ["numbers_changed"]
        assert translated == ["الرصيد سالب ٢٥٠ دولار."]
