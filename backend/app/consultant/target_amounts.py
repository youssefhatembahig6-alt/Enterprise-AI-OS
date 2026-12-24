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
# Unambiguous tolerance, inequality and approximation symbols (never ordinary prose punctuation).
_UNI_OPS = (
    r"\u2264\u2265\u2266\u2267\u2a7d\u2a7e\u226a\u226b"
    r"\u2248\u2243\u2245\u223c\u224b\uff5e\u301c\u2260"
)
_SIGNS = re.compile(
    rf"\u00b1|\+\s*-|\+\s*/\s*-|-\s*/\s*\+|\u2213|[{_UNI_OPS}]"
    r"|<\s*=|>\s*=|=\s*<|~\s*=|=\s*~|!\s*=|(?<![/\w])~(?!/)|\(\s*[<>]\s*\)"
)
# Angle-bracketed tags, emails or URLs that are markup/references rather than inequality signs.
_ANGLE_REF = re.compile(r"</?[A-Za-z][A-Za-z0-9_.+-]*(?:[@:/][^<>]{0,80}|\s[^<>]{0,40})?>")
# Context-sensitive ASCII operators (<, >, ~, =>) beside the amount, excluding arrows (->, <-).
_WRAP_BEFORE = frozenset("*_`([\"'«")
_FILLER_WORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "total",
        "net",
        "amount",
        "of",
        "value",
        "figure",
        "sum",
        "صافي",
        "إجمالي",
        "اجمالي",
        "مبلغ",
        "قيمة",
        "قيمه",
    }
)
_OP_AFTER = re.compile(r"^[*_`\s)\"'»]*(?:(?<!-)>|<(?!-)|~|=>)|^\s*\(\s*(?:[<>~]|=>)\s*\)")
# Currency separated from its figure by an inequality or approximation sign ("USD ≤ 1,000,000",
# "$~1,000,000"): never a single target, but recognized so the brief states why it was not compared.
_GAP_OP = re.compile(
    r"(?P<c>(?:USD|EUR|GBP|EGP|SAR|AED|KWD|QAR)\b|[$€£])\s*"
    rf"(?:[<>!~]\s*=|=\s*[<>~]|(?<!-)[<>]|[{_UNI_OPS}~])\s*(?=\d)",
    re.I,
)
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


def _op_before(before: str) -> bool:
    """Whether ``before`` ends with an ASCII inequality/approximation operator (<, >, ~, =>)
    followed only by formatting punctuation or plain filler words, excluding arrows (->).

    Scans strictly backward in a single linear pass so formatted text can never trigger regex
    backtracking.
    """

    i = len(before)
    while True:
        while i > 0 and (before[i - 1].isspace() or before[i - 1] in _WRAP_BEFORE):
            i -= 1
        j = i
        while j > 0 and before[j - 1].isalnum():
            j -= 1
        if j == i or before[j:i].lower() not in _FILLER_WORDS:
            break
        i = j
    if i == 0:
        return False
    ch = before[i - 1]
    if ch == "~":
        return True
    if ch in "<>":
        return not (i >= 2 and before[i - 2] == "-")
    return False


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
    before = _ANGLE_REF.sub("", text[:start])
    after = _ANGLE_REF.sub("", text[end:])
    if _op_before(before) or _OP_AFTER.search(after):
        return False
    if _JOINED.match(text[end:]) or _JOINS.search(text[:start]):
        return False
    rest = plain(f"{text[:start]} {text[end:]}")
    return not dates.digits_left(rest)


def strip_currency_ops(text: str) -> str:
    """Remove an inequality or approximation operator placed between a currency and its figure.

    Used only after ``single`` has already rejected the line, so the line can still be identified
    as a non-comparable target for its period rather than silently ignored.
    """

    return _GAP_OP.sub(r"\g<c> ", text)


__all__ = ["single", "strip_currency_ops"]
