"""M8 Arabic replies: which translations of a verified answer are refused, and fixed text."""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.chat.arabic import _ABSTENTIONS, check_arabic, sales_summary, to_arabic
from app.reporting.contracts import AbstentionCode, Period
from app.reporting.model_client import (
    CancelToken,
    FakeModelClient,
    GatewayUnavailable,
    InferenceCancelled,
)

CARRY_EN = "Up to five unused days may be carried over and expire on 31 March."
CARRY_AR = "يمكن ترحيل ما يصل إلى 5 أيام غير مستخدمة وتنتهي في 31 مارس."


@pytest.mark.parametrize(
    ("english", "arabic", "problem"),
    [
        (CARRY_EN, CARRY_AR, None),
        (CARRY_EN, CARRY_AR.replace("31", "٣١"), None),
        (CARRY_EN, CARRY_AR.replace("5", "6"), "numbers_changed"),
        (CARRY_EN, CARRY_AR.replace("5", "خمسة"), None),
        (CARRY_EN, CARRY_AR.replace("إلى 5", "لخمسة"), None),
        (CARRY_EN, CARRY_AR.replace("5", "ستة"), "numbers_changed"),
        (CARRY_EN, CARRY_AR.replace("5", "خمسة عشر"), "numbers_changed"),
        ("It takes fifteen days.", "يستغرق خمسة عشر يومًا.", None),
        ("It takes ten days.", "يستغرق خمسة عشر يومًا.", "numbers_changed"),
        (CARRY_EN, CARRY_AR.replace("مارس", "مايو"), "months_changed"),
        (CARRY_EN, CARRY_EN, "not_arabic"),
        ("Work is delivered in two-week increments.", "يُسلَّم العمل على مراحل كل أسبوعين.", None),
        ("Report it within one hour.", "أبلغ عنه خلال ساعة واحدة.", None),
        ("Parents may take ten days.", "يمكن للوالدين أخذ 10 أيام.", None),
        ("Passwords are never shared.", "لا تتم مشاركة كلمات المرور أبدًا.", None),
        ("Passwords are never shared.", "تتم مشاركة كلمات المرور.", "negation_lost"),
        ("Net sales were USD 1,200.50 in Q1 2026.", "بلغ الصافي 1200.50 USD في Q1 2026.", None),
        ("Sales in Q1 2026 grew.", "نمت المبيعات في الربع الأول من 2026.", None),
        ("Sales in Q1 2026 grew.", "نمت المبيعات في الربع الثاني من 2026.", "quarter_changed"),
        ("Integration Hub connects ERP.", "يربط Integration Hub نظام ERP.", None),
    ],
)
def test_an_arabic_sentence_must_keep_the_facts(
    english: str, arabic: str, problem: str | None
) -> None:
    assert check_arabic(english, arabic) == problem


def test_a_refused_translation_is_retried_once_and_never_partly_used() -> None:
    good = json.dumps({"arabic": [CARRY_AR]})
    bad = json.dumps({"arabic": [CARRY_AR.replace("5", "6")]})
    rejected: list[str] = []
    assert to_arabic(
        FakeModelClient({"translate": [bad, good]}), [CARRY_EN], rejected=rejected.append
    ) == [CARRY_AR]
    assert rejected == ["numbers_changed"]
    assert to_arabic(FakeModelClient({"translate": [bad, bad, good]}), [CARRY_EN]) is None
    # One sentence missing: nothing is used.
    model = FakeModelClient({"translate": [good, good]})
    assert to_arabic(model, [CARRY_EN, "It is paid."]) is None
    assert to_arabic(FakeModelClient({"translate": [GatewayUnavailable("x")]}), [CARRY_EN]) is None


def test_cancelling_still_cancels() -> None:
    token = CancelToken()
    token.cancel()
    with pytest.raises(InferenceCancelled):
        to_arabic(FakeModelClient(), [CARRY_EN], token)


def test_fixed_text_covers_every_refusal_and_names_the_period() -> None:
    assert set(_ABSTENTIONS) == set(AbstentionCode)
    shown = dict.fromkeys(("order_count", "net_sales", "tax_amount", "gross_sales"), "USD 1.00")
    february = Period(
        kind="month", start=date(2026, 2, 1), end=date(2026, 2, 28), label="February 2026"
    )
    assert "فبراير 2026" in sales_summary(february, shown)
    second = Period(kind="quarter", start=date(2026, 4, 1), end=date(2026, 6, 30), label="Q2 2026")
    assert "الربع الثاني من 2026" in sales_summary(second, shown)


def test_net_sales_and_network_sales_are_distinct() -> None:
    sentence = "بلغت مبيعات الشبكة المحققة 50 دولارًا."
    response = json.dumps({"arabic": [sentence]})
    model = FakeModelClient({"translate": [response, response]})
    assert to_arabic(model, ["Net fulfilled sales were 50 dollars."]) == [
        "بلغ صافي المبيعات المنفذة 50 دولارًا."
    ]
    assert to_arabic(model, ["Network sales were 50 dollars."]) == [sentence]


def test_arabic_number_words_and_ordinals_count_as_the_figure() -> None:
    from app.chat.arabic import check_arabic

    assert (
        check_arabic(
            "HR schedules an access review on day five.",
            "تجدول الموارد البشرية مراجعة الوصول في اليوم الخامس.",
        )
        is None
    )
    assert (
        check_arabic("No match in the 60-contract register.", "لا يوجد تطابق في سجل العقود الستين.")
        is None
    )
    # A different number is still refused.
    assert (
        check_arabic(
            "No match in the 60-contract register.", "لا يوجد تطابق في سجل العقود الخمسين."
        )
        == "numbers_changed"
    )


def test_glossary_is_only_for_terms_the_sentence_contains() -> None:
    from app.chat.arabic import SYSTEM_PROMPT

    assert "only where the English sentence contains the term" in SYSTEM_PROMPT
    assert "employees receive leave" not in SYSTEM_PROMPT


@pytest.mark.parametrize(
    ("english", "arabic"),
    [
        ("The balance is USD 250.", "الرصيد 250 يورو."),
        ("The balance is USD 250.", "الرصيد 250."),
        ("The discount is 15%.", "الخصم 15."),
        ("The quantity is 15.", "الكمية 15٪."),
        ("The product is SKU-AB-42.", "المنتج SKU-CD-42."),
        ("USD 10 and EUR 20.", "20 دولار و10 يورو."),
    ],
)
def test_changed_units_or_codes_are_rejected(english: str, arabic: str) -> None:
    assert check_arabic(english, arabic) == "numbers_changed"


def test_translation_keeps_currency_across_numeric_formats() -> None:
    assert check_arabic("Total USD 1,500.00.", "الإجمالي ١٬٥٠٠ دولار.") is None  # noqa: RUF001
    assert check_arabic("Discount of 15 percent.", "الخصم ١٥ بالمائة.") is None  # noqa: RUF001


def test_unexpected_script_is_rejected_but_source_names_are_preserved() -> None:
    assert (
        check_arabic("Start hiring in Riyadh.", "ابدأ التوظيف 阶段性 في الرياض.")
        == "unexpected_script"
    )
    assert check_arabic("Contact 東京 today.", "اتصل بشركة 東京 اليوم.") is None
