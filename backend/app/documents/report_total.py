"""The sales total that a report states for its own period (plan PR 7, DOC-14 and TRP-06).

"Revenue fell by $125,000.00", "revenue was $125,000.00 last year" and "Gulf revenue was
$125,000.00" all hold an amount next to the word revenue, and none of them states the
report's total. So an amount is accepted only from a sentence or table row that is
understood whole:

* what stands before the label, between label and amount, and after the amount is of a known
  form. Words that are not known leave the amount uncertain: "(forecast)", "(gross)" and
  "(North America only)" say that it is not the plain total, and so may "(see note 3)";
* every period the sentence, the table column or the heading above names is the report's own;
* the sign is kept: "-$5", "$-5" and an accounting "($5)" are negative, and stay as written;
* a scaled or rounded figure ("$119.4 million") is never the exact total, but one that
  contradicts it leaves no total;
* what the report says of its figures as a whole counts too: "these figures are forecasts"
  leaves no total; "figures are preliminary" and "cancelled orders are excluded" speak of the
  company's actual sales, and are repeated with it (``basis``).

``total`` returns the one total that is certain, or None: then the question goes to the
ordinary answer. ``unqualified`` asks the same of a quote alone, before it is compared with
another source, and ``misread`` of a sentence that a model wrote.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass, replace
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
    basis: tuple[Span, ...] = ()  # what the report adds to it, to be repeated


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
    that the this we with its business actual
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
    r"(?:\s*,?\s*(?:from|across|on|over)\s+[\d,]+\s+(?:(?:fulfilled|completed|closed|customer|"
    r"sales)\s+){0,2}(?:orders?|invoices?|transactions?|deals?|sales))?"
    r"(?:\s+(?:in\s+total|overall))?\s*",
    re.I,
)
# What may follow the amount, clause by clause, with the amounts, percentages and periods
# written as single signs. Whatever has none of these forms may qualify the total.
_THEN = re.compile(
    r"\b(?:(?:the\s+)?(?:(?:same|last|previous|prior|preceding|earlier)\s+)+"
    r"(?:quarter|month|year|period)(?:\s+(?:of\s+)?(?:last\s+year|20\d\d))?"
    rf"|{_QUARTER}{_YEAR}?|20\d\d\s*-?\s*q[1-4]|{_MONTH}{_YEAR}?|20\d\d"
    r"|a\s+year\s+(?:ago|earlier|before)"
    r"|(?:year|quarter|month)[- ](?:over|on)[- ](?:year|quarter|month)|yoy|qoq|mom)\b",
    re.I,
)
_CLAUSE = re.compile(r"[,;()\[\]\u2014\u2013|]|\s-\s|\b(?:and|but|while|whereas)\b", re.I)
_OF_GOAL = (
    r"(?:(?:the|a|an|its|our|this)\s+)?(?:(?:combined|quarterly|monthly|annual|yearly|sales|"
    rf"revenue|total|overall|company|original|own|internal|{OWN})\s+){{0,3}}"
    r"(?:targets?|forecasts?|budget|plan|goal|projection|guidance)"
)
_THAN = (
    rf"(?:(?:the\s+)?(?:very\s+)?(?:strong\s+|weak\s+|record\s+)?\u00b1|in\s+\u00b1"
    rf"|\u00a4(?:\s+(?:in|for|during)\s+\u00b1)?|{_OF_GOAL}(?:\s+for\s+{OWN})?(?:\s+of\s+\u00a4)?)"
)
_AGAINST = (
    r"(?:compared\s+(?:with|to)|versus|vs\.?|against|relative\s+to|on|over|from|than|above|below|"
    r"ahead\s+of|behind|short\s+of)"
)
_MOVE = (
    r"(?:up|down|higher|lower|more|less|above|below|(?:an?\s+)?(?:increase|rise|gain|growth|"
    r"improvement|decrease|decline|fall|drop)|rising|growing|falling)"
)
_REACH = r"(?:reaching|achieving|representing|equal\s+to|meeting|beating|exceeding|missing)"
_VALUE = r"(?:\u00a4|\u0394|\d+(?:\.\d+)?\s?%)"
_WHICH = (
    r"(?:(?:which|this|that|it)\s+(?:is|was)\s+|(?:is|was)\s+)?"
    r"(?:(?:slightly|just|well|far|narrowly|marginally|comfortably)\s+)?"
)
_COMPARISON = re.compile(
    rf"{_WHICH}(?!(?:less|more)\b(?!\s+than))(?:"
    rf"{_MOVE}(?:\s+(?:by|of))?(?:\s+{_VALUE})?(?:\s+(?:{_AGAINST}\s+)?{_THAN}){{0,2}}"
    rf"|(?:{_REACH}\s+)?{_VALUE}\s+(?:of|{_MOVE}|{_AGAINST})(?:\s+{_AGAINST})?\s+{_THAN}"
    rf"|{_REACH}\s+{_THAN}(?:\s+by\s+{_VALUE})?"
    rf"|{_VALUE}\s+\u00b1"
    rf"|{_AGAINST}\s+{_THAN}"
    rf"|\u0394(?:\s+(?:{_AGAINST}\s+)?\u00b1)?"
    rf"|(?:\u00b1|{_OF_GOAL})\s*:\s*\u00a4)",
    re.I,
)
# Without a comma, "$5 up on last year" may be the change itself.
_AT_ONCE = re.compile(r"\s*(?:compared|versus|vs\b|against|from\s+\u00a4)", re.I)
_OTHER_MEASURE = re.compile(
    r"(?:with\s+(?!(?:an?\s+)?(?:tax|vat|refunds|returns|discounts))(?:an?\s+)?)?(?:(?:the|our|its)"
    r"\s+)?(?:(?:(?:gross|net|operating)\s+)?(?:profit|margin)|costs?|expenses?|cost\s+of\s+(?:sales|"
    r"goods\s+sold)|orders?|average\s+order\s+value|units(?:\s+sold)?|invoices|customers|refunds|"
    rf"returns|discounts|tax|vat|{LABEL}|{_OF_GOAL})"
    r"\s*(?:was|were|is|are|of|at|reached|totall?ed|came\s+to|stood\s+at|:)"
    rf"\s*(?:{_VALUE}|\d+)(?:\s+(?:in|for)\s+{OWN})?"
    r"|(?:\w+\s+){1,4}(?:rose|grew|increased|climbed|fell|decreased|declined|dropped)(?:\s+by)?"
    rf"\s+{_VALUE}(?:\s+{_AGAINST}\s+{_THAN})?",
    re.I,
)
_SAME = re.compile(
    rf"(?:(?:in|for)\s+)?{OWN}|{_CURRENCY}|actuals?|final|audited|in\s+total|overall|worldwide|"
    r"(?:for\s+)?(?:the\s+)?(?:whole|entire)\s+company|company[- ]wide|"
    r"(?:(?:is|was)\s+)?(?:the\s+)?(?:actual|final|audited)\s+(?:figure|total|result|amount)|"
    r"(?:(?:from|across|on|over|with)\s+)?\d+\s+(?:(?:fulfilled|completed|closed|customer|sales)\s+)?"
    r"(?:orders?|invoices?|transactions?|deals?)",
    re.I,
)
_AGAIN = re.compile(
    rf"[\s,(]*(?:or|i\.e\.|that\s+is)?\s*(?:about|approximately|around|roughly|nearly|almost)?\s*"
    rf"(?P<amount>{AMOUNT.pattern})(?=\s*(?:[),.;]|$))",
    re.I,
)
# Why the total is what it is, or how it ranks: nothing about what it holds.
_REMARK = re.compile(
    rf"{_WHICH}(?:(?:driven|helped|supported|boosted|lifted|led|held\s+back)\s+by\b.*"
    r"|(?:mainly\s+|largely\s+|partly\s+)?(?:due|thanks)\s+to\b.*|because\s+of\b.*"
    r"|(?:(?:the|our|its|a)\s+)?(?:company\s+|new\s+|all[- ]time\s+)?(?:best|strongest|highest|"
    r"largest|biggest|weakest|lowest|record)\b.*"
    rf"|(?:broadly\s+)?in\s+line\s+with\s+(?:expectations|{_OF_GOAL}))",
    re.I,
)
# Words that say what an amount is, or what it holds and leaves out.
_LEFT_OUT = (
    r"(?:tax(?:es)?|vat|discounts?|returns?|refunds?|credits?|rebates?|deductions?|commissions?|"
    r"adjustments?|eliminations?|allowances?)"
)
_MATERIAL = re.compile(
    r"\b(?:forecast\w*|project(?:ed|ions?)|target\w*|budget\w*|plan(?:ned)?|goals?|expected|"
    r"expectations?|estimat\w*|guidance|outlook|scenario\w*|assum\w*|indicative|tentative|"
    r"(?:test|dummy|demo|mock|synthetic)\s+(?:data|figures?|numbers?|values?)|"
    r"hypothe\w*|illustrat\w*|simulated|fictitious|placeholders?|samples?|examples?|"
    r"gross|net\s+of|pro[- ]?forma|restat\w*|adjusted|normali[sz]ed|annuali[sz]ed|run[- ]rate|"
    r"extrapolated|constant[- ]currency|like[- ]for[- ]like|exclud\w*|except|only|without|"
    r"includ\w*|incl|excl|partial\w*|incomplete|part\s+of|share\s+of|"
    rf"(?:before|after|less|plus|with)\s+(?:\w+\s+){{0,2}}?{_LEFT_OUT}|"
    r"(?:not|never)\s+(?:\w+\s+){0,3}?(?:actuals?|include|cover|reflect|represent|net|the\s+total|"
    r"complete|company|reported|results?))\b",
    re.I,
)
# A result that may still be corrected. It is an actual figure, and the reader must know.
_UNSETTLED = re.compile(
    r"\b(?:preliminary|provisional|unaudited|unconfirmed|drafts?|"
    r"(?:subject\s+to|pending|until|before|awaiting)\s+(?:\w+[- ]){0,3}?(?:audit\w*|review|"
    r"changes?|revisions?|confirmation|approval|close|closing)|"
    r"(?:confirm|verify|finali[sz]e|revise|correct|update)\s+(?:this|it|these|them|that|the)|"
    r"(?:may|might|could|can)\s+(?:still\s+|yet\s+)?(?:change|move|rise|fall|be\s+(?:revised|corrected|"
    r"restated|updated))|still\s+(?:being|to\s+be|open|outstanding)|"
    r"final\s+(?:figures?|numbers?|results?)\s+(?:are|is|will|follow)|"
    r"(?:not|never)\s+(?:yet\s+)?(?:been\s+)?(?:final\w*|audited|confirmed|verified))\b",
    re.I,
)
# "well ahead of the forecast", "than planned": beside a goal, and not one.
_BESIDE_GOAL = re.compile(
    rf"\b(?:(?:compared\s+(?:with|to)|versus|vs\.?|against|relative\s+to|above|below|ahead\s+of|"
    r"behind|short\s+of|in\s+line\s+with|exceed\w*|beat\w*|miss\w*|met|meet\w*|surpass\w*|"
    rf"(?:{_VALUE}|up|down)\s+(?:of|on|over|from))\s+(?:expectations|{_OF_GOAL}(?!\s+(?:basis|figures?|"
    r"numbers?|rates?|data)))|than\s+(?:expected|expectations|planned|forecast|budgeted|projected))\b",
    re.I,
)
_NO_LIMIT = re.compile(
    r"\b(?:for\s+)?(?:internal|management|information|reference|authori[sz]ed|company)"
    r"(?:\s+\w+){0,2}?\s+only\b|\bnot\s+(?:add|sum|total|match)\s+(?:up\s+)?(?:\w+\s+){0,2}?"
    r"(?:due|because)\b.*",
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


# "Monthly sales report" says how often there is one, not which month it is about.
_HOW_OFTEN = re.compile(r"\b(?:weekly|monthly|quarterly|yearly|annual)\s+(?=.*\breport\b)", re.I)


class _Sections:
    """For every line, whether the headings above it speak of the report's own period and of
    all its sales: "## Prior year" and "Revenue by region" do not. Stored text keeps a
    heading without its "#": a short line between blank ones, which holds until the next."""

    def __init__(self, text: str, dated: Period | None) -> None:
        self.starts: list[int] = []
        self.fine: list[bool] = []
        above: list[tuple[int, bool]] = []  # the Markdown headings around this line
        section = True  # the last heading without a "#"
        label = True  # a short line of its own ("Prior year:") over the lines after it
        offset = 0
        lines = text.splitlines(keepends=True)
        title = next((i for i, line in enumerate(lines) if line.strip()), 0)
        for i, line in enumerate(lines):
            self.starts.append(offset)
            self.fine.append(label and section and all(fine for _, fine in above))
            offset += len(line)
            bare = line.replace("**", "").strip()
            if not bare or "|" in bare:
                continue
            hashes = len(bare) - len(bare.lstrip("#"))
            short = len(bare) < WRAPPED
            if i == title:
                bare = _HOW_OFTEN.sub("", bare)
            if hashes:
                above = [(level, fine) for level, fine in above if level < hashes]
                above.append((hashes, hashes == 1 or self._own(bare, dated)))
                label = section = True
            elif short and not re.search(r"[.!?,;]$", bare) and not AMOUNT.search(bare):
                label = self._own(bare, dated)
                alone = not any(
                    near.strip() for near in (*lines[max(i - 1, 0) : i], *lines[i + 1 : i + 2])
                )
                if alone and not re.search(r":\s+\S", bare):
                    section = label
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
    qualified: bool = False  # said to be a forecast, gross, a part ...
    aside: bool = False  # plainly another figure, so it does not contradict the total
    actual: bool = False  # called the actual figure


def _amount_at(text: str, found: re.Match[str], group: str | int = 0) -> tuple[str, Money] | None:
    amount = checked.written(text, found.start(group), found.end(group))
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
        given = Total(
            " ".join(label.group(0).split()).casefold(),
            read[0] if read else amount.group(0),
            _quote(source, start, end, label.group(0), amount.group(0)),
            read[1] if read else UNREADABLE,
        )
        if elsewhere or not lead <= _LEAD | own or re.search(r"[|]", before):
            if _qualifies(before):
                yield _Found(given, False, qualified=True, aside=True)
            continue  # another period, a part of the sales, another measure
        plain = _BETWEEN.fullmatch(between)
        adjacent = not between.strip() and not after.strip(" .")
        end_of = _AFTER.match(after)
        rest = after[end_of.end() :] if end_of else after
        left = _unexplained(rest, given)
        certain = bool(
            read and (plain or adjacent) and _balanced(between, after) and not left and fine
        )
        said_else = _ELSE.search(between) or _ELSE.search(left) or later or _ANOTHER.search(between)
        beside = rest.lstrip().startswith(("(", "[")) or _qualifies(rest)
        yield _Found(
            given,
            certain,
            qualified=bool(left and beside) or _qualifies(between),
            aside=not certain and bool(said_else or not fine),
            actual="actual" in lead,
        )


def _balanced(between: str, after: str) -> bool:
    return between.rstrip().endswith("(") == after.lstrip().startswith(")")


def _signs(text: str) -> str:
    """Amounts, signed percentages and other periods as one sign each."""

    text = re.sub(
        r"[+\u2212-]\s?\d+(?:\.\d+)?\s?(?:%|percent\b)", "\u0394", AMOUNT.sub("\u00a4", text)
    )
    text = re.sub(rf"{OWN}[- ](?:over|on)[- ]{OWN}", "\u00b1", text)  # quarter on quarter
    return _THEN.sub("\u00b1", re.sub(r"(?<=\d),(?=\d)", "", text))


def _understood(clause: str) -> bool:
    return any(p.fullmatch(clause) for p in (_SAME, _COMPARISON, _OTHER_MEASURE))


def _says_more(text: str) -> bool:
    """Whether the words, beside an amount or about the figures, say that they are another
    kind of figure than the plain total. "Above the forecast" does not."""

    said = _NO_LIMIT.sub(" ", _BESIDE_GOAL.sub(" ", _signs(text)))
    return bool(_MATERIAL.search(said))


def _unknown(rest: str) -> Iterator[tuple[str, bool]]:
    """The clauses after an amount that are not known to leave it the plain total, and
    whether each opens a bracket. ``rest`` has the report's own period as OWN."""

    said = _signs(rest)
    at, before, remark = 0, "", False
    for number, stop in enumerate([*_CLAUSE.finditer(said), None]):
        clause = " ".join(said[at : stop.start() if stop else len(said)].split())
        clause = clause.strip(" .!?\"'\u201c\u201d")
        mark, before = before, stop.group(0).strip().casefold() if stop else ""
        at = stop.end() if stop else at
        if not clause:
            if mark in ("(", "[") and before in (")", "]"):
                yield "?", True  # "(?)"
            continue
        if not _says_more(clause) and (
            _REMARK.fullmatch(clause) or (remark and mark in ("and", ","))
        ):
            remark = True  # "driven by EMEA and the Gulf"
            continue
        remark = False
        if _understood(clause) and (number or _AT_ONCE.match(clause) or _SAME.fullmatch(clause)):
            continue
        yield clause, mark in ("(", "[")


def _unexplained(rest: str, given: Total) -> str:
    """The first words after the amount that may qualify it, or ""."""

    if again := _AGAIN.match(rest):
        # "$119,354,905.00, or about $119.4 million": the same amount, or two of them.
        read = _amount_at(rest, again, "amount")
        if read is None or not _agrees(given, Total("", read[0], given.span, read[1])):
            return again.group(0).strip(" ,(")
        rest = rest[again.end() :]
    if _NOTE_MARK.search(rest):
        return "a note mark"
    return next((clause for clause, _ in _unknown(rest)), "")


_NOTE_MARK = re.compile(r"[*\u2020\u2021\u00b9\u00b2\u00b3]")


def _qualifies(text: str) -> bool:
    clauses = [" ".join(c.split()).strip(" .") for c in _CLAUSE.split(_signs(text))]
    return any(_says_more(c) or _UNSETTLED.search(c) for c in clauses if not _understood(c))


def _quote(source: Source, start: int, end: int, label: str, amount: str) -> Span:
    whole = checked.trimmed(source, start, end)
    if whole.end - whole.start <= MAX_QUOTE:
        return whole
    words = r"[\s*]+".join(re.escape(w) for w in label.split())
    near = re.search(rf"{words}.{{0,300}}?{re.escape(amount)}\)?", source.text[start:end], re.S)
    return checked.trimmed(source, start + near.start(), start + near.end()) if near else whole


# -- what the report says of its figures ------------------------------------------------------

_FIGURES = r"(?:figures?|amounts?|numbers?|values?|totals?|results?|actuals?)"
_THESE = (
    r"(?:all|the|these|those|this|our|its|above|below|following|reported|stated|headline|of|in|"
    rf"financial|total|net|{OWN}|sales|revenues?|report(?:'s)?|company)"
)
_VERB = (
    r"(?:is|are|was|were|remains?|represents?|reflects?|covers?|includes?|excludes?|relates?|refers?|"
    r"shows?|presents?|assumes?|uses?|do|does|have|has|may)"
)
_NB = (
    r"(?:(?:(?:please\s+)?note(?:\s+that|\s+\d+)?|notes?|n\.?b|disclaimer|caveat|important|footnote)\b"
    r"\s*[:.,]*\s*)"
)
# "Q3 2026 figures are preliminary", "Note that revenue in this report excludes returns".
_ABOUT = re.compile(
    rf"{_NB}?(?:{_THESE}\s+)*(?:{_FIGURES}|sales|revenues?|"
    rf"turnover|report|document|data)(?:\s+(?:above|below|here|shown|stated|given|reported|presented|"
    rf"quoted|(?:in|for|of)\s+(?:{OWN}|(?:this|the)\s+(?:report|table|section|document|company))))*"
    rf"\s+(?P<says>{_VERB}\b.*)",
    re.I,
)
# "VAT is included.", "Returns have not been deducted.", "Excludes the Gulf.", "The actual
# figure was ...": then the total is not the actual one.
_HOLDS = re.compile(
    r"\bactual\s+(?:figure|amount|number|total|result)s?\s+(?:was|were|is|are|came)\b"
    r"|\bactuals\s+(?:\w+\s+){0,3}?(?:will|not|yet|pending|missing|unavailable|follow|later)\b"
    r"|\b(?:is|are|was|were|been)\s+(?:not\s+)?(?:yet\s+)?(?:included|excluded|deducted|omitted|covered|"
    r"missing|left\s+out)\b"
    r"|\b(?:not|never)\s+(?:yet\s+)?(?:been\s+)?(?:includ|deduct|count|reflect|report|submitt|"
    r"shown|availab|receiv)\w*|\bno\s+(?:data|figures|numbers|reports?)\b"
    # A definition of its own: "By revenue we mean ...", "Revenue here means bookings."
    r"|\b(?:sales|revenues?|turnover)\s+(?:\w+\s+){0,3}?(?:means?|denotes?|(?:is|are)\s+defined)\b"
    r"|\bby\s+(?:sales|revenues?|turnover)\s+we\s+mean\b"
    r"|\byet\s+to\s+(?:report|submit|close)\b"
    r"|^(?:it\s+)?(?:includes?|excludes?|covers?)\b",
    re.I,
)
# The sales of a company are those of its fulfilled orders, which is also what the order
# register adds up. The report's own words for it are repeated, and say nothing against it.
_LEFT_ORDERS = (
    r"(?:(?:pending|cancell?ed|open|unfulfilled|draft|void(?:ed)?)(?:\s*,\s*|\s+(?:and|or)\s+|\s+))+"
    r"(?:orders|invoices|sales)"
)
_FULFILLED = re.compile(
    rf"{_NB}?(?:{_LEFT_ORDERS}\s+(?:are|were|have\s+been)\s+(?:excluded|left\s+out|omitted|not\s+"
    r"(?:included|counted))(?:\s+(?:from|in)\s+(?:the|this|these|our|all)\s+(?:\w+\s*){1,3})?"
    rf"|(?:{_THESE}\s+)*(?:{_FIGURES}|it|they|sales|revenues?|report)?\s*(?:excludes?|(?:do|does)\s+not\s+"
    rf"include)\s+{_LEFT_ORDERS}"
    rf"|(?:{_THESE}\s+)*(?:{_FIGURES}|it|they|sales|revenues?|report)\s+(?:covers?|includes?|counts?)\s+"
    r"(?:only\s+)?(?:fulfilled|completed|delivered)\s+orders(?:\s+only)?)",
    re.I,
)
_MADE_FROM = re.compile(
    r"(?:(?:prepared|based|taken|drawn|calculated|derived|compiled)\s+(?:on|from|using|under)\b).*",
    re.I,
)
_FOLLOWS = re.compile(r"\b(?:as\s+follows|below|(?:the\s+)?following)\b|:$", re.I)
# In the sentence next to the total: "This is a forecast.", "The figure is gross."
_POINTS = re.compile(
    rf"{_NB}?(?:this|that|it|these|those|(?:the|this|that)\s+(?:sales\s+|revenue\s+)?(?:figure|"
    rf"amount|total|number|sum|value|following))\s+(?P<says>{_VERB}\b.*)",
    re.I,
)
_IS = re.compile(r"(?:is|are|was|were|remains?)\b", re.I)
# "Scope: North America", "Basis: gross".
_FIELD = re.compile(
    rf"(?:(?P<scope>scope|coverage|region|territory|market|segment|channel|division|business\s+unit)|"
    rf"(?:(?:reporting|accounting)\s+)?(?:basis(?:\s+of\s+\w+)?|measure|scenario|status|stage|type|data|notes?|"
    rf"(?:\w+\s+)?{_FIGURES}))\s*:\s*(?P<value>.+)",
    re.I,
)
# In any other sentence about sales: "We show sales before discounts throughout."
_LOOSE = re.compile(
    rf"\b(?:gross(?!\s+(?:profit|margin|{LABEL}))|(?:before|after|net\s+of)\s+(?:\w+\s+){{0,2}}?{_LEFT_OUT}|"
    r"pro[- ]?forma|projected|estimated|budgeted|restated|bookings|list\s+prices?)\b",
    re.I,
)
_ON_SALES = re.compile(r"\b(?:sales|revenues?|turnover|sums?|figures?|amounts?|totals?)\b", re.I)
_LATER = re.compile(r"\b(?:q[1-4]|quarter|year|20\d\d|last|next|previous|prior)\b", re.I)
_LIMITED = re.compile(
    r"(?:(?:is|are|was|were)\s+(?:for|from)|covers?|represents?|reflects?|relates?\s+to|refers?\s+to|"
    r"shows?|presents?|only|(?:is|are)\s+limited\s+to)\s+(?P<scope>.+)",
    re.I,
)
_PART = re.compile(
    r"\b(?:online|retail|wholesale|domestic|export|international|regional|enterprise|"
    r"(?:one|some|two|three)\s+(?:of|regions?|branch\w*|stores?|countr\w+)|"
    r"\d+\s+(?:out\s+)?of\s+(?:the\s+|our\s+)?\d+)\b",
    re.I,
)
_NOT_A_PLACE = checked.words(
    "all company egyptian finance financial grand group i operations orders our team the us"
)
MAX_NOTES = 4


def _part_of(scope: str, own: frozenset[str]) -> bool:
    """Whether the words name a part of the company: "North America", "online orders"."""

    named = re.findall(r"\b[A-Z][\w&-]*", _THEN.sub(" ", scope))
    return bool(_PART.search(scope)) or any(
        w.casefold() not in _NOT_A_PLACE | _FIRST_COLUMN | own and not _MONTHS.get(w.casefold())
        for w in named
    )


def _read_note(said: str, own: frozenset[str]) -> str:
    """What a sentence says of all figures of the report: "other" when they are not the
    company's actual sales, "repeat" when they are and the reader must know the rest of it,
    or ""."""

    said = said.strip(" .()[]")
    if _FULFILLED.fullmatch(said):
        return "repeat"
    field = _FIELD.fullmatch(said)
    about = _ABOUT.fullmatch(said)
    short = _fragment(said) and re.search(rf"\b(?:{_FIGURES}|only)\b", said, re.I)
    if not field and _HOLDS.search(said):
        return "other"
    if field:
        says = field["value"]
        if field["scope"] and _part_of(says, own):
            return "other"
        if inner := _ABOUT.fullmatch(says):
            says = inner["says"]
        elif len(says.split()) > 6:
            return ""
        if re.search(r"\bnet\b", says, re.I):
            return "other"
    elif about:
        says = about["says"]
    elif short or _MADE_FROM.fullmatch(said):
        says = said
    else:
        loose = _LOOSE.search(said) and _ON_SALES.search(said)
        return "other" if loose and not (AMOUNT.search(said) or _LATER.search(said)) else ""
    if _says_more(says):
        return "other"
    limited = _LIMITED.match(says)
    if limited and _part_of(limited["scope"], own):
        return "other"
    return "repeat" if _UNSETTLED.search(says) else ""


def _leads_in(said: str) -> bool:
    """Whether the sentence before the total says that it is something else: "This is our
    target.", "The forecast is as follows:"."""

    points = _POINTS.fullmatch(said.strip(" .:"))
    says = points["says"] if points else said if _FOLLOWS.search(said) else ""
    return _says_more(says) and not AMOUNT.search(said)


def _fragment(said: str) -> bool:
    """A few words without a verb of their own: "North America only", "Gross of discounts"."""

    few = len(said.split()) <= 4 or _MATERIAL.match(said)
    return bool(
        few
        and not AMOUNT.search(said)
        and not _ANOTHER.search(said)
        and not re.search(rf"\b{_VERB}\b|:$|^#", said, re.I)
    )


# "Treat this as an estimate.", "Consider it a ceiling."
_TAKE_AS = re.compile(
    r"\b(?:treat|regard|consider|think\s+of|take|read|use)\s+(?:this|it|these|them|that|"
    r"the\s+(?:figure|amount|total|number|sum|value)s?)\b",
    re.I,
)
_OF_IT = re.compile(rf"\b(?:this|it|these|them|{_FIGURES}|sales|revenues?|orders|invoices)\b", re.I)


def _beside_total(said: str, own: frozenset[str]) -> str:
    """The same for the sentence right after the total."""

    said = said.strip(" .()[]")
    if _FULFILLED.fullmatch(said):
        return "repeat"
    if points := _POINTS.fullmatch(said):
        says = points["says"]
        limited = _LIMITED.match(says)
        if _says_more(says) or (limited and _part_of(limited["scope"], own)):
            return "other"
        if _IS.match(says) and next(_unknown(f", {says}"), None):
            return "repeat" if _UNSETTLED.search(says) else "other"
        return "repeat" if _UNSETTLED.search(says) else ""
    if _TAKE_AS.search(said):
        return "other"
    if _UNSETTLED.search(said) and not _says_more(said) and _OF_IT.search(said):
        return "repeat"
    if not _fragment(said):
        return ""
    return "other" if _says_more(said) else "repeat" if _UNSETTLED.search(said) else ""


@dataclass(frozen=True, slots=True)
class _Notes:
    other: tuple[Span, ...]
    repeat: tuple[Span, ...]


def _notes(
    source: Source,
    dated: Period | None,
    own: frozenset[str],
    sections: _Sections,
    totals: list[int],
) -> _Notes:
    """The sentences that say what the figures are. ``totals``: where the totals found end."""

    told: dict[str, list[Span]] = {"other": [], "repeat": []}
    before: tuple[int, int] | None = None
    waiting = sorted(set(totals))
    marked = {
        m.group(1) for m in re.finditer(rf"{AMOUNT.pattern}({_NOTE_MARK.pattern})", source.text)
    }
    for start, end in _sentences(source.text):
        raw = source.text[start:end]
        text = " ".join(re.sub(r"\*\*|__|`", "", raw).split())
        if not text or len(text) > MAX_SENTENCE:
            continue
        said = _marked(re.sub(r"^(?:[>*\u2022-]\s*|\d+[.)]\s+)+", "", text), dated)[0]
        kind = ""
        fine = sections.own(start + len(raw) - len(raw.lstrip())) and not text.startswith("#")
        if fine and not _gives_amount(said):
            kind = next(
                (k for f in re.split(r"\s[\u00b7;]\s", said) if (k := _read_note(f, own))), ""
            )
            if text[0] in marked and not AMOUNT.search(text):
                kind = kind or ("other" if _says_more(said) or _part_of(said, own) else "")
        heading = re.search(
            r"\n\s*\n\s*$", source.text[max(start - 4, 0) : start]
        ) and re.fullmatch(r"[\w\s&,-]+", raw)
        if not (kind or heading or _LABEL.search(said)) and waiting and waiting[0] <= start:
            kind = _beside_total(said, own)
        while waiting and waiting[0] <= start:
            waiting.pop(0)
        if kind:
            told[kind].append(checked.trimmed(source, start, end))
        elif (
            before
            and _leads_in(_plain(source.text[slice(*before)]))
            and any(start < at <= end for at in totals)
        ):
            told["other"].append(checked.trimmed(source, *before))
        before = (start, end)
    return _Notes(tuple(told["other"]), tuple(told["repeat"]))


def _gives_amount(said: str) -> bool:
    """Whether it is a sentence like "total revenue was $5", which is read on its own."""

    label = _LABEL.search(said)
    amount = AMOUNT.search(said, label.end()) if label else None
    return bool(label and amount and _BETWEEN.fullmatch(said[label.end() : amount.start()]))


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\*\*|__|`", "", text).split())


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
        # A cell with words ("Forecast", "North America only") or a first column of regions
        # says more about the amount.
        other = [
            cell
            for i, cell in enumerate(cells[1:], 1)
            if i not in amounts and not _plain_cell(cell, dated)
        ]
        scoped = not first and not _measures(header[0], dated)
        yield _Found(
            Total(
                label["label"].casefold(),
                amounts[chosen][0],
                checked.trimmed(source, start, offset),
                amounts[chosen][1],
            ),
            len(own) == 1 and not other and not scoped,
            qualified=bool(other),
        )


def _plain_cell(cell: str, dated: Period | None) -> bool:
    said = _signs(_marked(cell, dated)[0]).strip(" .-\u2014\u2013/#\u25b2\u25bc")
    return bool(
        not said
        or re.fullmatch(r"[\d.,%\u00a4\u0394\u00b1\s]+|n/?a", said, re.I)
        or _understood(said)
    )


_FIRST_COLUMN = _COLUMN | checked.words(
    "metric metrics measure item kpi kpis indicator description summary headline name line"
    " financial key performance category account"
)


def _measures(head: str, dated: Period | None) -> bool:
    """Whether the first column lists measures, not regions or products."""

    said, _ = _marked(head, dated)
    return {w.casefold() for w in re.findall(rf"\w+|{OWN}", said)} <= _FIRST_COLUMN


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

    found, notes = _read(source, dated, company)
    if notes.other or len(notes.repeat) > MAX_NOTES or any(_long(s) for s in notes.repeat):
        return None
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
    sure = {f.total.value for f in found if f.certain}
    if any(f.qualified and f.total.value in sure for f in found):
        return None  # the same amount, once with "(forecast)"
    actual = {f.total.value for f in found if f.actual}
    if actual and not sure <= actual:
        return None  # "total revenue was $5" beside "actual revenue was $4"
    found = [f for f in found if not f.aside]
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
    return replace((best or certain)[0], basis=notes.repeat)


def _read(source: Source, dated: Period | None, company: str) -> tuple[list[_Found], _Notes]:
    own = frozenset(w.casefold() for w in re.findall(r"\w+", company))
    sections = _Sections(source.text, dated)
    found = list(_in_tables(source, dated, sections))
    for start, end in _sentences(source.text):
        found += _in_sentence(source, start, end, dated, own, sections)
    ends = [f.total.span.end for f in found if f.certain]
    return found, _notes(source, dated, own, sections, ends)


def notes_on_figures(source: Source, dated: Period | None, company: str = "") -> tuple[Span, ...]:
    """What the report says of its figures as a whole, for an answer that has to leave the
    total to the model: "the figures below are forecasts"."""

    told = _read(source, dated, company)[1]
    return tuple(s for s in (*told.other, *told.repeat) if not _long(s))[:MAX_NOTES]


def _long(span: Span) -> bool:
    return span.end - span.start > MAX_QUOTE


def _agrees(one: Total, other: Total) -> bool:
    return _rounds_to(one.value, other.amount, other.value)


def _rounds_to(exact: Money, amount: str, other: Money) -> bool:
    """The same amount, or a figure that ``exact`` rounds to."""

    (value, unit), (said, said_unit) = exact, other
    if said.is_nan() or unit != said_unit:
        return False
    if value == said:
        return True
    if not _rounded(amount):
        return False
    digits = re.search(r"\d[\d,]*(?:\.(\d+))?", amount)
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
    rf"{_MONTH}{_YEAR}?|20\d\d)"
    r"(?!\s*(?:20\d\d)?\s*:)",  # "(Q2 2026: $5)" is another amount's
    re.I,
)


_SMALL = checked.words(
    "a amount an and are as at basis but by figure for from her his in is it its of on only or our"
    " see that the this to total was were which with"
)
_KIND = re.compile(rf"{_MATERIAL.pattern}|{_UNSETTLED.pattern}", re.I)
_LONG = 6  # a longer clause is a remark of its own: only its telling words count
_PLACED = re.compile(
    r"\b(?:in|from|for|across|at|by)\s+(?:the\s+)?((?-i:[A-Z])[\w&-]*(?:\s+(?-i:[A-Z])[\w&-]*)*)",
    re.I,
)
_GOAL_OF = re.compile(
    r"\b(?:targets?|forecasts?|budget|plan|goal|projection|guidance)(?:\s+(?:of|was|is|at))?\W*$",
    re.I,
)
# "Gulf revenue was", "The Gulf's total sales".
_WHOSE = re.compile(rf"((?-i:[A-Z])[\w&-]*)(?:['\u2019]s)?\s+{LABEL}\b", re.I)


# Which period an amount is for is checked apart from what it is.
_WHEN = re.compile(
    rf"\b(?:{editions.DAY}\s*(?:to|through|until|\u2013|-)\s*{editions.DAY}"
    r"|(?:(?:the|this|current|whole|full|entire|reporting)\s+)+(?:quarter|month|year|period))\b",
    re.I,
)


def title_words(title: str) -> frozenset[str]:
    return frozenset(w.casefold() for w in re.findall(r"[^\W_]+", title))


def _words(text: str) -> list[str]:
    said = re.sub(r"[\u00a4\u0394\u00b1]", " ", _THEN.sub(" ", _signs(text)))
    return [w for w in re.findall(r"[^\W_]+", said.casefold()) if w not in _SMALL]


def _said_of(text: str, found: re.Match[str], sentences: list[tuple[int, int]]) -> list[str]:
    """What the source puts on the amount ``found`` in its text, each in its own words:
    "forecast", "North America only", "This is a target". Empty for a plain amount."""

    start, end = found.span()
    line = text.rfind("\n", 0, start) + 1
    stop = text.find("\n", end)
    row = text[line : stop if stop >= 0 else len(text)]
    if "|" in row:
        return _said_in_row(text, line, row, start - line)
    here = bisect_right(sentences, (start, len(text) + 1)) - 1
    if here < 0 or start >= sentences[here][1]:
        return []
    first, last = sentences[here]
    whole = text[first:last]
    earlier = [m.end() for m in AMOUNT.finditer(whole) if first + m.end() <= start]
    before = _plain(whole[max(earlier, default=0) : start - first])
    after = _plain(whole[end - first :])
    if again := _AGAIN.match(after):  # "$1,234,567.00, or about $1.2 million"
        one, two = _amount_at(text, found), _amount_at(after, again, "amount")
        if one and two and _rounds_to(one[1], *two):
            after = after[again.end() :]
    after = _signs(_WHEN.sub("\u00b1", after)).replace("\u00b1", OWN)
    if same := _AFTER.match(after):  # "in Q3 2026 from 220 orders"
        after = after[same.end() :]
    goal = _GOAL_OF.search(before)  # "against a target of $5": the amount is the target
    out = [goal[0]] if goal else []
    out += [
        clause
        for clause in _CLAUSE.split(_signs(before))
        if _KIND.search(_BESIDE_GOAL.sub(" ", clause))
    ]
    named = [m[1] for m in (*_PLACED.finditer(before), *_WHOSE.finditer(before))]
    out += [name for name in named if _part_of(name, _LEAD)]
    for clause, bracket in _unknown(after.replace(OWN, "\u00b1")):
        if re.fullmatch(r"(?:(?:in|for|during|over)\s+)?\u00b1", clause):
            continue  # another period: checked below
        if bracket or len(clause.split()) <= _LONG:
            out.append(clause)
        else:
            out += [m.group(0) for m in _KIND.finditer(_BESIDE_GOAL.sub(" ", clause))]
            place = _PLACED.search(" ".join(clause.split()[:4]))  # "mostly from EMEA ..."
            out += [place[1]] if place else []
    if here + 1 < len(sentences):
        beside = _plain(text[slice(*sentences[here + 1])])
        if _beside_total(beside, frozenset()) == "other":
            points = _POINTS.fullmatch(beside.strip(" .()[]"))
            out.append(points["says"] if points else beside)
    return [clause for clause in out if _words(clause)]


def _said_in_row(text: str, line: int, row: str, at: int) -> list[str]:
    top = line
    while top and "|" in text[text.rfind("\n", 0, top - 1) + 1 : top]:
        top = text.rfind("\n", 0, top - 1) + 1
    header = _cells(text[top : text.find("\n", top)]) if top < line else []
    cells = _cells(row)
    column = row[:at].count("|") - (1 if row.lstrip().startswith("|") else 0)
    head = header[column] if column < len(header) else ""
    out = [head] if _KIND.search(head) or _part_of(_plain(head), frozenset()) else []
    label = _LABEL.sub(" ", cells[0], count=1)
    for i, cell in enumerate(cells):
        beside = label if i == 0 else AMOUNT.sub(" ", cell, count=1) if i == column else cell
        beside = beside.strip(" ()")
        limits = _KIND.search(beside) or _part_of(beside, frozenset())
        if limits if i == 0 else not _plain_cell(beside, None):
            out.append(beside)
    return [cell for cell in out if _words(cell)]


def unqualified(quote: str, amount: str) -> bool:
    """Whether the quote gives the amount as a plain total: no forecast, target or gross
    figure, and none of a region or another part of the sales."""

    places = [
        m
        for m in AMOUNT.finditer(quote)
        if " ".join(checked.written(quote, *m.span()).split()) == amount
    ]
    sentences = list(_sentences(quote))
    return bool(places) and not any(_said_of(quote, m, sentences) for m in places)


def _dropped(said: str, quote: str, passage: str, money: Money, known: frozenset[str]) -> str:
    """The first thing the source says of the amount that the sentence leaves out."""

    text, start, end = quote, 0, len(quote)
    if quote and (at := passage.find(quote)) >= 0:
        text, start, end = passage, at, at + len(quote)
    given, sentences = _words(said), list(_sentences(text))
    for found in AMOUNT.finditer(text):
        read = _amount_at(text, found) if found.end() > start and found.start() < end else None
        if read is None or (abs(read[1][0]), read[1][1]) != (abs(money[0]), money[1]):
            continue
        for clause in _said_of(text, found, sentences):
            needed = [w for w in _words(clause) if w not in known or _KIND.search(w)]
            if not all(any(g.startswith(w[:5]) for g in given) for w in needed):
                return clause
    return ""


def _names(said: str, when: str) -> bool:
    """Whether the sentence names the period, in the same words or not ("third quarter of
    2026", "Q3 2026")."""

    periods = {(p.start, p.end) for p in extract_periods(when)}
    return " ".join(when.casefold().split()) in said.casefold() or bool(
        periods and periods <= {(p.start, p.end) for p in extract_periods(said)}
    )


def misread(
    sentence: str, quote: str, passage: str = "", known: frozenset[str] = frozenset()
) -> str | None:
    """Why a sentence that gives a sales total is not what its quote says: the amount lost
    its minus sign or a qualification ("forecast", "North America only"), is a change, or
    belongs to another period. None when nothing is wrong. A quote can be cut short, so the
    qualification is read from its whole sentence in ``passage``; ``known`` are the words
    of the report's title, which are no limit on its figures."""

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
        if all(whens) and not any(w and _names(said, w["when"]) for w in whens):
            return "the amount belongs to another period, which the sentence must name"
        if clause := _dropped(said, quote, passage, read[1], known):
            return f"the source says \u201c{clause}\u201d of this amount: say so with the amount"
    return None
