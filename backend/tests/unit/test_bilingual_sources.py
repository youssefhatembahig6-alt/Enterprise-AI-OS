"""Plan PR 8: words and numbers in both languages, and the fixed rules a blind translation of
an Arabic quote has to pass before the checker may read it. No model."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.config import RelevanceFilter
from app.documents import arabic_sources, language
from app.documents.answers import checker_premise, relevance_filter
from app.reporting.model_client import FakeModelClient

LIMIT = "الحد الأقصى لتكلفة جهاز الموظف الجديد هو 1,350 دولارًا أمريكيًا."
RETURN = "يجب على الموظف المغادر إعادة جميع المعدات خلال خمسة أيام عمل من تاريخ الاستقالة."


# -- a translation that says something else ------------------------------------------------------


@pytest.mark.parametrize(
    ("arabic", "english"),
    [
        (LIMIT, "The maximum cost of a new employee's device is USD 1,350."),
        (RETURN, "A departing employee must return all equipment within five working days."),
        (
            "مدة ضمان كل جهاز سنتان من تاريخ الشراء.",
            "Each device has a two-year warranty from purchase.",
        ),
        ("لا يغطي الضمان الشاشة المكسورة.", "The warranty does not cover a broken screen."),
        ("يجب ألا تزيد المدة على ٣٠ يومًا.", "The period must not exceed 30 days."),
        ("الميزانية ثلاثة آلاف جنيه.", "The budget is EGP 3,000."),
        ("الحد الأدنى للطلب 5 آلاف ريال.", "The minimum order is SAR 5,000."),
        ("نسبة الخصم 12 في المائة.", "The discount is 12%."),
        (
            "يسري الاتفاق في الربع الأول من 2026.",
            "The agreement applies in the first quarter of 2026.",
        ),
        ("قد يستغرق ذلك أسبوعين.", "It may take two weeks."),
        ("يدفع الموظف قبل السفر.", "The employee pays before travelling."),
    ],
)
def test_a_faithful_translation_is_accepted(arabic: str, english: str) -> None:
    assert arabic_sources.changed(arabic, english) is None


@pytest.mark.parametrize(
    ("arabic", "english", "code"),
    [
        (LIMIT, "The maximum cost of a new employee's device is USD 1,530.", "numbers_changed"),
        (LIMIT, "The maximum cost of a new employee's device is EUR 1,350.", "units_changed"),
        (LIMIT, "The minimum cost of a new employee's device is USD 1,350.", "limit_changed"),
        (LIMIT, "The maximum cost of a device is USD 1,350 for 2 years.", "numbers_changed"),
        (RETURN, "Equipment must be returned within fifteen working days.", "numbers_changed"),
        (
            RETURN,
            "A departing employee must not return equipment within five days.",
            "negation_changed",
        ),
        (
            "لا يغطي الضمان الشاشة المكسورة.",
            "The warranty covers a broken screen.",
            "negation_changed",
        ),
        ("الحد الأدنى للطلب 5 آلاف ريال.", "The maximum order is SAR 5,000.", "limit_changed"),
        ("نسبة الخصم 12 في المائة.", "The discount is 12.", "units_changed"),
        ("يدفع الموظف قبل السفر.", "The employee pays after travelling.", "order_changed"),
        ("ينتهي العقد في 2026-03-01.", "The contract ends on 2026-01-03.", "dates_changed"),
        ("المرجع NT-77Q نافذ.", "Reference NT-77O is in force.", "numbers_changed"),
        (LIMIT, LIMIT, "not_english"),
        (LIMIT, "", "not_english"),
    ],
)
def test_a_translation_that_changes_a_fact_is_refused(arabic: str, english: str, code: str) -> None:
    assert arabic_sources.changed(arabic, english) == code


def test_one_call_translates_all_and_a_second_only_what_was_wrong() -> None:
    good, wrong = "Each device costs USD 1,350 at most.", "Return equipment in nine days."
    right = "All equipment must be returned within five working days."
    replies = [json.dumps({"english": [good, wrong]}), json.dumps({"english": [right]})]
    model = FakeModelClient(script={"translate": list(replies)})
    codes: list[str] = []
    done = arabic_sources.in_english(model, [LIMIT, RETURN, LIMIT], None, codes.append)
    assert done == {LIMIT: good, RETURN: right}
    assert codes == ["numbers_changed"] and len(model.calls) == 2
    asked = [json.loads(messages[1]["content"])["passages"] for _, messages in model.calls]
    assert asked == [[LIMIT, RETURN], [RETURN]]


@pytest.mark.parametrize("reply", ["{}", '{"english": ["one"]}', '{"english": "x"}', "not json"])
def test_a_reply_of_another_shape_translates_nothing(reply: str) -> None:
    model = FakeModelClient(script={"translate": [reply, reply]})
    assert arabic_sources.in_english(model, [LIMIT, RETURN]) == {}
    assert len(model.calls) == arabic_sources.ATTEMPTS


def test_the_checker_reads_the_translation_and_never_the_arabic() -> None:
    passage = {
        "title": "Devices",
        "prefix": "",
        "heading_path": [],
        "span_text": f"{LIMIT} {RETURN}",
    }
    premise = checker_premise([passage], LIMIT, "The maximum is USD 1,350.")
    assert premise == "Devices\nThe maximum is USD 1,350." and not language.has_arabic(premise)


# -- words and numbers ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("خمسة أيام", {"5"}),
        ("خمسة وعشرون يومًا", {"25"}),
        ("ثلاثة آلاف", {"3000"}),
        ("مئتان وخمسون", {"250"}),
        ("ألف ومئتان وخمسة وعشرون", {"1225"}),
        ("ثلاثة آلاف وخمسمائة", {"3500"}),
        ("خمسة أيام وعشرة أشهر", {"5", "10"}),
        ("سنتان من التاريخ", {"2"}),
        ("بلا أرقام", set()),
    ],
)
def test_arabic_number_words(text: str, numbers: set[str]) -> None:
    assert language.number_words(text) == numbers


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("twenty-five", {"25"}),
        ("three thousand", {"3000"}),
        ("a hundred", {"100"}),
        ("none", set()),
    ],
)
def test_english_number_words(text: str, numbers: set[str]) -> None:
    assert language.english_number_words(text) == numbers


def test_folding_keeps_the_place_of_every_character() -> None:
    text = "الضَّمَان ٣٠ يومًا"
    folded, places = language.folded(text)
    assert folded == language.fold(text) == "الضمان 30 يوما"
    at = folded.index("30")
    assert text[places[at] : places[at + 1] + 1] == "٣٠"


@pytest.mark.parametrize(
    ("question", "passage", "shared"),
    [
        ("ما مدة الضمان؟", "يسري ضمان الجهاز سنتين.", True),
        ("ما مدة الضمان؟", "تغلق المكاتب يوم الجمعة.", False),
        ("ما هي سياسة السفر؟", "ما هي مواعيد العمل؟", False),  # question words only
    ],
)
def test_arabic_words_are_compared_without_their_endings(
    question: str, passage: str, shared: bool
) -> None:
    assert language.shares_arabic(question, passage) is shared


# -- relevance across languages -------------------------------------------------------------------


def passage(text: str, nearness: float | None) -> dict[str, Any]:
    return {"span_text": text, "prefix": "", "nearness": nearness, "score": nearness or 0.0}


def test_an_arabic_passage_is_kept_for_an_english_question_only_when_near() -> None:
    near, far, unknown = passage(LIMIT, 0.52), passage(RETURN, 0.41), passage(RETURN, None)
    english = passage("The canteen opens at noon.", 0.9)
    kept = relevance_filter(
        RelevanceFilter.LEXICAL,
        0.0,
        "What is the maximum device cost?",
        [near, far, unknown, english],
        cross_language=0.45,
    )
    assert kept == [near]  # nearness never excuses an English passage without a shared word
    assert not relevance_filter(
        RelevanceFilter.LEXICAL, 0.0, "What is the maximum device cost?", [near]
    )


def test_the_employees_own_arabic_words_keep_a_passage() -> None:
    own = passage(RETURN, 0.1)
    asked = "When must equipment be returned?"
    typed = "متى يجب إعادة المعدات؟"
    assert relevance_filter(RelevanceFilter.LEXICAL, 0.0, asked, [own], typed) == [own]
    assert not relevance_filter(
        RelevanceFilter.LEXICAL, 0.0, "When is lunch?", [own], "متى موعد الغداء؟"
    )


@pytest.mark.parametrize(
    ("text", "arabic"),
    [
        ("UAE (الإمارات) | 30 | 30", False),
        ("The Cairo office (مكتب القاهرة) opens at nine.", False),
        ("مكتب القاهرة (Cairo) يفتح في التاسعة.", True),
        ("(الإمارات العربية المتحدة) إجازة", True),
    ],
)
def test_a_label_in_both_languages_is_read_as_english(text: str, arabic: bool) -> None:
    assert language.is_arabic(text) is arabic
