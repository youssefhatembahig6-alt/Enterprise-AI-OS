"""Whether the line of a sales target gives ONE amount.

``MONEY`` finds a figure only when it is written with its own currency, so in "USD 1,000,000 to
2,000,000", "USD 1-2 million" and "USD 1,000,000 +/- 100,000" the line seemed to hold one amount:
the first. The rest of the expression (the other end, the shared scale, the tolerance) was never
looked at. A line is one amount only when, with its currency and scale written the same way for
every figure (``one_form``), it holds exactly one amount, no number is left once that amount and
the dates are taken out, and no word makes it a limit, a range, a tolerance or an alternative.
This only ever refuses a line; it never reads an amount that ``MONEY`` did not.
"""

from __future__ import annotations

import re

from app.consultant import dates
from app.consultant.amounts import MONEY, one_form
from app.consultant.words import cue, plain

_LIMIT = cue(
    r"at least|at most|minimum|maximum|min|max|up to|upto|no (?:more|less|fewer) than|"
    r"not (?:more|less|fewer|lower|higher) than|more than|less than|fewer than|lower than|"
    r"higher than|greater than|between|ranges?|ranging|interval|bounds?|floor|ceiling|"
    r"caps?|capped|tolerance|margin|leeway|give or take|either way|plus or minus|plus/minus|"
    r"or (?:more|less|above|below|higher|lower|over|under|fewer)|"
    r"and (?:above|below|over|under|up|upwards|more)|upwards of|exceed\w*",
    "علي الاقل", "ادني", "اقصي", "اقل من", "اكثر من", "اعلي من", "فوق", "تحت", "بين", "ما بين",
    "نطاق", "مدي", "تتراوح", "يتراوح", "تراوح", "هامش", "تفاوت", "سماح", "تسامح",
    "لا يقل", "لا تقل", "لا يزيد", "لا تزيد", "لا يتجاوز", "لا تتجاوز", "زائد او ناقص",
    "ناقص", "تقريبا او",
)  # fmt: skip
# The symbols are not words, so no word boundary stands before them.
_SIGNS = re.compile(r"±|\+\s*/?\s*-|-\s*/\s*\+|\u2213")
# "over USD 1,000,000", "USD 1,000,000 or more": said only right beside the amount, as the
# words are also those of "over the quarter" and "under review".
_BEFORE = re.compile(r"\b(?:over|under|above|below|beyond|from|exceeding)\s*$", re.I)
_AFTER = re.compile(r"^\s*(?:and|or|\+|\u002b)\s*$|^\s*\+", re.I)


# Another figure joined to the amount: "USD 0.3-0.6 million", "1 to USD 2 million".
_END = r"(?:[A-Za-z]{3}\s?|[$€£]\s?)?\.?\d"
_JOINED = re.compile(rf"\s*(?:[-\u2013\u2014/]|to\b|and\b|[\u0625\u0627]ل[ىي]|و)\s*{_END}", re.I)
_JOINS = re.compile(
    r"\d(?:\.\d+)?\s?(?:k|m|mn|bn|b|thousand|million|billion)?\s*"
    r"(?:[-\u2013\u2014/]|to\b|and\b|[\u0625\u0627]ل[ىي]|و)\s*(?:[A-Za-z]{3}\s?|[$€£]\s?)?$",
    re.I,
)


def single(line: str) -> bool:
    """Whether ``line`` gives one amount, fully and exactly, as the target."""

    text = one_form(line)
    found = list(MONEY.finditer(text))
    if len(found) != 1:
        return False
    if _LIMIT.search(plain(text)) or _SIGNS.search(text):
        return False
    start, end = found[0].span()
    if _BEFORE.search(text[:start]) or _AFTER.search(text[end : end + 3]):
        return False
    if _JOINED.match(text[end:]) or _JOINS.search(text[:start]):
        return False
    rest = plain(f"{text[:start]} {text[end:]}")
    return not dates.digits_left(rest)


__all__ = ["single"]
