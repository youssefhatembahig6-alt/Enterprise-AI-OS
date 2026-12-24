"""Plan PR 8, review of de29c3d: a translation keeps each quantity with its own unit, limit
and place. The sentences are made up; no model is called."""

from __future__ import annotations

import json

import pytest

from app.chat.arabic import check_arabic
from app.chat.translation import check_translation
from app.documents import arabic_sources
from app.reporting.model_client import FakeModelClient

changed = arabic_sources.changed


# -- the unit of a duration -----------------------------------------------------------------------

DURATIONS = {  # one, two (dual), a few, many; and what each is in English
    "hour": ("ساعة واحدة", "ساعتين", "5 ساعات", "ثلاثون ساعة"),
    "day": ("يوم واحد", "يومين", "خمسة أيام", "٣٠ يومًا"),
    "week": ("أسبوع واحد", "أسبوعين", "5 أسابيع", "30 أسبوعًا"),
    "month": ("شهر واحد", "شهرين", "خمسة أشهر", "30 شهرًا"),
    "year": ("سنة واحدة", "سنتين", "5 سنوات", "ثلاثين سنة"),
}
AMOUNTS = (("one", "1"), ("two", "2"), ("five", "5"), ("thirty", "30"))


def in_words(n: int, unit: str, digits: bool = False) -> str:
    return f"{AMOUNTS[n][digits]} {unit}{'s' if n else ''}"


@pytest.mark.parametrize("unit", DURATIONS)
@pytest.mark.parametrize("n", range(4))
def test_only_the_same_unit_is_accepted(unit: str, n: int) -> None:
    arabic = f"مدة المراجعة {DURATIONS[unit][n]}."
    for digits in (False, True):
        assert changed(arabic, f"The review takes {in_words(n, unit, digits)}.") is None
        for other in DURATIONS:
            if other != unit:
                english = f"The review takes {in_words(n, other, digits)}."
                assert changed(arabic, english) == "units_changed", english


@pytest.mark.parametrize(
    ("arabic", "english"),
    [
        # as reported
        ("الحد الأقصى 5 أيام", "The maximum is 5 hours."),
        ("الحد الأقصى 5 أيام", "The limit is 5 years."),
        ("الإجازة 1 يوم", "Leave is a month."),
        # without a number
        ("الإجازة يوم", "Leave is a week."),
        ("لمدة عام", "For a month."),
        ("مدة العقد شهر", "The contract runs for one year."),
        ("راتب شهري", "An annual salary."),
        ("تُرسل التقارير أسبوعيًا", "Reports are sent daily."),
        ("يُدفع البدل كل شهر", "The allowance is paid every week."),
        ("يُدفع البدل كل شهر", "The allowance is paid."),
        # a unit exchanged between two
        ("مهلة 5 أيام و3 أسابيع", "A period of 3 days and 5 weeks."),
        ("مهلة 5 أيام و3 أسابيع", "A period of 5 weeks and 3 days."),
        ("ساعتان في اليوم لمدة 3 أشهر", "Two hours a month for 3 days."),
        ("سنة و6 أشهر", "A month and 6 years."),
        # joined and definite forms
        ("خلال الأيام الخمسة الأولى", "Within the first five weeks."),
        ("بعد شهرين", "After two years."),
        ("لأسبوعين", "For two months."),
        ("خمسة (5) أيام", "Five (5) months."),
        ("من 3 إلى 5 أيام", "From 3 to 5 weeks."),
        ("بين يومين وخمسة أيام", "Between two and five hours."),
        ("مدة التجربة (بالأيام): 5", "Trial period (months): 5"),
        ("3 ليالٍ", "3 days."),
        # part of a unit, and working days
        ("نصف يوم", "A full day."),
        ("نصف يوم", "Half an hour."),
        ("يوم ونصف", "A day."),
        ("خلال 5 أيام عمل", "Within 5 days."),
        ("خلال 5 أيام", "Within 5 working days."),
        # money and shares
        ("الغرامة 100 دولار و200 جنيه", "The fine is EGP 100 and USD 200."),
        ("خصم 10% لمدة 20 يومًا", "A discount of 20% for 10 days."),
        ("خصم 10% على 20 جهازًا", "A discount of 20% on 10 devices."),
    ],
)
def test_a_unit_that_changes_is_refused(arabic: str, english: str) -> None:
    codes = ("units_changed", "order_changed", "numbers_changed")
    assert changed(arabic, english) in codes  # "half" is a number as well


@pytest.mark.parametrize(
    ("arabic", "english"),
    [
        ("الموظف 5 أيام والمدير 10 أيام", "The employee gets 10 days and the manager 5 days."),
        ("5 موظفين و3 أجهزة", "3 employees and 5 devices."),
        (
            "الرسوم 40 دولارًا للفرد و70 دولارًا للعائلة",
            "The fee is USD 70 each and USD 40 a family.",
        ),
        ("يوم للسفر وشهر للإعداد", "A month for travel and a day to prepare."),
        ("اليوم الخامس من كل شهر", "The sixth day of each month."),
        ("الإجازة 5 أيام", "Leave is 6 days."),
        ("الإجازة أسبوعان", "Leave is three weeks."),
        ("الإجازة أسبوعان", "Leave is a week."),
        ("تُدفع مرتين في الشهر", "It is paid three times a month."),
    ],
)
def test_a_quantity_that_changes_or_moves_is_refused(arabic: str, english: str) -> None:
    assert changed(arabic, english) in ("numbers_changed", "order_changed")


# -- limits, negations and the order of events ----------------------------------------------------


@pytest.mark.parametrize(
    ("arabic", "english"),
    [
        ("الحد الأقصى 5 أيام", "Leave is 5 days."),
        ("الحد الأقصى 5 أيام", "The minimum is 5 days."),
        ("الحد الأدنى للخبرة 3 سنوات", "The experience is 3 years."),
        ("الإجازة 5 أيام", "Leave is at most 5 days."),
        ("الإجازة 5 أيام", "Leave is more than 5 days."),
        ("لا تقل المدة عن 3 أيام ولا تزيد على 5 أيام", "At most 3 days and at least 5 days."),
        ("لا تزيد المدة على 30 يومًا", "The period exceeds 30 days."),
        ("أكثر من 5 أيام", "Less than 5 days."),
        ("أكثر من 5 أيام", "5 days."),
        ("أقل من 3 أشهر", "At least 3 months."),
        ("3 أشهر على الأقل", "3 months at most."),
        ("5 أيام فأكثر", "5 days or less."),
        ("لا يجوز أن تتجاوز الإجازة 14 يومًا", "Leave may exceed 14 days."),
    ],
)
def test_a_limit_that_changes_is_refused(arabic: str, english: str) -> None:
    assert changed(arabic, english) in ("limit_changed", "negation_changed")


@pytest.mark.parametrize(
    ("arabic", "english"),
    [
        ("لا يجوز ترحيل 5 أيام", "5 days may be carried over."),
        ("يجوز ترحيل 5 أيام", "5 days may not be carried over."),
        (
            "لا تُصرف التذاكر في المباني الجديدة",
            "Tickets are issued in the new buildings, under the unit.",
        ),
        ("لا يدفع الموظف في الولايات المتحدة", "The employee pays in the United States."),
        ("لا تُدفع الإجازة ولا تُرحّل", "Leave is not paid and is carried over."),
        ("لا يحق أخذ أكثر من 5 أيام دون موافقة", "At most 5 days may be taken."),
    ],
)
def test_a_negation_that_changes_is_refused(arabic: str, english: str) -> None:
    assert changed(arabic, english) == "negation_changed"


@pytest.mark.parametrize(
    ("arabic", "english"),
    [
        ("قبل السفر بـ 5 أيام", "5 days after travel."),
        ("قبل السفر بـ 5 أيام", "5 days of travel."),
        ("بعد 5 أيام من السفر", "5 days before travel."),
        ("خلال 5 أيام من السفر", "5 days before travel."),
        (
            "قبل البداية بـ 3 أيام وبعد النهاية بـ 5 أيام",
            "3 days after the start and 5 days before the end.",
        ),
        ("يُقدَّم الطلب بعد الموافقة وقبل السفر", "Apply before approval and after travel."),
    ],
)
def test_an_order_of_events_that_changes_is_refused(arabic: str, english: str) -> None:
    assert changed(arabic, english) == "order_changed"


# -- what must still pass -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("arabic", "english"),
    [
        ("الحد الأقصى 5 أيام", "The maximum is 5 days."),
        ("الحد الأقصى 5 أيام", "The limit is five days."),
        ("الحد الأقصى للإجازة 5 أيام", "Leave is limited to 5 days."),
        ("الحد الأقصى للإجازة 5 أيام", "Up to 5 days of leave."),
        ("الإجازة 1 يوم", "Leave is one day."),
        ("الإجازة 1 يوم", "Leave is a day."),
        ("لمدة عام", "For a year."),
        ("راتب شهري", "A monthly salary."),
        ("تُرسل التقارير أسبوعيًا", "Reports are sent every week."),
        ("سنة و6 أشهر", "One year and six months."),
        ("يوم ونصف", "A day and a half."),
        ("نصف يوم", "Half a day."),
        ("خلال الأيام الخمسة الأولى", "Within the first five days."),
        ("خمسة (5) أيام", "Five (5) days."),
        ("من 3 إلى 5 أيام", "3 to 5 days."),
        ("خلال 5 أيام عمل", "Within 5 business days."),
        ("مدة التجربة (بالأيام): 5", "Trial period (days): 5"),
        ("مدة التجربة ثلاثة أشهر", "A three-month trial period."),
        ("لا تقل المدة عن 3 أيام ولا تزيد على 5 أيام", "At least 3 days and no more than 5 days."),
        ("3 أشهر على الأقل", "At least 3 months."),
        ("5 أيام فأكثر", "5 days or more."),
        ("لا يحق للموظف أخذ أكثر من 14 يومًا", "An employee may not take more than 14 days."),
        ("أكثر من 5 أيام", "More than 5 days."),
        ("قبل السفر بـ 5 أيام", "5 days before travel."),
        ("بعد 5 أيام من السفر", "5 days after travel."),
        ("خلال 5 أيام من تاريخ السفر", "Within 5 days of the travel date."),
        ("يجب الحصول على موافقة مسبقة", "Prior approval is required."),
        ("تتم الموافقة من قبل المدير", "Approval is given by the manager."),
        ("يعمل الموظفون عن بعد يومين في الأسبوع", "Employees work remotely two days a week."),
        ("الغرامة 100 دولار و200 جنيه", "The fine is USD 100 and EGP 200."),
        ("تبدأ الدوريات يوم الأحد", "Patrols start on Sunday."),
        ("تنتهي السنة المالية 2026 في يونيو", "Fiscal year 2026 ends in June."),
        ("يغلق المكتب الساعة 5 مساءً", "The office closes at 5 pm."),
        ("ساعات العمل من 9 إلى 5", "Working hours are 9 to 5."),
        ("يتولى المدير العام الموافقة", "The general manager approves."),
        ("اليوم الخامس من كل شهر", "The fifth day of each month."),
        ("إجازة غير مدفوعة لمدة شهر", "Unpaid leave for a month."),
        ("لا تُدفع الإجازة ولا تُرحّل", "Leave is neither paid nor carried over."),
        ("تُدفع مرتين في الشهر", "It is paid twice a month."),
        ("الأجر بالساعة 40 جنيهًا", "The hourly wage is EGP 40."),
        ("3 ليالٍ", "3 nights."),
        ("لأسبوعين", "For two weeks."),
        ("يقدّم الموظفون الطلبات يوم الاثنين", "Employees submit requests on Monday."),
        ("على جميع الموظفين الالتزام", "All employees must comply."),
        ("مائة وعشرون يومًا", "One hundred and twenty days."),
        ("5 موظفين و3 أجهزة", "5 employees and 3 devices."),
    ],
)
def test_a_faithful_translation_still_passes(arabic: str, english: str) -> None:
    assert changed(arabic, english) is None


# -- the second attempt, the answer in Arabic and the question ------------------------------------


def test_a_changed_unit_is_asked_for_again_once_and_then_left_out() -> None:
    arabic = "الحد الأقصى 5 أيام"
    wrong, right = "The maximum is 5 hours.", "The maximum is 5 days."
    for second, expected in ((right, {arabic: right}), (wrong, {})):
        replies = [json.dumps({"english": [text]}) for text in (wrong, second)]
        model = FakeModelClient(script={"translate": [*replies]})
        codes: list[str] = []
        assert arabic_sources.in_english(model, [arabic], None, codes.append) == expected
        assert len(model.calls) == arabic_sources.ATTEMPTS == 2
        assert codes == ["units_changed"] * (1 if expected else 2)
        first, again = (messages for _, messages in model.calls)
        assert len(first) == 2 and "unit" in again[-1]["content"]  # says what was wrong
        assert wrong not in json.dumps(again) and first[1] == again[1]


@pytest.mark.parametrize(
    ("english", "arabic", "accepted"),
    [
        ("The maximum is 5 days.", "الحد الأقصى 5 ساعات.", False),
        ("The maximum is five days.", "الحد الأقصى 5 أيام.", True),
        ("The warranty is two years.", "الضمان شهران.", False),
        ("The warranty is two years.", "الضمان سنتان.", True),
        ("Leave is one month.", "الإجازة يوم واحد.", False),
        ("It takes 3 days and 5 weeks.", "يستغرق 5 أيام و3 أسابيع.", False),
        ("It takes 3 days and 5 weeks.", "يستغرق 3 أيام و5 أسابيع.", True),
    ],
)
def test_the_answer_in_arabic_keeps_its_units(english: str, arabic: str, accepted: bool) -> None:
    assert (check_arabic(english, arabic) is None) is accepted


@pytest.mark.parametrize(
    ("arabic", "english", "accepted"),
    [
        ("هل الحد الأقصى 5 أيام؟", "Is the maximum 5 hours?", False),
        ("هل الحد الأقصى 5 أيام؟", "Is the maximum 5 days?", True),
        ("هل الضمان سنتان؟", "Is the warranty two months?", False),
        ("هل الضمان سنتان؟", "Is the warranty two years?", True),
    ],
)
def test_the_question_keeps_its_units(arabic: str, english: str, accepted: bool) -> None:
    assert (check_translation(arabic, english) is None) is accepted
