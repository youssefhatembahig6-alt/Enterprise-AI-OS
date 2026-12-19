"""M8 Arabic chat questions: what is translated, and which translations are refused."""

from __future__ import annotations

import json

import pytest

from app.chat.routing import route_chat
from app.chat.translation import (
    TranslationFailed,
    check_translation,
    named_periods,
    needs_translation,
    sales_words,
    to_english,
)
from app.reporting.model_client import FakeModelClient, GatewayUnavailable

LEAVE_AR = "ما هي سياسة الإجازات السنوية لدينا؟"
LEAVE_EN = "What is our annual leave policy?"


def answering(english: str) -> FakeModelClient:
    return FakeModelClient({"translate": [json.dumps({"english": english})]})


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        (LEAVE_AR, True),
        ("مرحبا", True),
        ("كم إجمالي المبيعات في Q1 2026؟", True),
        (LEAVE_EN, False),
        ("Which customer is located in القاهرة?", False),
        ("Quelle est la politique de congés ?", False),
        ("2026?", False),
    ],
)
def test_only_mostly_arabic_questions_are_translated(question: str, expected: bool) -> None:
    assert needs_translation(question) is expected


def test_an_arabic_policy_question_routes_to_documents() -> None:
    assert route_chat(LEAVE_AR, None).route == "general"  # the gap this closes
    model = answering(LEAVE_EN)
    english = to_english(model, LEAVE_AR)
    assert english == LEAVE_EN
    assert route_chat(english, None).route == "documents"
    [(purpose, messages)] = model.calls
    assert purpose == "translate"
    assert messages[-1] == {"role": "user", "content": LEAVE_AR}


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("المبيعات في الربع الأول من 2026", {("quarter", 1)}),
        ("مبيعات أول ربع في ٢٠٢٦", {("quarter", 1)}),
        ("مبيعات الربع التاني 2026", {("quarter", 2)}),
        ("المبيعات للربع الرابع 2025", {("quarter", 4)}),
        ("كم إجمالي المبيعات في Q3 2026؟", {("quarter", 3)}),
        ("مبيعات مارس ٢٠٢٦", {("month", 3)}),
        ("المبيعات لأبريل 2026", {("month", 4)}),
        ("مبيعات شهر 3 سنة 2026", {("month", 3)}),
        ("مبيعات 12/2025", {("month", 12)}),
        ("مبيعات تشرين الثاني 2025", {("month", 11)}),
        ("قارن بين الربع الأول والربع الثاني 2026", {("quarter", 1), ("quarter", 2)}),
        (LEAVE_AR, set()),
    ],
)
def test_periods_are_read_from_the_arabic_without_the_model(
    original: str, expected: set[tuple[str, int]]
) -> None:
    assert named_periods(original) == expected


@pytest.mark.parametrize(
    ("original", "english"),
    [
        (LEAVE_AR, LEAVE_EN),
        ("كم المبيعات في الربع الأول من عام ٢٠٢٦؟", "What were the sales in Q1 2026?"),
        ("كم المبيعات في مارس 2026؟", "What were the sales in March 2026?"),
        ("كم يوم إجازة بعد عشر سنوات؟", "How many leave days after 10 years?"),
        ("أين يقع عميلنا شركة النيل؟", "Where is our customer شركة النيل located?"),
        ("قارن مبيعات الربع الأول ٢٠٢٦ بالربع الثاني", "Compare Q1 2026 sales with Q2"),
    ],
)
def test_faithful_translations_pass(original: str, english: str) -> None:
    assert check_translation(original, english) is None


@pytest.mark.parametrize(
    ("original", "english", "problem"),
    [
        (LEAVE_AR, LEAVE_AR, "not_english"),
        ("المبيعات في الربع الأول 2026", "Sales in Q1 2025", "numbers_changed"),
        ("المبيعات في الربع الأول", "Sales in Q1 2026", "numbers_changed"),
        ("كم عدد الطلبات فوق 500؟", "How many orders are there?", "numbers_changed"),
        ("المبيعات في الربع الأول 2026", "Sales in Q2 2026", "period_changed"),
        ("المبيعات في عام 2026", "Sales in March 2026", "period_changed"),
        ("مبيعات الربع الأول والربع الثاني 2026", "Sales in Q1 2026", "period_changed"),
        (
            "قارن مبيعات الربع الأول ٢٠٢٦ بالربع الثاني",
            "Compare Q1 2026 sales with Q3",
            "period_changed",
        ),
    ],
)
def test_a_translation_that_shifts_the_question_is_refused(
    original: str, english: str, problem: str
) -> None:
    assert check_translation(original, english) == problem
    with pytest.raises(TranslationFailed) as failure:
        to_english(answering(english), original)
    assert failure.value.code == problem


@pytest.mark.parametrize(
    ("step", "code"),
    [
        (GatewayUnavailable("down"), "unavailable"),
        ("What is our annual leave policy?", "no_json_object"),
        ('{"english": ""}', "missing_english"),
        ('{"english": 5}', "missing_english"),
        (json.dumps({"english": "leave " * 300}), "too_long"),
    ],
)
def test_no_usable_translation_is_a_typed_failure(step: str | Exception, code: str) -> None:
    with pytest.raises(TranslationFailed) as failure:
        to_english(FakeModelClient({"translate": [step]}), LEAVE_AR)
    assert failure.value.code == code


def test_the_fake_double_never_pretends_to_translate() -> None:
    with pytest.raises(TranslationFailed):
        to_english(FakeModelClient(), LEAVE_AR)


def test_the_average_order_is_not_read_as_demand() -> None:
    original = "عايز أعرف المبيعات في الربع التاني ٢٠٢٦، ومتوسط الطلب في نفس الربع"
    english = "I want to know the sales in Q2 2026, and the average demand in the same quarter"
    assert sales_words(original, english) == (
        "I want to know the sales in Q2 2026, and the average order value in the same quarter"
    )
    assert sales_words("ما هو الطلب على المنتج؟", "What is the demand?") == "What is the demand?"


def test_net_sales_in_arabic_stay_net_sales() -> None:
    # Live, 12 December 2026: "صافي المبيعات يومياً" was read as "Daily gross sales".
    original = "صافي المبيعات يومياً من 1 إلى 7 مارس 2026"
    english = "Daily gross sales from 1 to 7 March 2026"
    assert sales_words(original, english) == "Daily net sales from 1 to 7 March 2026"
    gross = "إجمالي المبيعات شاملة الضريبة وصافي المبيعات في الربع الأول 2026"
    both = "Gross sales including tax and net sales in Q1 2026"
    assert sales_words(gross, both) == both
    assert sales_words("إجمالي المبيعات في 2025", "Gross sales in 2025") == "Gross sales in 2025"


def test_fulfilment_and_tax_basis_survive_translation() -> None:
    assert (
        sales_words("المبيعات المنفذة قبل الضريبة في يناير", "Gross sales in January")
        == "net fulfilled sales in January"
    )
    assert sales_words("الطلبات المنفذة", "Completed orders") == "Completed orders"
    assert sales_words("المبيعات شاملة الضريبة", "Gross sales") == "Gross sales"


def test_completed_sales_are_not_relabelled_as_recognized_revenue() -> None:
    assert (
        sales_words("المبيعات المنفذة قبل الضريبة", "Net sales revenue executed in April")
        == "Net fulfilled sales in April"
    )


@pytest.mark.parametrize(
    ("original", "english"),
    [
        ("من 3 فبراير إلى 17 مارس 2026", "From 4 February to 17 March 2026"),
        ("من يوليو 2024 إلى يونيو 2026", "From 2024-07-09 to 2026-06-30"),
        ("هل تم دفع الفاتورة INV-١٢٣٤٥؟", "Has invoice ORD-12345 been paid?"),
        ("وماذا عن المنتج SKU-AB-42؟", "And what about SKU-CD-42?"),
        ("هل الرصيد سالب ٢٥٠ دولار؟", "Is the balance USD 250?"),
        ("هل الخصم ١٥٪؟", "Is the discount 15?"),  # noqa: RUF001
        ("هل تم دفع ٥ دولار؟", "Were 5 euros paid?"),  # noqa: RUF001
        ("هل تم دفع ٥ دولار؟", "Were 6 dollars paid?"),  # noqa: RUF001
        ("هل تم السداد يوم ٣ يونيو ٢٠٢٦؟", "Was payment made on June 4, 2026?"),
        ("هل تم السداد يوم 2026-06-03؟", "Was payment made on 2026-06-04?"),
    ],
)
def test_changed_bilingual_question_facts_stop_before_routing(original: str, english: str) -> None:
    with pytest.raises(TranslationFailed):
        to_english(answering(english), original)


@pytest.mark.parametrize(
    ("original", "english"),
    [
        ("هل المبلغ ١٬٥٠٠٫٠٠ دولار؟", "Is the amount USD 1500?"),  # noqa: RUF001
        ("هل الخصم ١٥٪؟", "Is the discount 15 percent?"),  # noqa: RUF001
        ("هل تم السداد يوم ٣ يونيو ٢٠٢٦؟", "Was payment made on 2026-06-03?"),
        ("وماذا عن المنتج SKU-AB-٤٢؟", "And what about SKU-AB-42?"),
        ("هل الرصيد سالب ٢٥٠ دولار؟", "Is the balance USD -250?"),
    ],
)
def test_preserve_bilingual_question_facts(original: str, english: str) -> None:
    assert to_english(answering(english), original) == english


def test_translated_invoice_question_keeps_the_record_route() -> None:
    english = "Has invoice INV-12345 been paid?"
    translated = to_english(answering(english), "هل تم دفع الفاتورة INV-١٢٣٤٥؟")
    assert route_chat(translated, None).route == "documents"


def test_egyptian_hiring_choice_cannot_be_negated_or_dropped() -> None:
    question = "نكمّل خطة الرياض زي ما هي، ولا نعيّن على مراحل، ولا نأجّل؟"
    for middle in ("without setting stages", "not phase hiring", "drop recruitment"):
        with pytest.raises(TranslationFailed, match="hiring_choice_changed"):
            to_english(answering(f"Should we continue, {middle}, or delay?"), question)
    translated = "Should we continue with Riyadh as planned, phase hiring, or delay?"
    assert to_english(answering(translated), question) == translated
