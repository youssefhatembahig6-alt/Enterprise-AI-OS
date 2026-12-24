"""A target is compared only when its line gives ONE amount (review of PR 2, second round).

With verified sales of USD 900,000 in Q1 2025, "USD 1,000,000 to 2,000,000", "USD 1-2 million"
and "USD 1,000,000 +/- 100,000" were each read as the single first amount: the second end, the
shared scale or the tolerance was left unread because only a figure written with its own currency
counted as an amount. Every such line must leave the target open, name the reason and keep the
verified sales, and a line of one amount must still be compared, in both scripts."""

# ruff: noqa: RUF001
from __future__ import annotations

import time

import pytest

from app.consultant import target_amounts
from tests.unit.test_consultant_target_scope import GOOD, compared, passages, read_beside

HEAD = "The net sales target for Q1 2025 is "
ARABIC = "مستهدف صافي المبيعات للربع الأول 2025 هو "


def line(amount: str, tail: str = ".") -> str:
    return f"{HEAD}{amount}{tail}"


# -- not one amount ---------------------------------------------------------------------------

RANGES = [
    # the cases found by the review
    line("USD 1,000,000 to 2,000,000"),
    line("USD 1,000,000\u20132,000,000"),
    line("USD 1,000,000 \u00b1 100,000"),
    line("USD 1\u20132 million"),
    # every dash, and its spacing
    line("USD 1,000,000-2,000,000"),
    line("USD 1,000,000 - 2,000,000"),
    line("USD 1,000,000 \u2013 2,000,000"),
    line("USD 1,000,000\u20142,000,000"),
    line("USD 1,000,000 \u2014 USD 2,000,000"),
    line("USD 1,000,000\u2013USD 2,000,000"),
    line("USD 1 - 2 million"),
    line("USD 1\u20142 million"),
    line("1-2 million USD"),
    line("$1\u20132M"),
    line("$1-2m"),
    line("$1.5\u20132.5 million"),
    # between ... and, from ... to
    line("between USD 1,000,000 and USD 2,000,000"),
    line("between USD 1,000,000 and 2,000,000"),
    line("between USD 1 and 2 million"),
    line("between 1 and 2 million USD"),
    line("between $1m and $2m"),
    line("from USD 1,000,000 to USD 2,000,000"),
    line("from USD 1,000,000 to 2,000,000"),
    line("from USD 1 million to 2 million"),
    line("from 1 to 2 million USD"),
    line("from $1m up to $2m"),
    line("USD 1 million up to 2 million"),
    # shared currency and scales
    line("1,000,000 to 2,000,000 USD"),
    line("1,000,000\u20132,000,000 USD"),
    line("1\u20132 million dollars"),
    line("1 to 2 million US dollars"),
    line("1 to 2 billion USD"),
    line("USD 1 to 2 billion"),
    line("EUR 800 to 900 thousand"),
    line("EUR 800\u2013900k"),
    line("800-900 thousand euros"),
    # tolerances
    line("USD 1,000,000 +/- 100,000"),
    line("USD 1,000,000 +- 100,000"),
    line("USD 1,000,000 plus or minus USD 100,000"),
    line("USD 1,000,000 plus or minus 10%"),
    line("USD 1,000,000 \u00b1 10%"),
    line("USD 1,000,000 \u00b110%"),
    line("USD 1 million \u00b1 5 percent"),
    line("USD 1,000,000, give or take 100,000"),
    line("USD 1,000,000 with a tolerance of 5%"),
    line("USD 1,000,000 with a margin of USD 50,000"),
    line("USD 1,000,000 within 10%"),
    line("USD 1,000,000 within USD 100,000 either way"),
    # alternatives
    line("USD 1,000,000 or USD 1,200,000"),
    line("USD 1,000,000 or 1,200,000"),
    line("either USD 1,000,000 or USD 1,200,000"),
    line("USD 1,000,000 / 1,200,000"),
    line("USD 1,000,000 (base) and USD 1,200,000 (stretch)"),
    line("USD 1,000,000 and USD 1,200,000"),
    # minimum and maximum
    line("at least USD 1,000,000"),
    line("a minimum of USD 1,000,000"),
    line("USD 1,000,000 minimum"),
    line("USD 1,000,000 or more"),
    line("USD 1,000,000 or above"),
    line("USD 1,000,000 and above"),
    line("not less than USD 1,000,000"),
    line("no less than USD 1,000,000"),
    line("more than USD 1,000,000"),
    line("over USD 1,000,000"),
    line("above USD 1,000,000"),
    line("at most USD 1,000,000"),
    line("a maximum of USD 1,000,000"),
    line("USD 1,000,000 maximum"),
    line("up to USD 1,000,000"),
    line("no more than USD 1,000,000"),
    line("less than USD 1,000,000"),
    line("below USD 1,000,000"),
    line("under USD 1,000,000"),
    line("USD 1,000,000 or less"),
    line("USD 1,000,000 or below"),
    line("a floor of USD 1,000,000"),
    line("a ceiling of USD 1,000,000"),
    line("a range of USD 1,000,000 to USD 2,000,000"),
    line("a range from 1 to 2 million USD"),
    # other currencies and scales
    line("EUR 700,000 to 800,000"),
    line("GBP 1\u20132 million"),
    line("SAR 5,000,000 \u00b1 250,000"),
    line("AED 1.2 to 1.8 million"),
    line("\u20ac1\u20132m"),
    line("\u00a31 to 2 million"),
]

# Symbolic inequalities and approximations (Unicode and ASCII, with spacing and position variants)
SYMBOLS = [
    # the cases found by the review
    line("\u2264 USD 1,000,000"),
    line("\u2265 USD 1,000,000"),
    line("< USD 1,000,000"),
    line("> USD 1,000,000"),
    line("\u2248 USD 1,000,000"),
    line("~ USD 1,000,000"),
    # ASCII multi-character and spacing variations
    line("<= USD 1,000,000"),
    line(">= USD 1,000,000"),
    line("<=USD 1,000,000"),
    line(">=USD 1,000,000"),
    line("< = USD 1,000,000"),
    line("> = USD 1,000,000"),
    line("=< USD 1,000,000"),
    line("=> USD 1,000,000"),
    line("~= USD 1,000,000"),
    line("=~ USD 1,000,000"),
    line("!= USD 1,000,000"),
    line("\u2260 USD 1,000,000"),
    # tight spacing, currency symbols, suffix currencies, scales
    line("\u2264USD 1,000,000"),
    line("\u2265USD 1,000,000"),
    line("<USD 1,000,000"),
    line(">USD 1,000,000"),
    line("\u2248USD 1,000,000"),
    line("~USD 1,000,000"),
    line("\u2264$1,000,000"),
    line("\u2265$1m"),
    line("<$1,000,000"),
    line(">$1 million"),
    line("\u2248$1,000,000"),
    line("~$1,000,000"),
    line("<=$1m"),
    line(">=$1,000,000"),
    line("\u2264 1,000,000 USD"),
    line("\u22651,000,000 USD"),
    line("<= 1,000,000 USD"),
    line(">=1,000,000 USD"),
    line("< 1,000,000 USD"),
    line(">1,000,000 USD"),
    line("\u2248 1,000,000 USD"),
    line("~1,000,000 USD"),
    line("~1 million USD"),
    # other Unicode inequality and approximation glyphs
    line("\u2266 USD 1,000,000"),
    line("\u2267 USD 1,000,000"),
    line("\u2a7d USD 1,000,000"),
    line("\u2a7e USD 1,000,000"),
    line("\u226a USD 1,000,000"),
    line("\u226b USD 1,000,000"),
    line("\u2243 USD 1,000,000"),
    line("\u2245 USD 1,000,000"),
    line("\u223c USD 1,000,000"),
    line("\uff5e USD 1,000,000"),
    line("\u301c USD 1,000,000"),
    # operator between currency and figure
    line("USD \u2264 1,000,000"),
    line("USD \u2265 1,000,000"),
    line("USD <= 1,000,000"),
    line("USD >= 1,000,000"),
    line("USD < 1,000,000"),
    line("USD > 1,000,000"),
    line("USD \u2248 1,000,000"),
    line("USD ~ 1,000,000"),
    line("$~1,000,000"),
    line("$\u22651,000,000"),
    # parenthesised, suffix, reversed and label forms
    line("(\u2265 USD 1,000,000)"),
    line("\u2265 (USD 1,000,000)"),
    line("(~USD 1,000,000)"),
    line("~ (USD 1,000,000)"),
    line("USD 1,000,000~"),
    line("USD 1,000,000 (~)"),
    line("USD 1,000,000 (\u2248)"),
    "Net sales target for Q1 2025 \u2265 USD 1,000,000.",
    "Net sales target for Q1 2025 >= USD 1,000,000.",
    "Net sales target for Q1 2025: ~USD 1,000,000.",
    "USD 1,000,000 \u2264 net sales target for Q1 2025.",
    "USD 1,000,000 <= net sales target for Q1 2025.",
    "USD 1,000,000 < net sales target for Q1 2025.",
    "USD 1,000,000 > net sales target for Q1 2025.",
    "> USD 1,000,000 is the net sales target for Q1 2025.",
    # Arabic with symbols
    ARABIC + "\u2264 USD 1,000,000.",
    ARABIC + "\u2265 USD 1,000,000.",
    ARABIC + "<= USD 1,000,000.",
    ARABIC + ">= USD 1,000,000.",
    ARABIC + "< USD 1,000,000.",
    ARABIC + "> USD 1,000,000.",
    ARABIC + "\u2248 USD 1,000,000.",
    ARABIC + "~ USD 1,000,000.",
    ARABIC + "USD 1,000,000 \u2265.",
    ARABIC + "USD \u2248 1,000,000.",
    ARABIC + "\u2264 USD ١٬٠٠٠٬٠٠٠.",
    ARABIC + "\u2248 USD ١٬٠٠٠٬٠٠٠.",
    line("> total USD 1,000,000"),
    line("< an amount of USD 1,000,000"),
    line("\u2264 EUR 1,000,000"),
    line("\u2265 \u20ac1m"),
    line("< \u00a31,000,000"),
    line("\u2248 SAR 5,000,000"),
]

ARABIC_RANGES = [
    ARABIC + "من 1,000,000 إلى 2,000,000 دولار.",
    ARABIC + "من 1 إلى 2 مليون دولار.",
    ARABIC + "بين 1,000,000 و2,000,000 دولار.",
    ARABIC + "بين 1 و2 مليون دولار.",
    ARABIC + "بين USD 1,000,000 و USD 2,000,000.",
    ARABIC + "1-2 مليون دولار.",
    ARABIC + "1\u20132 مليون دولار.",
    ARABIC + "1,000,000\u20132,000,000 دولار.",
    ARABIC + "USD 1,000,000 ± 100,000.",
    ARABIC + "USD 1,000,000 زائد أو ناقص 100,000.",
    ARABIC + "1,000,000 دولار بهامش 10%.",
    ARABIC + "1,000,000 دولار أو 1,200,000 دولار.",
    ARABIC + "على الأقل 1,000,000 دولار.",
    ARABIC + "حد أدنى 1,000,000 دولار.",
    ARABIC + "الحد الأدنى 1,000,000 دولار.",
    ARABIC + "حد أقصى 1,000,000 دولار.",
    ARABIC + "لا يقل عن 1,000,000 دولار.",
    ARABIC + "لا يزيد عن 1,000,000 دولار.",
    ARABIC + "أكثر من 1,000,000 دولار.",
    ARABIC + "أقل من 1,000,000 دولار.",
    # Arabic digits
    ARABIC + "من ١٬٠٠٠٬٠٠٠ إلى ٢٬٠٠٠٬٠٠٠ دولار.",
    ARABIC + "بين ١ و٢ مليون دولار.",
    ARABIC + "١–٢ مليون دولار.",
    ARABIC + "USD ١٬٠٠٠٬٠٠٠ ± ١٠٠٬٠٠٠.",
    ARABIC + "مليون إلى مليونين دولار.",
]


@pytest.mark.parametrize("text", RANGES + SYMBOLS + ARABIC_RANGES)
def test_a_line_that_is_not_one_amount_is_not_compared(text: str) -> None:
    draft, read = read_beside(passages(text))
    assert "target" in read.gaps, text
    assert not draft.calculations and not read.leads, text


# A line whose currency is only an Arabic word is not even retrieved as a target line, so only
# the lines with a currency code can show the reason.
WITH_CODE = [a for a in ARABIC_RANGES if "USD" in a]


@pytest.mark.parametrize("text", RANGES[:12] + SYMBOLS + WITH_CODE)
def test_the_reason_is_given_and_nothing_of_the_target_is_calculated(text: str) -> None:
    _, read = read_beside(passages(text))
    assert read.target is not None, text
    english, arabic = read.target[0]
    assert "actual sales are not compared with a target" in english
    assert "a range, a limit, a tolerance or more than one amount" in english
    assert "لا تُقارن المبيعات الفعلية بمستهدف" in arabic
    for number in ("1,000,000", "2,000,000", "1 million", "USD 1"):
        assert number not in english.replace("USD 1,000,000 to", "")  # no endpoint is adopted


@pytest.mark.parametrize("sold", ["900000", "1000000", "1500000", "2500000"])
def test_no_end_of_a_range_is_adopted_whatever_the_sales(sold: str) -> None:
    draft, read = read_beside(passages(line("USD 1\u20132 million")), sold=sold)
    assert "target" in read.gaps and not draft.calculations and not read.leads


def test_the_target_is_open_when_a_range_stands_beside_a_clear_amount() -> None:
    """Two lines for one period, one of them a range: there is no one target."""

    items = passages(GOOD + "\n" + line("USD 1\u20132 million"))
    assert not compared(items)


@pytest.mark.parametrize(
    "other",
    [
        line("\u2265 USD 1,000,000"),
        line("USD \u2265 1,000,000"),
        line("\u2248 USD 1,000,000"),
        line("<= USD 1,000,000"),
    ],
)
def test_the_target_is_open_when_a_symbolic_limit_stands_beside_a_clear_amount(other: str) -> None:
    assert not compared(passages(GOOD + "\n" + other))


def test_unrelated_tilde_in_path_does_not_reject_single_amount() -> None:
    assert target_amounts.single(
        "The net sales target for Q1 2025 is USD 1,000,000 (https://example.com/~sales)."
    )
    assert target_amounts.single(
        "The net sales target for Q1 2025 is USD 1,000,000 (see ~/targets)."
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Nested-repetition backtracking traps on long formatted text must stay strictly linear
        ("> " + "*" * 4_000 + " The net sales target for Q1 2025 is USD 1,000,000.", True),
        ("> " + '* _ ` ( " ' * 1_000 + "The net sales target for Q1 2025 is USD 1,000,000.", True),
        ("The net sales target for Q1 2025 is > " + "*" * 4_000 + " USD 1,000,000.", False),
        (
            "The net sales target for Q1 2025 is > " + "the total net " * 1_000 + "USD 1,000,000.",
            False,
        ),
        ("The net sales target for Q1 2025 -> " + "*" * 4_000 + " USD 1,000,000.", True),
        ("+" + " " * 4_000 + "The net sales target for Q1 2025 is USD 1,000,000.", True),
    ],
)
def test_long_formatted_inputs_stay_bounded_and_fast(text: str, expected: bool) -> None:
    started = time.perf_counter()
    assert target_amounts.single(text) is expected
    assert time.perf_counter() - started < 0.5


# -- one amount -------------------------------------------------------------------------------

EXACT = [
    GOOD,
    line("USD 1,000,000"),
    line("USD 1,000,000.00"),
    line("$1,000,000"),
    line("$1m"),
    line("USD 1 million"),
    line("USD 1M"),
    line("USD 1000000"),
    line("1,000,000 USD"),
    line("1 million USD"),
    line("1,000,000 US dollars"),
    line("USD 1,000,000", " for the quarter."),
    line("USD 1,000,000", " for all regions."),
    line("USD 1,000,000", " (approved by the board)."),
    "Net sales target, Q1 2025: USD 1,000,000.",
    "For Q1 2025 (1 January to 31 March 2025) the net sales target is USD 1,000,000.",
    "For the first quarter of 2025 (January\u2013March) the net sales target is USD 1,000,000.",
    "For the period 1 January 2025 - 31 March 2025 the net sales target is USD 1,000,000.",
    "Net sales target, January to March 2025: USD 1,000,000.",
    "The net sales target for Jan\u2013Mar 2025 is USD 1,000,000.",
    "The 2025 Q1 net sales target is USD 1,000,000.",
    # ordinary exact targets with unrelated punctuation
    "The net sales target for Q1 2025 = USD 1,000,000.",
    "The net sales target for Q1 2025 is = USD 1,000,000.",
    'The net sales target for Q1 2025 is "USD 1,000,000".',
    "The net sales target for Q1 2025 is \u00abUSD 1,000,000\u00bb.",
    "The net sales target for Q1 2025 is (USD 1,000,000).",
    "The net sales target for Q1 2025 is **USD 1,000,000**.",
    "> The net sales target for Q1 2025 is USD 1,000,000.",
    "- The net sales target for Q1 2025 is USD 1,000,000.",
    "The net sales target for Q1 2025 is USD 1,000,000!",
    "Net sales target for Q1 2025 -> USD 1,000,000.",
    "Net sales target for Q1 2025 --> USD 1,000,000.",
    "Sales > The net sales target for Q1 2025 is USD 1,000,000.",
    "The net sales target for Q1 2025 is <b>USD 1,000,000</b>.",
    "The net sales target for Q1 2025 is USD 1,000,000 (<approved>).",
    ARABIC + "USD 1,000,000.",
]


@pytest.mark.parametrize("text", EXACT)
def test_a_line_of_one_amount_is_still_compared(text: str) -> None:
    assert compared(passages(text)), text


def test_an_unrelated_number_in_another_sentence_leaves_the_target_compared() -> None:
    text = (
        f"{GOOD}\nThe sales team has 12 people and 3 offices.\n"
        "Version 2 of this policy was issued on 4 January 2025.\n"
        "Net sales grew 8% in 2024.\n"
        "Contact us on 0100 555 0123."
    )
    assert compared(passages(text))
