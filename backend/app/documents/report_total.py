"""The sales total that a report states for its own period (plan PR 7, DOC-14 and TRP-06).

"Revenue fell by $125,000.00", "revenue was $125,000.00 last year" and "Gulf revenue was
$125,000.00" all hold an amount next to the word revenue, and none of them states the
report's total. So an amount is accepted only from a sentence or table row that is
understood whole:

* what stands before the label, between label and amount, and after the amount is of a known
  form. Words that are not known leave the amount uncertain;
* every period the sentence, the table column or the heading above names is the report's own;
* the sign is kept: "-$5", "$-5" and an accounting "($5)" are negative, and stay as written;
* a scaled or rounded figure ("$119.4 million") is never the exact total, but one that
  contradicts it leaves no total.

``total`` returns the one total that is certain, or None: then the question goes to the
ordinary answer. ``misread`` is the same knowledge for a sentence that a model wrote.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

from app.documents import checked, editions, financial_math
from app.documents.checked import AMOUNT, Money, Source, Span
from app.reporting.contracts import Period
from app.reporting.router import _MONTH_RE, _MONTHS, extract_periods

LABEL = (
    r"(?:(?:total|overall|net|gross|fulfilled)\s+){0,3}(?:sales|revenues?|turnover)(?:\s+total)?"
)
_LABEL = re.compile(rf"\b{LABEL}\b", re.I)


@dataclass(frozen=True, slots=True)
class Total:
    label: str
    amount: str  # as written, with its sign or brackets
    span: Span
    value: Money


# -- periods --------------------------------------------------------------------------------

OWN = "\u00a7"  # stands for a mention of the report's own period
_ORDINAL = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3}
_ORDINAL |= {"fourth": 4, "4th": 4, "last": 0}
_QUARTER = r"(?:q[1-4]|(?:first|second|third|fourth|1st|2nd|3rd|4th)\s+quarter)"
_MONTH = rf"(?:{_MONTH_RE})"
_YEAR = r"(?:\s*,?\s*(?:of\s+)?20\d\d)"
_MENTION = re.compile(
    rf"\b(?:the\s+)?(?:{editions.DAY}\s*(?:to|through|until|\u2013|-)\s*{editions.DAY}"
    rf"|{_QUARTER}{_YEAR}?"
    rf"|20\d\d\s*-?\s*q[1-4]"
    rf"|{_MONTH}(?:\s*(?:to|through|\u2013|-)\s*{_MONTH})?{_YEAR}?(?!\s*\d)"
    r"|(?:this\s+|current\s+|whole\s+|full\s+|entire\s+|reporting\s+)*(?:quarter|month|year|period)"
    r"|20\d\d)\b",
    re.I,
)
# Left over beside the report's own period, these words speak of another one.
_ANOTHER = re.compile(
    r"\b(?:last|previous|prior|preceding|earlier|former|past|next|following|coming|same|ago|"
    r"to[- ]date|ytd|so far|half|h[12]|cumulative\w*|annuali[sz]ed|run[- ]rate|trailing|rolling|"
    r"since|until|fy|fiscal|week|day|daily|weekly|monthly|quarterly|yearly|annual|"
    rf"quarter|month|year|q[1-4]|20\d\d|{_MONTH_RE})\b",
    re.I,
)


def _grain(period: Period) -> str:
    days = (period.end - period.start).days
    return period.kind if period.kind in ("quarter", "month") else "year" if days > 360 else ""


def _is_own(mention: str, dated: Period | None) -> bool:
    """Whether the words name the period that the report is about."""

    said = " ".join(mention.lower().split()).removeprefix("the ")
    if noun := re.fullmatch(r"(?:(?:this|current|whole|full|entire|reporting) )*(\w+)", said):
        if noun[1] == "period":
            return True
        if noun[1] in ("quarter", "month", "year"):
            return dated is not None and _grain(dated) == noun[1]
    if dated is None:
        return False
    whole = (dated.start, dated.end)
    if re.fullmatch(r"20\d\d", said):
        return _grain(dated) == "year" and dated.start.year == dated.end.year == int(said)
    days = [editions.day(d) for d in re.findall(editions.DAY, mention, re.I)]
    if len(days) == 2:
        return (days[0], days[1]) == whole
    if re.search(r"20\d\d", said):
        found = extract_periods(re.sub(r"(20\d\d)\s*-?\s*(q[1-4])", r"\2 \1", said))
        return len(found) == 1 and (found[0].start, found[0].end) == whole
    if _grain(dated) == "quarter":
        word = re.match(r"q([1-4])|(\w+) quarter", said)
        number = (int(word[1]) if word[1] else _ORDINAL.get(word[2], 0)) if word else 0
        return number == (dated.start.month + 2) // 3
    return _grain(dated) == "month" and _MONTHS.get(said) == dated.start.month


def _marked(text: str, dated: Period | None) -> tuple[str, bool]:
    """(the text with each mention of the report's own period as OWN, whether it also speaks
    of another period)."""

    out = _MENTION.sub(lambda m: OWN if _is_own(m.group(0), dated) else m.group(0), text)
    return out, bool(_ANOTHER.search(out))


# -- sentences ------------------------------------------------------------------------------

_CURRENCY = r"(?:us\s?\$|[$€£₹]|usd|eur|gbp|egp|aed|sar|qar|kwd|dollars?)"
# What may stand before the label, in any order, with the company's own name.
_LEAD = checked.words(
    f"""
    {OWN} a achieved closed company completed delivered during ended finished for generated group
    had in made of our over posted recorded report reported reports s showed shows stated states
    that the this we with its business
    """
)
_CHANGED = r"(?:rose|grew|increased|climbed|fell|decreased|declined|dropped|went\s+(?:up|down))"
_BETWEEN = re.compile(
    rf"\s*(?:figures?\s*)?(?:\(\s*(?:{_CURRENCY}|{OWN})\s*\)\s*)?"
    rf"(?:,?\s*(?:(?:for|in|during|over|of)\s+)?{OWN}\s*,?\s*)?"
    r"(?:was|were|is|are|of|reached|totall?ed|equall?ed|came\s+(?:to|in\s+at)|amounted\s+to|"
    rf"stood\s+at|[:=\u2014]|{_CHANGED}(?:\s+by)?(?:\s+[\d.]+\s?%)?\s+to)"
    rf"\s*(?:{OWN}\s*:\s*)?(?:a\s+total\s+of\s+)?\(?\s*",
    re.I,
)
_AFTER = re.compile(
    rf"\s*\)?(?:\s*\(\s*(?:{_CURRENCY}|{OWN})\s*\))?"
    rf"(?:\s*,?\s*(?:in|for|during|over)\s+{OWN})?"
    r"(?:\s*,?\s*(?:from|across|on|over)\s+[\d,]+\s+(?:\w+\s+){0,2}?"
    r"(?:orders?|invoices?|transactions?|deals?|sales))?"
    r"(?:\s+(?:in\s+total|overall))?\s*",
    re.I,
)
# The sentence goes on about something else.
_GOES_ON = re.compile(
    r"[,;(\u2014\u2013-]|(?:compared|versus|vs\.?|against|up|down|but|while|whereas|which|and|"
    rf"after|reaching|representing)\b|from\s+(?:{AMOUNT.pattern})",
    re.I,
)
_COMPARED = re.compile(
    r"\b(?:compared|versus|vs|against|than|from|over|on|to|up|down|above|below|after|since|"
    r"higher|lower|increase|decrease|growth|grew|rose|fell|of the)\b",
    re.I,
)
# The amount just given is not the plain total after all.
_TAKEN_BACK = re.compile(
    r"\brespectively\b|\b(?:excluding|except|without|before)\b(?!\s+(?:tax|vat|sales tax)\b)|"
    r"\b(?:restated|pro[- ]?forma|provisional|preliminary|unaudited|estimated?|approximate\w*|"
    r"rounded|on average)\b|"
    r"^\W*(?:which\s+(?:is|was)\s+)?(?:the|our|a|an|its|this)\s+(?:\w+\s+){0,3}"
    r"(?:target|forecast|budget|goal|plan|projection)\b",
    re.I,
)
# An amount that is plainly something else, so that it says nothing against the total: a
# change, a goal, a part of the sales or another measure.
_ELSE = re.compile(
    r"\b(?:rose|grew|increas\w*|climb\w*|fell|decreas\w*|declin\w*|dropp?\w*|up|down|growth|"
    r"chang\w*|gain\w*|loss\w*|lost|short\w*|below|above|miss\w*|exceed\w*|target\w*|forecast\w*|"
    r"budget\w*|plan\w*|goals?|expect\w*|project\w*|per|average|tax|refund\w*|return\w*|"
    r"discount\w*|commission\w*|excluding|region\w*|channel\w*|branch\w*|stores?|online|segment\w*|"
    r"categor\w*|products?|customers?|services?)\b"
    r"|\b(?:in|from|by|for|at|across|through|via)\s+(?:the\s+)?(?-i:[A-Z])\w+",
    re.I,
)
# Above the amount: a section about another period, a part of the sales or a plan.
_SECTION = re.compile(
    r"\b(?:prior|previous|preceding|histor\w+|comparative|comparison|targets?|budget\w*|"
    r"forecast\w*|outlook|projection\w*|plan(?:ned)?|scenario\w*|example\w*|sample|by|region\w*|"
    r"countr\w+|branch\w*|channels?|segments?|products?|customers?|categor\w+|"
    r"emea|gulf|europe|africa)\b",
    re.I,
)
# "Amounts in thousands of USD", "(USD '000)": then no amount below is what it looks like.
_IN_SCALE = re.compile(
    r"\bin\s+(?:\w+\s+){0,2}?(?:thousands|millions|billions)\b|"
    rf"{_CURRENCY}\s*(?:in\s+)?['\u2019]?(?:000s?\b|thousands?\b|millions?\b|mn\b|m\b)(?!\s*\d)|"
    r"\(\s*['\u2019]000s?\s*\)",
    re.I,
)
_ABBREVIATION = re.compile(
    r"(?:\b(?:[A-Za-z]|vs|no|inc|ltd|co|corp|approx|dept|est|e\.g|i\.e))$", re.I
)
_NEW_LINE = re.compile(r"\s*(?:[-*\u2022>]\s|\d+[.)]\s|#|[^\W\d_][^:|]{0,40}:\s)")
NEAR = 80
UNREADABLE: Money = (Decimal("NaN"), "")
MAX_SENTENCE = 2000
WRAPPED = 60  # a line at least this long may go on in the next one
MAX_QUOTE = 400


def _sentences(text: str) -> Iterator[tuple[int, int]]:
    """The sentences and "label: value" lines outside tables. A line that the page only
    wrapped goes on in the next one, whose words belong to the same sentence."""

    begin = end = offset = 0
    last = ""  # the line before, while a sentence may still go on
    for line in [*text.splitlines(keepends=True), ""]:
        start, offset = offset, offset + len(line)
        bare = line.strip()
        if (
            last
            and bare
            and "|" not in line
            and not _NEW_LINE.match(line)
            and not last.startswith("#")
            and (
                (not re.search(r"[.!?;]$", last) and (bare[0].islower() or bare[0] in "($€£-"))
                or last.endswith(",")
                or len(last) >= WRAPPED
            )
        ):
            end, last = offset, bare
            continue
        if end > begin:
            yield from _split(text, begin, end)
        last = bare if "|" not in line else ""
        begin, end = (start, offset) if last else (offset, offset)


def _split(text: str, begin: int, end: int) -> Iterator[tuple[int, int]]:
    start = begin
    for stop in re.finditer(r"[.!?][\"'\u201d)*]*\s+(?=[\"'\u201c(*]*[A-Z\d$€£])", text[begin:end]):
        if not _ABBREVIATION.search(
            text[max(start, begin + stop.start() - 12) : begin + stop.start()]
        ):
            yield start, begin + stop.end()
            start = begin + stop.end()
    yield start, end


class _Sections:
    """For every line, whether the headings above it speak of the report's own period and of
    all its sales: "## Prior year" and "Revenue by region" do not."""

    def __init__(self, text: str, dated: Period | None) -> None:
        self.starts: list[int] = []
        self.fine: list[bool] = []
        above: list[tuple[int, bool]] = []  # the Markdown headings around this line
        label = True  # a short line of its own ("Prior year:") over the lines after it
        offset = 0
        for line in text.splitlines(keepends=True):
            self.starts.append(offset)
            self.fine.append(label and all(fine for _, fine in above))
            offset += len(line)
            bare = line.replace("**", "").strip()
            if not bare or "|" in bare:
                continue
            hashes = len(bare) - len(bare.lstrip("#"))
            short = len(bare) < WRAPPED
            if hashes:
                above = [(level, fine) for level, fine in above if level < hashes]
                above.append((hashes, hashes == 1 or self._own(bare, dated)))
                label = True
            elif short and not re.search(r"[.!?,;]$", bare) and not AMOUNT.search(bare):
                label = self._own(bare, dated)
            elif not (short and AMOUNT.search(bare)):
                label = True

    @staticmethod
    def _own(heading: str, dated: Period | None) -> bool:
        said, another = _marked(heading, dated)
        return not another and not _SECTION.search(said)

    def own(self, position: int) -> bool:
        return self.fine[bisect_right(self.starts, position) - 1] if self.starts else True


@dataclass(frozen=True, slots=True)
class _Found:
    total: Total
    certain: bool


def _amount_at(text: str, found: re.Match[str]) -> tuple[str, Money] | None:
    amount = checked.written(text, found.start(), found.end())
    try:
        return " ".join(amount.split()), checked.money(amount)
    except financial_math.NotWorked:
        return None


def _rounded(amount: str) -> bool:
    """ "$119.4 million", and "$119" that lost its unit: not an exact total."""

    digits = re.sub(r"\D", "", amount)
    scaled = re.search(r"\d\s?(?:[KkMmBb]|(?i:thousand|million|billion|trillion|mn|bn))\b", amount)
    return bool(scaled) or not ("." in amount or "," in amount or len(digits) >= 5)


def _in_sentence(
    source: Source,
    start: int,
    end: int,
    dated: Period | None,
    own: frozenset[str],
    sections: _Sections,
) -> Iterator[_Found]:
    raw = source.text[start:end]
    if end - start > MAX_SENTENCE:
        for near in AMOUNT.finditer(raw):  # too long to understand: it may say anything
            if _LABEL.search(raw, max(0, near.start() - NEAR), near.start()):
                span = checked.trimmed(source, start + near.start(), start + near.end())
                yield _Found(Total("sales", "", span, UNREADABLE), False)
                return
        return
    fine = sections.own(start + len(raw) - len(raw.lstrip()))
    text = " ".join(re.sub(r"\*\*|__|`", "", raw).split())
    text = re.sub(r"^(?:[#>*\u2022-]\s*|\d+[.)]\s+)+", "", text)
    for label in _LABEL.finditer(text):
        amount = AMOUNT.search(text, label.end())
        if amount is None:
            return
        read = _amount_at(text, amount)
        between, _ = _marked(text[label.end() : amount.start()], dated)
        after, later = _marked(text[amount.end() :], dated)
        before, elsewhere = _marked(text[: label.start()], dated)
        lead = {w.casefold() for w in re.findall(rf"\w+|{OWN}", before)}
        if elsewhere or not lead <= _LEAD | own or re.search(r"[|]", before):
            continue  # another period, a part of the sales, another measure
        plain = _BETWEEN.fullmatch(between)
        adjacent = not between.strip() and not after.strip(" .")
        end_of = _AFTER.match(after)
        rest = after[end_of.end() :] if end_of else after
        certain = bool(
            read and (plain or adjacent) and _balanced(between, after) and _ends_well(rest) and fine
        )
        said_else = _ELSE.search(between) or _ELSE.search(rest) or later or _ANOTHER.search(between)
        if not certain and (said_else or not fine):
            continue
        yield _Found(
            Total(
                " ".join(label.group(0).split()).casefold(),
                read[0] if read else amount.group(0),
                _quote(source, start, end, label.group(0), amount.group(0)),
                read[1] if read else UNREADABLE,
            ),
            certain,
        )


def _balanced(between: str, after: str) -> bool:
    return between.rstrip().endswith("(") == after.lstrip().startswith(")")


def _ends_well(rest: str) -> bool:
    """Whether what follows the amount leaves it the report's total: nothing, or a clause
    that goes on about something else and compares any other period it names."""

    if not rest.strip(" .!?\"'\u201d)"):
        return True
    if not _GOES_ON.match(rest) or _TAKEN_BACK.search(rest):
        return False
    if re.match(rf"\s*(?:,|and\b|&)\s*(?:and\s+)?(?:{AMOUNT.pattern})", rest):
        return False  # a list of amounts: which one is this period's?
    plain = re.sub(r"(?<=\d),(?=\d)", "", rest)
    clauses = re.split(r"[,;()\u2014]|\b(?:but|while|whereas|and)\b", plain)
    for clause in clauses:
        other = _ANOTHER.search(clause)
        if other and not _COMPARED.search(clause[: other.start()]):
            return False
    return True


def _quote(source: Source, start: int, end: int, label: str, amount: str) -> Span:
    whole = checked.trimmed(source, start, end)
    if whole.end - whole.start <= MAX_QUOTE:
        return whole
    words = r"[\s*]+".join(re.escape(w) for w in label.split())
    near = re.search(rf"{words}.{{0,300}}?{re.escape(amount)}\)?", source.text[start:end], re.S)
    return checked.trimmed(source, start + near.start(), start + near.end()) if near else whole


# -- tables ---------------------------------------------------------------------------------

_COLUMN = checked.words(
    f"""
    {OWN} actual actuals amount amounts figure figures net result results revenue sales total
    turnover usd eur gbp egp aed sar value values
    """
)
_ROW_LABEL = re.compile(
    rf"(?:{OWN}\s+)?(?P<label>{LABEL})(?:\s*[,(]?\s*(?:(?:for|in)\s+)?(?:{OWN}|{_CURRENCY})\)?)?:?",
    re.I,
)


def _cells(line: str) -> list[str]:
    return [" ".join(c.replace("**", "").split()) for c in line.strip().strip("|").split("|")]


def _in_tables(source: Source, dated: Period | None, sections: _Sections) -> Iterator[_Found]:
    offset = 0
    header: list[str] | None = None
    for line in source.text.splitlines(keepends=True):
        start, offset = offset, offset + len(line)
        if "|" not in line:
            header = None
            continue
        cells = _cells(line)
        first = header is None
        header = cells if header is None else header
        label = _ROW_LABEL.fullmatch(_marked(cells[0], dated)[0])
        amounts = {
            i: read
            for i, cell in enumerate(cells[1:], 1)
            if (hit := AMOUNT.fullmatch(cell) or AMOUNT.fullmatch(cell.strip("() ")))
            and (cell == hit.group(0) or re.fullmatch(r"\(.*\)", cell))
            and (read := _cell_amount(cell))
        }
        if label is None or not amounts:
            continue
        heads = {} if first else {i: header[i] if i < len(header) else "" for i in amounts}
        own = [i for i, h in heads.items() if _own_column(h, dated)]
        if first and len(amounts) == 1:
            own = list(amounts)
        if not own and all(_other_column(h, dated) for h in heads.values()) and heads:
            continue  # last year's column, the target, the change
        if not sections.own(start):
            continue
        chosen = own[0] if own else next(iter(amounts))
        yield _Found(
            Total(
                label["label"].casefold(),
                amounts[chosen][0],
                checked.trimmed(source, start, offset),
                amounts[chosen][1],
            ),
            len(own) == 1,
        )


def _cell_amount(cell: str) -> tuple[str, Money] | None:
    try:
        return cell, checked.money(cell)
    except financial_math.NotWorked:
        return None


def _own_column(head: str, dated: Period | None) -> bool:
    said, another = _marked(head, dated)
    words = {w.casefold() for w in re.findall(rf"\w+|{OWN}", said)}
    return not another and words <= _COLUMN


def _other_column(head: str, dated: Period | None) -> bool:
    said, another = _marked(head, dated)
    return another or bool(_ELSE.search(said) or _SECTION.search(said))


# -- the one total --------------------------------------------------------------------------

_QUALIFIED = re.compile(r"\b(net|gross)\s+(?:sales|revenues?|turnover)\b", re.I)


def total(
    source: Source, dated: Period | None, question: str = "", company: str = ""
) -> Total | None:
    """The one sales total the report states for its own period in the measure the question
    names, or None: none is certain, several differ, or one that could not be read stands
    against it."""

    own = frozenset(w.casefold() for w in re.findall(r"\w+", company))
    sections = _Sections(source.text, dated)
    found = list(_in_tables(source, dated, sections))
    for start, end in _sentences(source.text):
        found += _in_sentence(source, start, end, dated, own, sections)
    scaled = _IN_SCALE.search(source.text)
    if scaled is not None and any(f.total.span.end > scaled.start() for f in found):
        return None
    asked = _QUALIFIED.search(question)
    measure = asked[1].casefold() if asked else None
    other = {"net": "gross", "gross": "net"}.get(measure or "")
    if measure and other:
        # Gross sales are not an answer to a question for net sales.
        found = [f for f in found if other not in f.total.label.split()]
        named = [f for f in found if measure in f.total.label.split()]
        phrase = re.compile(rf"\b{measure}\s+(?:sales|revenues?|turnover)\b", re.I)
        if not any(f.certain for f in named) and phrase.search(source.text):
            return None  # the report has a figure by that name that was not understood
        found = named or found
    certain = [f.total for f in found if f.certain and not _rounded(f.total.amount)]
    if measure is None and len({t.value for t in certain}) > 1:
        # "Total sales" beside "net sales": the plain question is about the total.
        plain = [t for t in certain if not {"net", "gross"} & set(t.label.split())]
        certain = plain or certain
        found = [f for f in found if not {"net", "gross"} & set(f.total.label.split())] or found
        whole = [t for t in certain if {"total", "overall"} & set(t.label.split())]
        certain = whole or certain
        noun = re.search(r"\b(sales|revenue|turnover)\b", question, re.I)
        named_so = [t for t in certain if noun and noun[1].casefold() in t.label]
        if len({t.value for t in certain}) > 1:
            certain = named_so
    if len({t.value for t in certain}) != 1:
        return None
    one = certain[0]
    if any(not f.certain and not _agrees(one, f.total) for f in found) or any(
        _rounded(f.total.amount) and not _agrees(one, f.total) for f in found
    ):
        return None
    best = [t for t in certain if {"total", "overall"} & set(t.label.split())]
    return (best or certain)[0]


def _agrees(one: Total, other: Total) -> bool:
    """The same amount, or a figure that ``one`` rounds to."""

    (value, unit), (said, said_unit) = one.value, other.value
    if said.is_nan() or unit != said_unit:
        return False
    if value == said:
        return True
    if not _rounded(other.amount):
        return False
    digits = re.search(r"\d[\d,]*(?:\.(\d+))?", other.amount)
    places = len(digits[1]) if digits and digits[1] else 0
    shown = Decimal(re.sub(r"[^\d.]", "", digits.group(0))) if digits else Decimal(1)
    scale = abs(said) / shown if shown else Decimal(1)
    return abs(value - said) <= scale * Decimal(1).scaleb(-places) / 2


# -- sentences a model wrote ----------------------------------------------------------------

_MOVED = re.compile(
    r"\b(?:rose|grew|increas\w*|climb\w*|fell|decreas\w*|declin\w*|dropp?\w*|growth|gain\w*|"
    r"up|down|chang\w*|higher|lower)\b(?:\s+(?:by|of|was|is))?\s*\(?$",
    re.I,
)
_CHANGE_SAID = re.compile(
    r"\b(?:rose|grew|increas\w*|climb\w*|fell|decreas\w*|declin\w*|dropp?\w*|up|down|growth|"
    r"chang\w*|gain\w*|higher|lower|more|less)\b",
    re.I,
)
_NEGATIVE_SAID = re.compile(r"\b(?:negative|minus|loss\w*|lost|below zero)\b", re.I)
_ITS_PERIOD = re.compile(
    rf"^\W*(?:(?:in|for|during)\s+)?(?:the\s+)?(?:same\s+\w+\s+)?"
    rf"(?P<when>(?:last|previous|prior)\s+\w+|a\s+year\s+(?:ago|earlier)|{_QUARTER}{_YEAR}?|"
    rf"{_MONTH}{_YEAR}?|20\d\d)",
    re.I,
)


def misread(sentence: str, quote: str) -> str | None:
    """Why a sentence that gives a sales total is not what its quote says: the amount lost
    its minus sign, is a change, or belongs to another period. None when nothing is wrong."""

    said, text = (" ".join(t.replace("**", "").split()) for t in (sentence, quote))
    if _LABEL.search(said) is None:
        return None
    for shown in AMOUNT.finditer(said):
        read = _amount_at(said, shown)
        if read is None:
            continue
        value, unit = read[1]
        places = [
            (found, there[1][0])
            for found in AMOUNT.finditer(text)
            if (there := _amount_at(text, found))
            and (abs(there[1][0]), there[1][1]) == (abs(value), unit)
        ]
        if not places:
            continue  # not in this quote: the other checks decide it
        if all(v != value for _, v in places) and not _NEGATIVE_SAID.search(said):
            return "keep the sign of the amount: it is negative in the source"
        if all(_MOVED.search(text[: f.start()]) for f, _ in places) and not _CHANGE_SAID.search(
            said
        ):
            return "the amount is a change in sales, not the total"
        whens = [_ITS_PERIOD.match(text[f.end() :]) for f, _ in places]
        if all(whens) and not any(
            w and " ".join(w["when"].casefold().split()) in said.casefold() for w in whens
        ):
            return "the amount belongs to another period, which the sentence must name"
    return None
