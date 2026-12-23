"""Which alternative each figure belongs to, and what is needed together (Codex review 5 of
BUG-004).

* An Arabic question is read in translation. A translation can keep every amount and give it to
  another alternative, so a figure counts for one only when the employee's own words give it to
  the same one. Otherwise nothing is compared and the question is asked.
* What the employee says is needed together is no choice, whoever needs it and however it is
  said, also when the translation leaves the sentence out.

Every case is composed and checked, with and without a connected forecast. Fictional names and
figures; the approved budget is EUR 640,000."""

from __future__ import annotations

import itertools
import random
import time
from decimal import Decimal
from typing import Any

import pytest

from app.consultant.alternatives import together
from app.consultant.brief import in_own_words
from app.consultant.decide import Draft
from tests.unit.test_consultant_cost_evidence import costs, weigh, worked_out
from tests.unit.test_consultant_costs import PLANS

Pair = tuple[str, str]  # a name in English and in Arabic

ASWAN: Pair = ("Aswan depot", "مستودع أسوان")
CAIRO: Pair = ("Cairo depot", "مستودع القاهرة")
TANTA: Pair = ("Tanta depot", "مستودع طنطا")
FALCON: Pair = ("Falcon project", "مشروع الصقر")
PALM: Pair = ("Palm project", "مشروع النخيل")
OASIS: Pair = ("Oasis project", "مشروع الواحة")
NATRUN: Pair = ("Wadi El Natrun depot", "مستودع وادي النطرون")
ARAB: Pair = ("Borg El Arab depot", "مستودع برج العرب")
NORTH: Pair = ("North Aswan clinic", "عيادة شمال أسوان")
SOUTH: Pair = ("South Aswan clinic", "عيادة جنوب أسوان")

FITS, OVER, FAR = "590,000", "860,000", "970,000"


def asked(names: list[str], verb: str = "open") -> str:
    listed = ", ".join(f"the {n}" for n in names[:-1])
    return f"Should we {verb} {listed} or the {names[-1]}?"


def asked_ar(names: list[str], verb: str = "نفتح") -> str:
    return f"هل {verb} " + " أم ".join(names) + "؟"


def given(names: list[str], amounts: list[str]) -> str:
    return " ".join(f"{n}: EUR {a}." for n, a in zip(names, amounts, strict=True))


def given_ar(names: list[str], amounts: list[str]) -> str:
    return " ".join(f"{n}: {a} يورو." for n, a in zip(names, amounts, strict=True))


def both(
    pairs: tuple[Pair, ...], amounts: list[str], owners: tuple[int, ...] | None = None
) -> Pair:
    """The question in English and in Arabic. ``owners``: whose name the translation gives each
    amount; the employee gave them in order."""

    en, ar = [p[0] for p in pairs], [p[1] for p in pairs]
    order = owners or tuple(range(len(pairs)))
    return (
        f"{asked(en)} {given([en[o] for o in order], amounts)}",
        f"{asked_ar(ar)} {given_ar(ar, amounts)}",
    )


def undecided(draft: Draft, brief: dict[str, Any]) -> None:
    """Nothing is preferred, feasible, saved or left, and what to clarify is said."""

    assert draft.decision.preferred is None and not any(o.preferred for o in draft.options)
    assert not any(o.feasibility != "unknown" for o in draft.options), costs(draft)
    assert draft.calculations == [], [c.label for c in draft.calculations]
    lead = brief["recommendation"]["text"]
    assert "no option is preferred" in lead or "none is preferred" in lead, lead
    assert "لم يُفضَّل أي" in brief["ar"], brief["ar"]
    assert brief["missing"]


def prefers(draft: Draft, name: str, amount: str) -> None:
    """``name`` is preferred, and what is worked out for it starts from its own amount."""

    assert draft.decision.preferred is not None and name in draft.decision.preferred, costs(draft)
    chosen = next(o for o in draft.options if o.preferred)
    assert chosen.cost is not None and chosen.cost.value == Decimal(amount.replace(",", ""))


FORECAST = pytest.mark.parametrize("rows", [(), PLANS], ids=["alone", "forecast"])


# -- 1. an amount keeps its alternative ------------------------------------------------------------

SWAP_AR = (
    "هل نفتح مستودع أسوان أم مستودع القاهرة؟ مستودع أسوان: 590,000 يورو. مستودع القاهرة: "
    "860,000 يورو."
)
SWAPPED = (
    "Should we open the Aswan depot or the Cairo depot? Cairo depot: EUR 590,000. Aswan depot: "
    "EUR 860,000."
)
FAITHFUL = (
    "Should we open the Aswan depot or the Cairo depot? Aswan depot: EUR 590,000. Cairo depot: "
    "EUR 860,000."
)
CHANGES = [
    {},
    {"a1": "585000"},
    {"a1": "585000", "a2": "870000"},
    {"a1": "900000", "a2": "600000"},
    {"a1": "860000", "a2": "590000"},
]


@FORECAST
@pytest.mark.parametrize("changes", CHANGES)
@pytest.mark.parametrize(
    "says", [(), ("open the Cairo depot", "the Aswan depot"), ("Cairo depot",)]
)
def test_a_translation_that_swaps_two_costs_decides_nothing(
    rows: Any, changes: dict[str, str], says: tuple[str, ...]
) -> None:
    _, draft, brief = weigh(SWAPPED, *rows, wrote=SWAP_AR, overrides=changes, says=says)
    undecided(draft, brief)
    # Both amounts are named, and neither is given to an option.
    first, second = (changes.get(a, v) for a, v in (("a1", "590000"), ("a2", "860000")))
    for text in (brief["recommendation"]["text"], brief["ar"]):
        assert f"EUR {int(first):,}" in text and f"EUR {int(second):,}" in text


@FORECAST
@pytest.mark.parametrize(
    ("changes", "name", "amount"),
    [
        ({}, "Aswan", "590,000"),
        ({"a1": "585000"}, "Aswan", "585,000"),
        ({"a1": "585000", "a2": "870000"}, "Aswan", "585,000"),
        ({"a1": "900000", "a2": "600000"}, "Cairo", "600,000"),
    ],
)
def test_a_faithful_translation_is_answered_and_recalculated(
    rows: Any, changes: dict[str, str], name: str, amount: str
) -> None:
    _, draft, _ = weigh(FAITHFUL, *rows, wrote=SWAP_AR, overrides=changes)
    prefers(draft, name, amount)
    assert worked_out(draft) >= {"remaining_budget", "savings"}


NAMES = [
    (ASWAN, CAIRO, TANTA),
    (FALCON, PALM, OASIS),
    (NATRUN, ARAB, ASWAN),
    (("Jeddah office", "مكتب جدة"), ("Riyadh office", "مكتب الرياض"), ("Dammam office", "مكتب الدمام")),
]  # fmt: skip


@FORECAST
@pytest.mark.parametrize("names", [*NAMES, (NORTH, SOUTH)], ids=lambda n: n[0][0])
def test_every_order_of_the_owners_is_noticed(names: tuple[Pair, ...], rows: Any) -> None:
    amounts = [OVER, FITS, FAR][: len(names)]
    for owners in itertools.permutations(range(len(names))):
        english, arabic = both(names, amounts, owners)
        _, draft, brief = weigh(english, *rows, wrote=arabic)
        if owners == tuple(range(len(names))):
            prefers(draft, names[1][0], FITS)
        else:
            undecided(draft, brief)


@pytest.mark.parametrize("names", NAMES, ids=lambda n: n[0][0])
def test_one_wrong_name_among_three_decides_nothing(names: tuple[Pair, ...]) -> None:
    """The translation gives one amount to an alternative that has one, or to none of them."""

    _, arabic = both(names, [OVER, FITS, FAR])
    kind = names[0][0].split()[-1]
    for wrong in range(3):
        for other in [n for i, (n, _) in enumerate(names) if i != wrong] + [f"Minya {kind}"]:
            labels = [other if i == wrong else n for i, (n, _) in enumerate(names)]
            english = f"{asked([n for n, _ in names])} {given(labels, [OVER, FITS, FAR])}"
            _, draft, _ = weigh(english, wrote=arabic)
            assert draft.decision.preferred is None, (labels, costs(draft))
            assert not worked_out(draft) & {"savings"}


@FORECAST
@pytest.mark.parametrize("names", [(ASWAN, CAIRO), (ASWAN, TANTA), NAMES[3][:2], (NATRUN, ARAB)])
def test_names_swapped_everywhere_are_noticed(names: tuple[Pair, ...], rows: Any) -> None:
    """The translation agrees with itself: only the sound of the names shows the swap."""

    english, _ = both((names[1], names[0]), [FITS, OVER])
    _, arabic = both(names, [FITS, OVER])
    _, draft, brief = weigh(english, *rows, wrote=arabic)
    undecided(draft, brief)


@pytest.mark.parametrize("names", [(ASWAN, CAIRO), (ASWAN, TANTA), NAMES[3][:2], (NATRUN, ARAB)])
def test_a_faithful_translation_may_reorder(names: tuple[Pair, ...]) -> None:
    (one, one_ar), (two, two_ar) = names
    arabic = f"{asked_ar([one_ar, two_ar])} {given_ar([one_ar, two_ar], [FITS, OVER])}"
    for options in ([one, two], [two, one]):
        for rows in ([(one, FITS), (two, OVER)], [(two, OVER), (one, FITS)]):
            english = asked(options) + " " + given([n for n, _ in rows], [a for _, a in rows])
            _, draft, _ = weigh(english, wrote=arabic)
            prefers(draft, one, FITS)


def test_a_reordered_translation_of_other_names() -> None:
    """Costs in another order are matched by their amounts; the names need no sound for it."""

    _, arabic = both((FALCON, PALM), [FITS, OVER])
    english = f"{asked(['Falcon project', 'Palm project'])} Palm project: EUR {OVER}. Falcon project: EUR {FITS}."
    prefers(weigh(english, wrote=arabic)[1], "Falcon", FITS)
    wrong = f"{asked(['Falcon project', 'Palm project'])} Falcon project: EUR {OVER}. Palm project: EUR {FITS}."
    undecided(*weigh(wrong, wrote=arabic)[1:])


# Ways to ask in Arabic, and to give the costs. {a} and {b} are the names, {x} and {y} the costs.
WORDINGS = [
    "هل نفتح {a} أم {b}؟ {a}: {x} يورو. {b}: {y} يورو.",
    "هل نفتح {a} أو {b}؟ تكلفة {a} {x} يورو. تكلفة {b} {y} يورو.",
    "أيهما أفضل: {a} أم {b}؟ تكلفة {a} {x} يورو وتكلفة {b} {y} يورو.",
    "هل الأفضل أن نفتح {a} أم {b}؟ {a} سيكلف {x} يورو. {b} سيكلف {y} يورو.",
    "أيهما نختار، {a} أم {b}؟ {a}: {x} يورو. {b}: {y} يورو.",
    "نفتح {a} ولا {b}؟ {a}: {x} يورو. {b}: {y} يورو.",
    "هل نفتح {a} (بتكلفة {x} يورو) أم {b} (بتكلفة {y} يورو)؟",
    "هل نفتح {a} بتكلفة {x} يورو أم {b} بتكلفة {y} يورو؟",
    "هل نفتح {a} أم {b}؟ سيكلفنا {a} {x} يورو، أما {b} فسيكلفنا {y} يورو.",
    "نحتار بين {a} و{b}. {a}: {x} يورو. {b}: {y} يورو. ماذا تقترح؟",
    "هل نفتح {a} أم {b}؟ نحتاج {x} يورو لـ{a} و{y} يورو لـ{b}.",
]


@pytest.mark.parametrize("wording", WORDINGS)
@pytest.mark.parametrize("names", [(ASWAN, CAIRO), (FALCON, PALM), (NATRUN, ARAB), (NORTH, SOUTH)])
def test_the_wording_of_the_arabic_does_not_matter(wording: str, names: tuple[Pair, ...]) -> None:
    (one, one_ar), (_, two_ar) = names
    arabic = wording.format(a=one_ar, b=two_ar, x=FITS, y=OVER)
    faithful, swapped = (both(names, [FITS, OVER], o)[0] for o in ((0, 1), (1, 0)))
    prefers(weigh(faithful, wrote=arabic)[1], one, FITS)
    _, draft, _ = weigh(swapped, wrote=arabic)
    assert draft.decision.preferred is None and not draft.calculations, costs(draft)


# -- names in Latin letters, amounts given twice, no currency, the form --------------------------------


def test_names_typed_in_latin_letters() -> None:
    arabic = "هل نفتح مستودع Aswan أم مستودع Cairo؟ مستودع Aswan: 590,000 يورو. مستودع Cairo: 860,000 يورو."
    prefers(weigh(FAITHFUL, wrote=arabic)[1], "Aswan", FITS)
    undecided(*weigh(SWAPPED, wrote=arabic)[1:])
    mixed = "هل نفتح مستودع أسوان أم مستودع القاهرة؟ Aswan depot: EUR 590,000. Cairo depot: EUR 860,000."
    prefers(weigh(FAITHFUL, wrote=mixed)[1], "Aswan", FITS)
    undecided(*weigh(SWAPPED, wrote=mixed)[1:])


@pytest.mark.parametrize("names", [(ASWAN, CAIRO), (FALCON, PALM)])
def test_an_amount_given_twice(names: tuple[Pair, ...]) -> None:
    """Swapping equal amounts changes nothing until one of them changes."""

    right, arabic = both(names, [FITS, FITS])
    wrong, _ = both(names, [FITS, FITS], (1, 0))
    for english in (right, wrong):
        _, draft, _ = weigh(english, wrote=arabic)
        assert [o.feasibility for o in draft.options] == ["feasible", "feasible"]
        assert draft.decision.preferred is None
    changed: dict[str, Any] = {"overrides": {"a2": "900000"}}
    prefers(weigh(right, wrote=arabic, **changed)[1], names[0][0], FITS)
    undecided(*weigh(wrong, wrote=arabic, **changed)[1:])


def test_a_dropped_or_added_amount_is_not_matched_by_order() -> None:
    """The amount stands twice in Arabic and once in the English: whose it is is not known."""

    arabic = f"{SWAP_AR} مستودع طنطا: 590,000 يورو."
    _, draft, brief = weigh(FAITHFUL, wrote=arabic)
    undecided(draft, brief)


def test_amounts_without_a_currency() -> None:
    """They are not read as costs, in either language, so they decide nothing."""

    for english in (FAITHFUL, SWAPPED):
        _, draft, _ = weigh(english.replace("EUR ", ""), wrote=SWAP_AR.replace(" يورو", ""))
        assert draft.decision.preferred is None and draft.calculations == []


@pytest.mark.parametrize("changes", CHANGES[:3])
def test_alternatives_from_the_form(changes: dict[str, str]) -> None:
    """The names in the form were typed by the employee, in either language."""

    plain = "أي مستودع نفتح؟ مستودع أسوان: 590,000 يورو. مستودع القاهرة: 860,000 يورو."
    right = f"Which depot should we open? Aswan depot: EUR {FITS}. Cairo depot: EUR {OVER}."
    wrong = f"Which depot should we open? Cairo depot: EUR {FITS}. Aswan depot: EUR {OVER}."
    first = f"{int(changes.get('a1', '590000')):,}"
    for form in (["Aswan depot", "Cairo depot"], ["مستودع أسوان", "مستودع القاهرة"]):
        more: dict[str, Any] = {"wrote": plain, "alternatives": form, "overrides": changes}
        prefers(weigh(right, **more)[1], form[0], first)
        _, draft, brief = weigh(wrong, **more)
        if form[0] == "Aswan depot":
            undecided(draft, brief)
        else:  # the employee's own words, on both sides
            prefers(draft, form[0], first)


def test_costs_from_the_form_are_not_translated() -> None:
    form: dict[str, Any] = {
        "alternatives": ["مستودع أسوان", "مستودع القاهرة"],
        "assumptions": [
            {"label": "مستودع أسوان", "value": "590000", "unit": "money", "currency": "EUR"},
            {"label": "مستودع القاهرة", "value": "860000", "unit": "money", "currency": "EUR"},
        ],
    }
    for english in ("Which depot should we open?", "Which warehouse do we close?"):
        _, draft, _ = weigh(english, wrote="أي مستودع نفتح؟", **form)
        prefers(draft, "أسوان", FITS)


@FORECAST
def test_plans_named_only_by_their_costs(rows: Any) -> None:
    arabic = "أي مستودع نختار؟ مستودع أسوان: 590,000 يورو. مستودع القاهرة: 860,000 يورو."
    ask = "Which depot should we choose? "
    prefers(weigh(ask + given(["Aswan depot", "Cairo depot"], [FITS, OVER]), *rows,
                  wrote=arabic)[1], "Aswan", FITS)  # fmt: skip
    _, draft, brief = weigh(
        ask + given(["Cairo depot", "Aswan depot"], [FITS, OVER]), *rows, wrote=arabic
    )
    undecided(draft, brief)


@pytest.mark.parametrize("names", [(ASWAN, CAIRO), (FALCON, PALM)])
def test_a_supposed_change_keeps_its_alternative(names: tuple[Pair, ...]) -> None:
    (one, one_ar), (two, _) = names
    english, arabic = both(names, [FITS, OVER])
    arabic += f" ماذا لو زادت تكلفة {one_ar} بنسبة 20%؟"
    _, right, _ = weigh(f"{english} What if the {one} cost increases by 20%?", wrote=arabic)
    assert costs(right) == dict.fromkeys(costs(right), "infeasible")  # 708,000 and 860,000
    _, wrong, brief = weigh(f"{english} What if the {two} cost increases by 20%?", wrote=arabic)
    undecided(wrong, brief)


def test_an_english_question_is_read_as_before() -> None:
    prefers(weigh(FAITHFUL)[1], "Aswan", FITS)
    prefers(weigh(SWAPPED)[1], "Cairo", FITS)


def test_random_owners() -> None:
    """The alternative that is preferred always owns its amount in the employee's own words."""

    pool = [ASWAN, CAIRO, TANTA, FALCON, PALM, OASIS, NATRUN, ARAB, NORTH, SOUTH]
    kinds: dict[str, list[Pair]] = {}
    for pair in pool:
        kinds.setdefault(pair[0].split()[-1], []).append(pair)
    right = asks = 0
    for seed in range(300):
        rng = random.Random(seed)
        group = rng.choice(list(kinds.values()))
        names = tuple(rng.sample(group, rng.randint(2, min(4, len(group)))))
        values = rng.sample(range(300, 640, 7), 1) + rng.sample(range(650, 990, 7), len(names) - 1)
        rng.shuffle(values)
        owners = list(range(len(names)))
        if rng.random() < 0.6:
            rng.shuffle(owners)
        english, arabic = both(names, [f"{v},000" for v in values], tuple(owners))
        _, draft, brief = weigh(english, wrote=arabic)
        best = min(range(len(names)), key=lambda n: values[n])
        if owners == sorted(owners):
            prefers(draft, names[best][0], f"{values[best]},000")
            right += 1
        else:
            undecided(draft, brief)
            asks += 1
    assert right > 80 and asks > 80


PLACES: list[Pair] = [
    ("Cairo", "القاهرة"), ("Tanta", "طنطا"), ("Luxor", "الأقصر"), ("Riyadh", "الرياض"),
    ("Jeddah", "جدة"), ("Dammam", "الدمام"), ("Doha", "الدوحة"), ("Sohag", "سوهاج"),
    ("Minya", "المنيا"), ("Mansoura", "المنصورة"), ("Dubai", "دبي"), ("Muscat", "مسقط"),
]  # fmt: skip


@pytest.mark.parametrize(("one", "two"), list(itertools.combinations(PLACES, 2))[::3])
def test_places_that_change_seats_everywhere(one: Pair, two: Pair) -> None:
    """The names also change places in the question, so only their sound can show it. Where it
    does not, the brief names the option in the employee's own words."""

    pairs = tuple((f"{en} branch", f"فرع {ar}") for en, ar in (one, two))
    english, arabic = both(pairs, [FITS, OVER])
    prefers(weigh(english, wrote=arabic)[1], pairs[0][0], FITS)
    swapped, _ = both((pairs[1], pairs[0]), [FITS, OVER])
    _, draft, brief = weigh(swapped, wrote=arabic)
    if draft.decision.preferred is None:
        undecided(draft, brief)
    else:
        assert f"«{pairs[0][1]}» in your words" in brief["recommendation"]["text"]


def test_a_part_of_another_name_is_not_that_name() -> None:
    """ "جدة" is Jeddah; "الجديدة" beside it is not."""

    pairs = (("New Cairo office", "مكتب القاهرة الجديدة"), ("Jeddah office", "مكتب جدة"))
    english, arabic = both(pairs, [FITS, OVER])
    prefers(weigh(english, wrote=arabic)[1], "New Cairo office", FITS)
    undecided(*weigh(both(pairs, [FITS, OVER], (1, 0))[0], wrote=arabic)[1:])


LETTERS = [
    (("Option A", "الخيار أ"), ("Option B", "الخيار ب")),
    (("Plan 1", "الخطة 1"), ("Plan 2", "الخطة 2")),
    (("the first plan", "الخطة الأولى"), ("the second plan", "الخطة الثانية")),
]


@pytest.mark.parametrize("digits", ["12", "\u0661\u0662"], ids=["Latin digits", "Arabic digits"])
@pytest.mark.parametrize("pairs", LETTERS, ids=lambda p: p[0][0])
def test_options_told_apart_by_a_letter_or_a_number(pairs: tuple[Pair, ...], digits: str) -> None:
    (one, one_ar), (two, two_ar) = pairs
    ask = f"Should we choose {one} or {two}? "
    arabic = f"{asked_ar([one_ar, two_ar], 'نختار')} {given_ar([one_ar, two_ar], [OVER, FITS])}"
    arabic = arabic.replace("خطة 1", f"خطة {digits[0]}").replace("خطة 2", f"خطة {digits[1]}")
    prefers(weigh(ask + given([one, two], [OVER, FITS]), wrote=arabic)[1], two, FITS)
    undecided(*weigh(ask + given([two, one], [OVER, FITS]), wrote=arabic)[1:])


def test_an_unrecognised_name_is_shown_in_the_words_of_the_employee() -> None:
    """Nothing shows that "Falcon" is "الصقر", so the English text says both."""

    english, arabic = both((FALCON, PALM), [FITS, OVER])
    text = weigh(english, wrote=arabic)[2]["recommendation"]["text"]
    assert "«مشروع الصقر» in your words" in text
    english, arabic = both((ASWAN, CAIRO), [FITS, OVER])
    assert "in your words" not in weigh(english, wrote=arabic)[2]["recommendation"]["text"]
    assert "in your words" not in weigh(english)[2]["recommendation"]["text"]


def test_a_name_translated_back_to_another_place_is_replaced() -> None:
    english, arabic = both((ASWAN, CAIRO), [FITS, OVER])
    frame, draft, _ = weigh(english, wrote=arabic)
    options = [o.name for o in draft.options]
    good = dict(zip(options, ("فتح مستودع أسوان", "فتح مستودع القاهرة"), strict=True))
    good |= {ASWAN[0]: ASWAN[1], CAIRO[0]: CAIRO[1]}
    assert in_own_words(draft, frame, good) == {}
    wrong = dict(zip(options, ("فتح مستودع القاهرة", "فتح مستودع أسوان"), strict=True))
    for names in (wrong, {}):
        own = in_own_words(draft, frame, names)
        assert "أسوان" in own[options[0]] and "القاهرة" in own[options[1]]


# -- 2. what is needed together ----------------------------------------------------------------------
ASK = "Which Aswan depot plan should we choose? "
COSTS = " Safety plan: EUR 680,000. Drainage plan: EUR 390,000."
ASK_AR = "أي خطة لمستودع أسوان يجب أن نختار؟ "
COSTS_AR = " خطة السلامة: 680,000 يورو. خطة الصرف: 390,000 يورو."
PLAIN = ASK + COSTS.strip()
OR = "Should we choose the safety plan or the drainage plan? "
OR_AR = "هل نختار خطة السلامة أم خطة الصرف؟ "

NEED = ["The project requires", "The company needs", "We need", "The permit demands",
        "Our insurer insists on", "The depot depends on"]  # fmt: skip
MUST = ["We must", "The company has to", "The contractor will", "We are obliged to",
        "The project is required to", "It is necessary to", "It is mandatory to"]  # fmt: skip
ALL_OF = ["both plans", "the two plans", "both", "the two plans together", "both of them",
          "the safety plan and the drainage plan"]  # fmt: skip
EVERY = ["Each plan", "Every plan", "Each of the plans", "Both plans", "The two plans",
         "Each one", "All of them", "Each of these plans"]  # fmt: skip
NEEDED = ["compulsory", "mandatory", "required", "essential", "obligatory", "necessary",
          "indispensable"]  # fmt: skip

TOGETHER = [
    "The project requires the two plans together.",
    "Each plan is compulsory.",
    *(f"{who} {what}." for who in NEED for what in ALL_OF),
    *(f"{who} implement {what}." for who in MUST for what in ALL_OF),
    *(f"{who} {'are' if who in ('Both plans', 'The two plans', 'All of them') else 'is'} {how}."
      for who in EVERY for how in NEEDED),
    "The two plans are mandatory.",
    "Neither plan can be omitted.",
    "We have to implement both plans.",
    "Neither plan is optional.",
    "No plan can be left out.",
    "The project cannot go ahead without the two plans.",
    "The project cannot open without both plans.",
    "One plan alone is not enough.",
    "We cannot do one without the other.",
    "The two plans depend on each other.",
    "The two plans have to be carried out together.",
    "Each plan has to be carried out.",
    "Completion of the two plans is mandatory.",
    "The law obliges us to carry out both plans.",
    "We can't open the depot unless both plans are done.",
    "Each plan is a legal requirement.",
    "Both plans are prerequisites for opening.",
    "The safety plan cannot work without the drainage plan.",
    "The safety plan depends on the drainage plan.",
    "The insurer will not cover us without both plans.",
    "We have no choice but to do both plans.",
    "Doing only one plan is not possible.",
    "It isn't one or the other: we need both.",
]  # fmt: skip


@pytest.mark.parametrize("said", TOGETHER)
def test_whatever_needs_both_there_is_no_choice(said: str) -> None:
    for rows, says in (((), ()), (PLANS, ("Safety plan", "Drainage plan"))):
        _, draft, brief = weigh(ASK + said + COSTS, *rows, says=says)
        assert draft.options == [] and draft.decision.preferred is None, costs(draft)
        assert not worked_out(draft) & {"remaining_budget", "savings", "what_if"}
        assert "needed together" in brief["recommendation"]["text"]
        assert any("options being considered" in m for m in brief["missing"])


# Other ways to say that both are done, or that one is no use without the other. No list holds them
# all, so what is not understood is asked about; it never leaves a preference.
PERHAPS = [
    "We have committed to both plans.",
    "The contract covers the two plans.",
    "The licence hinges on both plans.",
    "We have already signed for both plans.",
    "The licence is only given if both plans are finished.",
    "The city will only issue the permit once both plans are complete.",
    "The board has decided to do both plans.",
    "There is no alternative to doing both plans.",
    "It is best to do both plans.",
    "Both plans are going ahead.",
    "Both plans have been made compulsory by the regulator.",
    "The insurer insists that both plans be done.",
    "The safety plan is useless without the drainage plan.",
    "The safety plan only works alongside the drainage plan.",
    "The safety plan comes first and then the drainage plan.",
    "Skipping either plan would be illegal.",
    "Dropping one plan is not possible.",
    "The scope of the project is both plans.",
    "The tenant has a right to both plans.",
    "The two plans are phases of a single rollout.",
    "The drainage plan builds on the safety plan.",
    "The two plans go live together.",
    "The regulator will fine us if we miss either plan.",
    "You cannot have one plan without the other.",
    "Without both plans we lose the grant.",
    "The safety plan and the drainage plan will be carried out in parallel.",
    "We must not leave either plan undone.",
    "The inspector wants to see both plans completed.",
    "Completing one plan is not sufficient.",
    "Both plans were agreed last year.",
    "Neither plan works without the other.",
    "The project fails unless both plans are done.",
    "The grant pays only when both plans are complete.",
    "We start with the safety plan and continue with the drainage plan.",
    "It is both plans or nothing.",
    "Doing just one plan leaves us in breach.",
    "The two plans are a package.",
    "The safety plan alone will not get us the permit.",
    "Our client will accept nothing less than both plans.",
    "The safety plan is stage one and the drainage plan is stage two.",
    "Both plans appear in our contract with the owner.",
    "The two plans stand or fall together.",
    "The insurer pays only if we complete both plans.",
    "Both plans are what the client paid for.",
    "There is no opening without both plans.",
    "A single plan will not satisfy the inspector.",
    "Both plans are in the work programme.",
    "Our promise to residents was both plans.",
    "Each plan is a step towards opening.",
    "The drainage plan picks up where the safety plan ends.",
    "Both plans are for the same upgrade.",
    "It is not enough to do one plan.",
    "The site stays closed as long as either plan is unfinished.",
    "The tender is for both plans.",
    "The safety plan would be wasted without the drainage plan.",
    "One plan by itself is worth nothing.",
    "We cannot finish the depot with only one plan.",
    "The drainage plan cannot start until the safety plan is finished.",
    "We are doing the safety plan first and the drainage plan second.",
    "Leaving either plan out would stop the opening.",
]
PERHAPS_AR = [
    "نحن بحاجة إلى الخطتين معًا.",
    "لن يكتمل المشروع بدون الخطتين.",
    "التزمنا بتنفيذ الخطتين.",
    "العقد يشمل الخطتين.",
    "الترخيص مشروط بتنفيذ الخطتين.",
    "قررنا تنفيذ الخطتين.",
    "التأمين لا يسري إلا بتنفيذ الخطتين.",
    "لا خيار أمامنا سوى تنفيذ الخطتين.",
    "نعتزم إنجاز الخطتين هذا العام.",
    "خطة السلامة لا معنى لها دون خطة الصرف.",
    "كلاهما لا بد منه.",
    "العمل على الخطتين يبدأ في مايو.",
    "خطة الصرف تعتمد على خطة السلامة.",
    "الخطتان مرحلتان من مشروع واحد.",
    "نحن ماضون في الخطتين.",
    "بدون الخطتين نخسر المنحة.",
    "إنجاز خطة واحدة غير كاف.",
    "المشروع يفشل إذا لم ننفذ الخطتين.",
    "لا يمكن الفصل بين الخطتين.",
    "الخطتان حزمة واحدة.",
    "خطة السلامة وحدها لا تكفي للحصول على الترخيص.",
    "العميل لن يقبل بأقل من الخطتين.",
    "خطة السلامة هي المرحلة الأولى وخطة الصرف هي المرحلة الثانية.",
    "الخطتان مذكورتان في عقدنا مع المالك.",
    "لا يسمح بترك أي منهما.",
    "شركة التأمين تدفع فقط إذا أكملنا الخطتين.",
    "الخطتان مرتبطتان.",
    "الدعم يغطي الخطتين أو لا شيء.",
    "سيتم تنفيذ الخطتين.",
    "المنحة مرتبطة بالخطتين.",
    "الخطتان شرط للقرض.",
    "لا يكفي تنفيذ خطة واحدة.",
    "يجب دفع تكلفة الخطتين من هذه الميزانية.",
    "الخطتان متطلب قانوني.",
    "الخطتان تكمل إحداهما الأخرى.",
    "الخطتان جزء من العقد.",
    "لدينا التزام بتنفيذ الخطتين.",
    "لا يمكن بدء خطة الصرف قبل انتهاء خطة السلامة.",
    "الخطتان تعتمدان على بعضهما.",
    "سندفع تكلفة الخطتين.",
    "العميل طلب تنفيذ الخطتين.",
]


@pytest.mark.parametrize("said", [*PERHAPS, *PERHAPS_AR])
def test_what_may_mean_that_both_are_needed_is_asked_about(said: str) -> None:
    arabic = said in PERHAPS_AR
    english = PLAIN if arabic else ASK + said + COSTS
    typed = ASK_AR + said + COSTS_AR if arabic else ""
    for changes in ({}, {"a1": "600000"}, {"a1": "600000", "a2": "300000"}):
        _, draft, brief = weigh(english, wrote=typed, overrides=changes)
        assert draft.options == [] and draft.decision.preferred is None, costs(draft)
        assert not worked_out(draft) & {"remaining_budget", "savings", "what_if"}
        assert any("options being considered" in m for m in brief["missing"])


# The employee weighs, compares or limits them, or says that only one is taken.
CHOOSING = [
    "We need one of them, not both.",
    "We need only one of the two plans.",
    "The project does not require the two plans.",
    "The project doesn't need both plans.",
    "We do not have to implement both plans.",
    "The company has to choose between the two plans.",
    "Either plan can be left out.",
    "One plan is enough.",
    "There is no need for both plans.",
    "One plan is all we need.",
    "The board wants one of the two plans.",
    "The two plans exclude each other.",
    "There is money for one plan.",
    "We can live with either plan.",
    "We do not have the money for both plans.",
    "The two plans replace each other.",
]
# These describe the plans, or weigh them, and do not say that one may be taken without the other.
# When only the names of the costs show the options, that is asked about. Named options stay beside
# those that are known to leave the choice open.
WEIGHED = [
    "We need to compare the two plans.",
    "The board requires the two plans for review.",
    "We need the two plans compared.",
    "We must decide on the two plans by Friday.",
    "Each plan is optional.",
    "Neither plan is mandatory.",
    "Each plan must be reviewed by the board.",
    "Each plan is required to pass a safety review.",
    "The two plans are being evaluated.",
    "Do we need both plans?",
    "Does the project require the two plans?",
    "Each can be done without the other.",
    "Each plan is needed only if we skip the other.",
    "If we needed both plans, we would ask for more money.",
    "Neither plan is required by law.",
    "The board wants to see both plans before deciding.",
    "The company requires a comparison of the two plans.",
    "Both plans meet the requirements.",
    "Each plan would take three months.",
    "It would be wasteful to do both plans.",
    "The safety plan can be done without the drainage plan.",
    "The safety plan does not depend on the drainage plan.",
    "Funding both plans is out of the question.",
    "The safety plan is faster than the drainage plan.",
    "The two plans do the same job.",
    "Nobody wants both plans.",
    "We could live without both plans.",
    "The difference between the two plans is small.",
    "Both plans remain valid until July.",
    "Both plans would last ten years.",
    "The safety plan is the older of the two plans.",
    "The two plans are not linked.",
    "The two plans give the same result.",
]
# Nor do these, and nothing says that they leave one of two named options free, so they are asked
# about beside named options too (review 8). An answer to that question settles it.
REMARKS = [
    "Each plan is a complete solution.",
    "The two plans were costed by the same contractor.",
    "Both plans look promising.",
    "The contractor prepared both plans.",
    "We received both plans on Monday.",
    "The team is happy with both plans.",
    "Both plans have strong supporters.",
    "The two plans overlap.",
    "We asked for clarification on both plans.",
    "My colleagues disagree about the two plans.",
    "The safety plan is popular with staff, while the drainage plan is popular with customers.",
    "The two plans arrived last week.",
    "Both plans are a good fit.",
    "Both plans are in the annex.",
    "Both plans are on the agenda for Monday.",
    "Each plan has its own manager.",
    "We have some remarks on both plans.",
    "The two plans are the result of a study.",
    "Both plans are within our skills.",
]


@pytest.mark.parametrize("said", CHOOSING)
def test_what_is_only_weighed_stays_a_choice(said: str) -> None:
    _, draft, _ = weigh(ASK + said + COSTS)
    prefers(draft, "Drainage plan", "390,000")


@pytest.mark.parametrize("said", [*WEIGHED, *REMARKS])
def test_what_is_only_weighed_does_not_make_a_choice(said: str) -> None:
    _, draft, brief = weigh(ASK + said + COSTS)
    assert draft.options == [] and draft.decision.preferred is None, costs(draft)
    assert not worked_out(draft) & {"remaining_budget", "savings", "what_if"}
    assert "whether they are alternatives" in brief["recommendation"]["text"]
    # The same words beside named options, or beside options that the form names.
    form: dict[str, Any] = {"alternatives": ["Safety plan", "Drainage plan"]}
    for question, extra in ((OR + said + COSTS, {}), (f"What should we do?{COSTS} {said}", form)):
        named = weigh(question, **extra)[1]
        if said in WEIGHED:
            prefers(named, "rainage plan", "390,000")
            continue
        assert named.options == [] and named.preferred is None and not worked_out(named)
        answered = weigh(f"{question} We need only one of them.", **extra)[1]
        prefers(answered, "rainage plan", "390,000")


@pytest.mark.parametrize("said", ["The project requires the two depots together.",
                                  "Each depot is compulsory.", "The company needs both."])  # fmt: skip
def test_options_from_the_question_or_the_form(said: str) -> None:
    """Named options stay options unless the employee clearly says that they are both needed."""

    _, draft, _ = weigh(FAITHFUL + " " + said)
    assert draft.options == [] and draft.decision.preferred is None
    form: dict[str, Any] = {"alternatives": ["Aswan depot", "Cairo depot"]}
    ask = "What should we do? " + given(["Aswan depot", "Cairo depot"], [FITS, OVER])
    prefers(weigh(ask, **form)[1], "Aswan", FITS)
    assert weigh(f"{ask} {said}", **form)[1].options == []
    prefers(weigh(f"{ask} We need one of them, not both.", **form)[1], "Aswan", FITS)


TOGETHER_AR = [
    "نحتاج إلى كلتا الخطتين معًا.",
    "المشروع يتطلب الخطتين معًا.",
    "يحتاج المشروع إلى الخطتين معًا.",
    "تحتاج الشركة إلى كلتا الخطتين.",
    "يستلزم المشروع تنفيذ الخطتين.",
    "كل خطة إلزامية.",
    "كل خطة منهما ضرورية.",
    "كلتا الخطتين إلزاميتان.",
    "الخطتان ضروريتان.",
    "جميع الخطط مطلوبة.",
    "لا بد من تنفيذ الخطتين.",
    "علينا تنفيذ كلتا الخطتين.",
    "يجب أن ننفذ الخطتين معًا.",
    "يجب تنفيذ خطة السلامة وخطة الصرف معًا.",
    "لا يمكن الاستغناء عن أي خطة.",
    "لا يمكن حذف أي من الخطتين.",
    "لا يمكن افتتاح المستودع بدون الخطتين.",
    "كلتاهما ضرورية.",
    "نحتاج كلتيهما.",
    "خطة السلامة وخطة الصرف مطلوبتان.",
    "لا غنى عن أي منهما.",
    "نحن ملزمون بتنفيذ الخطتين.",
    "من الضروري تنفيذ الخطتين.",
    "من اللازم تنفيذ كلا الخطتين.",
    "نحتاجهما معًا.",
    "نحتاج إليهما معًا.",
    "لا يمكن الاكتفاء بواحدة منهما.",
    "لا يكفي تنفيذ واحدة منهما فقط.",
    "لا تعمل إحداهما دون الأخرى.",
]
CHOOSING_AR = [
    "",
    "نحتاج إلى خطة واحدة فقط.",
    "نحتاج إلى واحدة منهما وليس كلتيهما.",
    "لا نحتاج إلى كلتا الخطتين.",
    "المشروع لا يتطلب الخطتين معًا.",
    "يجب أن نختار بين الخطتين.",
    "أي خطة منهما تكفي.",
    "ليس من الضروري تنفيذ الخطتين.",
    "لا نستطيع تمويل الخطتين معًا.",
    "يكفي تنفيذ واحدة منهما.",
    "لا داعي لتنفيذ الخطتين.",
]
WEIGHED_AR = [
    "نحتاج إلى مقارنة الخطتين.",
    "هل نحتاج إلى الخطتين؟",
    "تستغرق كل خطة ثلاثة أشهر.",
    "تمويل الخطتين غير وارد.",
    "رتب المستشار الخطتين.",
    "خطة السلامة أكثر أمانًا من خطة الصرف.",
    "خطة السلامة أبسط من خطة الصرف.",
    "راجع مهندس الخطتين.",
    "لن ندفع تكلفة الخطتين.",
]
REMARKS_AR = [
    "كل خطة حل كامل.",
    "كلاهما مقبول.",
    "أعد المقاول الخطتين.",
    "استلمنا الخطتين يوم الاثنين.",
    "اطلع المجلس على الخطتين.",
    "المجلس يريد رؤية الخطتين قبل القرار.",
    "أريد توصية بشأن الخطتين.",
    "الموظفون يدعمون الخطتين.",
    "زملائي مختلفون حول الخطتين.",
    "أعد مهندسونا الخطتين.",
    "حصلت الخطتان على عدد الأصوات نفسه.",
    "لست متأكدًا من الخطتين.",
    "لكل من الخطتين عيوب.",
    "الخطتان واقعيتان.",
    "الخطتان على جدول أعمال الاثنين.",
    "الخطتان مشروحتان في الصفحة الرابعة.",
    "الخطتان حل معقول.",
    "اقترح المهندس الخطتين.",
    "كل خطة لها مدير خاص.",
    "الخطتان لديهما الموافقة المبدئية.",
    "الخطتان من إعداد فريقنا.",
    "الخطتان سهلتا التنفيذ.",
    "الخطتان آمنتان وعمليتان.",
    "الخطتان قابلتان للتنفيذ هذا العام.",
    "المدير متحمس للخطتين.",
    "الخطتان عليهما ملاحظات.",
]


@FORECAST
@pytest.mark.parametrize("said", TOGETHER_AR)
def test_a_joint_need_that_the_translation_lost(said: str, rows: Any) -> None:
    says = ("Safety plan", "Drainage plan")
    _, draft, brief = weigh(PLAIN, *rows, wrote=ASK_AR + said + COSTS_AR, says=says)
    assert draft.options == [] and draft.decision.preferred is None, costs(draft)
    assert not worked_out(draft) & {"remaining_budget", "savings", "what_if"}
    assert "needed together" in brief["recommendation"]["text"]
    assert "مطلوبة معًا" in brief["ar"]
    for changes in ({"a1": "600000"}, {"a1": "600000", "a2": "300000"}):
        again = weigh(PLAIN, *rows, wrote=ASK_AR + said + COSTS_AR, overrides=changes)[1]
        assert again.options == [] and again.decision.preferred is None


@pytest.mark.parametrize("said", CHOOSING_AR)
def test_an_arabic_choice_stays_one(said: str) -> None:
    _, draft, _ = weigh(PLAIN, wrote=ASK_AR + said + COSTS_AR)
    prefers(draft, "Drainage plan", "390,000")


@pytest.mark.parametrize("said", [*WEIGHED_AR, *REMARKS_AR])
def test_an_arabic_description_does_not_make_a_choice(said: str) -> None:
    _, draft, brief = weigh(PLAIN, wrote=ASK_AR + said + COSTS_AR)
    assert draft.options == [] and draft.decision.preferred is None, costs(draft)
    assert "بدائل" in brief["ar"]
    named = weigh(OR + COSTS, wrote=OR_AR + said + COSTS_AR)[1]
    if said in WEIGHED_AR:
        prefers(named, "rainage plan", "390,000")
        return
    assert named.options == [] and named.preferred is None and not worked_out(named)
    only_one = f"{OR_AR}{said} نحتاج إلى واحدة منهما فقط.{COSTS_AR}"
    prefers(weigh(OR + COSTS, wrote=only_one)[1], "rainage plan", "390,000")


def test_a_joint_need_that_only_the_translation_has() -> None:
    """The two texts disagree, so nothing is preferred."""

    english = ASK + "We need both plans." + COSTS
    _, draft, _ = weigh(english, wrote=ASK_AR + "نحتاج إلى خطة واحدة." + COSTS_AR)
    assert draft.options == [] and draft.decision.preferred is None


def test_a_word_that_both_options_share_names_neither() -> None:
    """ "مشروع واحد" (one project) is not one of two projects."""

    english = (
        "Which project should we choose? Falcon project: EUR 680,000. Palm project: EUR 390,000."
    )
    asks, given = "أي مشروع نختار؟ ", " مشروع الصقر: 680,000 يورو. مشروع النخيل: 390,000 يورو."
    _, draft, _ = weigh(english, wrote=asks + "المشروعان جزء من مشروع واحد." + given)
    assert draft.options == [] and draft.decision.preferred is None
    prefers(weigh(english, wrote=asks + given)[1], "Palm project", "390,000")


def test_named_options_that_are_needed_together_in_arabic() -> None:
    for said in ("نحتاج إلى المستودعين معًا.", "كلا المستودعين ضروري.", "المشروع يتطلب كليهما."):
        _, draft, _ = weigh(FAITHFUL, wrote=f"{SWAP_AR} {said}")
        assert draft.options == [] and draft.decision.preferred is None, said


def test_the_arabic_is_read_quickly() -> None:
    names = ["خطة السلامة", "خطة الصرف"]
    for text in ("نحتاج إلى " * 400, "كل خطة " * 400, "الخطتين معا " * 400, "§1 " * 900):
        start = time.perf_counter()
        together(text, names)
        weigh(PLAIN, wrote=ASK_AR + text + COSTS_AR)
        assert time.perf_counter() - start < 2.0, text[:20]


@pytest.mark.parametrize("text", ["both plans " * 400, "we need one plan not " * 200,
                                  "the safety plan then " * 200, "one " * 1500,
                                  "no less than both plans or " * 150])  # fmt: skip
def test_a_long_statement_is_read_quickly(text: str) -> None:
    start = time.perf_counter()
    weigh(ASK + text + COSTS)
    assert time.perf_counter() - start < 2.0
