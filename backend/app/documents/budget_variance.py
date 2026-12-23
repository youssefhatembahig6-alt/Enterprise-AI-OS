"""Which departments spent more than their allocation (plan PR 7, FIN-21).

Every budget record the employee may open is read, not the best-ranked five. A record is
one department's page ("By quarter, allocated then approved: 2025-Q3 USD 1 / USD 2; ...")
or a table with a department, quarter, allocation and spend column. Each allocation is
compared with the spend of the same quarter in the same currency, as decimals.

Records that cannot be compared are named and never guessed at: two editions with other
figures and nothing that says which one stands, an amount without a currency, two
currencies in one quarter, a missing amount. The answer always says which records it read,
so "these departments" never claims more than the employee's own documents show.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from app.documents import checked, editions
from app.documents.checked import (
    AMOUNT,
    Money,
    Plan,
    Said,
    Source,
    Span,
    Statement,
    Unread,
    Worked,
)
from app.documents.financial_math import NotWorked
from app.reporting.contracts import AbstentionCode

# Documents that state an allocation and a spend, and name a quarter or a fiscal year.
PATTERNS = (
    r"\m(budget|allocat)",
    r"\m(spen[dt]|expens|expenditure|actual|approved)",
    r"\m(20\d\d-?Q[1-4]|Q[1-4]|quarter|FY ?20\d\d|fiscal year)",
)

# -- the question ---------------------------------------------------------------------------

_BUDGET = re.compile(r"\b(?:budget(?:s|ed|ary)?|allocat(?:ion|ions|ed)|allotments?)\b", re.I)
_OVERSPENT = re.compile(
    r"\b(?:over-?spen[dt]\w*|over-?ran|over-?runs?|over-?sho[ot]\w*|over-?budget|over budget)\b",
    re.I,
)
_OVER = re.compile(
    r"\b(?:exceed\w*|surpass\w*|breach\w*|over|above|beyond|in excess of|"
    r"(?:more|higher|greater) than|over-?spen[dt]\w*|over-?ran|over-?runs?|over-?sho[ot]\w*|"
    r"over-?budget|bl(?:ew|own?) (?:through|past))\b",
    re.I,
)
_WITHIN = re.compile(
    r"\b(?:within|under|below|(?:not|never|n't|didnt) (?:exceed\w*|go over|overspen[dt]\w*))\b",
    re.I,
)
_SET = re.compile(
    r"\b(?:departments?|units?|teams?|divisions?|functions?|cost cent(?:er|re)s?|budgets|"
    r"allocations|who|any(?:one|body)|some(?:one|body))\b",
    re.I,
)
_MANY = re.compile(
    r"\b(?:multiple|several|more than on(?:e|ce)|two or more|repeated(?:ly)?)\b", re.I
)
_WHOLE = re.compile(
    r"\b(?:full|whole|entire)[- ](?:(?:fiscal|financial) )?year\b|\bannual\b|\bas a whole\b|"
    r"\bfor the year\b",
    re.I,
)
_FISCAL = re.compile(
    r"\b(?:fy|fiscal(?: year)?|financial year|budget year)\s*'?(?:20)?(\d\d)"
    r"(?:\s?[/-]\s?(?:20)?(\d\d))?\b|\b20(\d\d) (?:fiscal|financial|budget) year\b",
    re.I,
)
_FISCAL_NOW = re.compile(
    r"\b(?:this|current|present|the current|our current) (?:fiscal|financial|budget) year\b", re.I
)
_FISCAL_LAST = re.compile(r"\b(?:last|previous|prior) (?:fiscal|financial|budget) year\b", re.I)
_FISCAL_ANY = re.compile(r"\b(?:fiscal|financial|budget) year\b", re.I)
_ORDINALS = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "1st": 1,
    "2nd": 2,
    "3rd": 3,
    "4th": 4,
}
_QUARTER = re.compile(
    r"\b(?:q([1-4])|(first|second|third|fourth|1st|2nd|3rd|4th) quarter)\b"
    r"(?:\s*(?:of|in|,|-|/)?\s*(?:the\s+)?(20\d\d)\b)?|\b(20\d\d)\s?-?\s?q([1-4])\b",
    re.I,
)
_YEAR = re.compile(r"\b(20\d\d)\b")
# Words a complete question of this kind is made of. Anything else ("if", "should", "who
# approves", a project, a place) means that something different is asked.
_PLAIN = checked.words(
    """
    a about above across actual actually all allocated allocation allocations allotment allotments
    amount amounts an and annual any anybody anyone are as at been being below beyond blew blow
    blown breach breached breaching budget budgetary budgeted budgets business by center centers
    centre centres company cost could current department departmental departments did didn didnt
    division divisions do documents does during each entire ever every exceed exceeded exceeding
    exceeds excess financial find fiscal for from full function functions give go goes going gone
    greater had has have higher how identify in is it its last list many me more much multiple
    name never niletech no not of off on once one or our over overran overrun overruns overshoot
    overshooting overshot overspend overspending overspends overspent own past please previous
    prior quarter quarterly quarters ran record recorded records repeated repeatedly report run
    runs s several show single somebody someone spend spending spends spent stay stayed staying
    surpass surpassed t team teams tell than that the their them there they this through to total
    two under unit units us was we went were what when where which who whole whose within year
    years you
    """
)
_WORD = re.compile(r"[^\W_]+(?:&[^\W_]+)?")


@dataclass(frozen=True, slots=True)
class Ask:
    fiscal: int | None = None  # the fiscal year by the year it ends in
    relative: str | None = None  # "current" or "last" fiscal year
    calendar: int | None = None
    quarter: int | None = None  # with ``calendar``: that quarter; alone: of the fiscal year
    scope: str = "both"  # "quarter", "year" or both
    many: bool = False  # in more than one quarter?
    within: bool = False  # asks who stayed within it
    verdict: bool = False  # a yes or no question
    named: frozenset[str] = frozenset()  # words that must be a readable record's department


def certain(ask: Ask) -> bool:
    """Whether the rules alone may take the question: it names no department, or only ones
    that every company has. Any other name must first be found in a readable record."""

    return ask.named <= {w for d in _ARABIC for w in d.split()} | {"human", "resources"}


def asked(question: str) -> Ask | None:
    """The question when it asks which budgets were exceeded, and nothing else."""

    text = " ".join(question.replace("\u2019", "'").split())
    if text.count("?") > 1:
        return None
    over, within = _OVER.search(text), _WITHIN.search(text)
    if not (over or within) or not (_BUDGET.search(text) or _OVERSPENT.search(text)):
        return None
    rest = text
    fiscal = relative = calendar = quarter = None
    if found := _FISCAL.search(rest):
        fiscal = 2000 + int(found[2] or found[1] or found[3])
        rest = rest[: found.start()] + " fiscal " + rest[found.end() :]
    elif _FISCAL_NOW.search(rest):
        relative = "current"
    elif _FISCAL_LAST.search(rest):
        relative = "last"
    quarters = list(_QUARTER.finditer(rest))
    if len(quarters) > 1:
        return None
    for found in quarters:
        quarter = int(found[1] or found[5] or _ORDINALS[found[2].lower()])
        calendar = int(found[3] or found[4]) if found[3] or found[4] else None
        rest = rest[: found.start()] + " quarter " + rest[found.end() :]
    years = {int(y) for y in _YEAR.findall(rest)}
    if len(years) > 1 or (years and (fiscal or calendar)):
        return None
    if years:
        (calendar,) = years
        rest = _YEAR.sub(" ", rest)
    if fiscal and calendar:
        return None
    words = [w.casefold() for w in _WORD.findall(rest)]
    if re.search(r"\b(?:last|previous|prior|this|current) (?:quarter|year)\b", rest, re.I):
        return None  # relative to today: the records' own periods are not
    named = frozenset(w for w in words if w not in _PLAIN)
    if not named and not (_SET.search(rest) or _FISCAL_ANY.search(text)):
        return None
    if named and len(named) > 6:
        return None
    many = bool(_MANY.search(rest))
    by_quarter = bool(quarter or re.search(r"\bquarter", rest, re.I))
    return Ask(
        fiscal=fiscal,
        relative=relative,
        calendar=calendar,
        quarter=quarter,
        scope="quarter" if by_quarter else "year" if _WHOLE.search(rest) else "both",
        many=many,
        within=bool(within),
        verdict=bool(re.match(r"(?:did|do|does|was|were|is|are|has|have|had)\b", text, re.I)),
        named=named,
    )


# -- the records ----------------------------------------------------------------------------

_Q = r"(?:(?P<y1>20\d\d)\s?-?\s?Q(?P<q1>[1-4])|Q(?P<q2>[1-4])\s?-?\s?(?P<y2>20\d\d))"
_M = AMOUNT.pattern
_LABELS = r"(?:allocated|allocation|budget(?:ed)?|approved|spent|spend|actual)"
_PAIR = re.compile(
    rf"\b{_Q}\b\s*[:\u2013\u2014-]?\s*(?P<l1>{_LABELS}\b\W{{0,3}})?(?P<a>{_M})"
    rf"\s*(?:/|,|;|\band\b|\bagainst\b)\s*(?P<l2>{_LABELS}\b\W{{0,3}})?(?P<b>{_M})",
    re.I,
)
_QUARTER_LABEL = re.compile(rf"\b{_Q}\b", re.I)
_SPENT = re.compile(r"\b(?:approved|spen[dt]\w*|actual\w*|expens\w*|expenditure\w*)\b", re.I)
_ALLOCATED = re.compile(r"\b(?:allocat\w*|budget\w*)\b", re.I)
_YEAR_ALLOCATED = re.compile(
    rf"\b(?:allocated budget|budget allocated|total (?:allocated )?budget|annual budget|"
    rf"allocation)\W{{1,3}}(?:(?:of|is|was)\s)?\s*({_M})",
    re.I,
)
_YEAR_SPENT = re.compile(
    rf"\b(?P<label>approved|actual|total)\s(?:expenses|spend(?:ing)?|spent|expenditure)\W{{1,3}}"
    rf"(?:(?:of|is|was|were)\s)?\s*(?P<amount>{_M})",
    re.I,
)
_RUNS = re.compile(
    rf"\b(?:FY|fiscal year)\s?(20\d\d)\s+(?:runs?|is|covers|goes)?\s*(?:from\s+)?({editions.DAY})"
    rf"\s+(?:to|through|until|\u2013|-)\s+({editions.DAY})",
    re.I,
)
_FY = re.compile(r"\b(?:FY|fiscal year)\s?(20\d\d)\b", re.I)
_TITLE_NOISE = re.compile(
    r"\b(?:fy\s?20\d\d|fiscal|year|budgets?|and|vs\.?|versus|spend(?:ing)?|actuals?|expenses?|"
    r"allocations?|by|quarter(?:ly)?|records?|reports?|summary|departments?|departmental|team|"
    r"the|for|of|20\d\d|annual|review|position|final|draft|approved|superseded|v\d[\d.]*)\b",
    re.I,
)
_CURRENCY_LINE = re.compile(r"\bcurrency\W{1,4}([A-Z]{3})\b", re.I)
_MAX_QUOTE = 400


@dataclass(frozen=True, slots=True)
class Quarter:
    year: int
    number: int

    @property
    def label(self) -> str:
        return f"{self.year}-Q{self.number}"

    @property
    def start(self) -> date:
        return date(self.year, 3 * self.number - 2, 1)


@dataclass(frozen=True, slots=True)
class Entry:
    """One allocation and the spend against it, for a quarter or (None) the fiscal year."""

    source: Source
    department: str
    fiscal: int | None
    quarter: Quarter | None
    allocated: str  # as written, with the currency
    spent: str
    actual: str  # how the record calls the spend: "approved spend" or "actual spend"
    spans: tuple[Span, ...]

    @property
    def amounts(self) -> tuple[Money, Money]:
        return checked.money(self.allocated), checked.money(self.spent)

    @property
    def over(self) -> bool:
        (allocated, _), (spent, _) = self.amounts
        return spent > allocated


@dataclass
class Records:
    entries: list[Entry] = field(default_factory=list)
    ranges: dict[int, set[tuple[date, date]]] = field(default_factory=dict)
    # (source, department, fiscal year, period or "", what is wrong)
    problems: list[tuple[Source, str, int | None, str, Said]] = field(default_factory=list)


NO_CURRENCY = ("the currency is not stated", "العملة غير مذكورة")
MIXED = (
    "the allocation and the spend are in different currencies",
    "المخصص والإنفاق بعملتين مختلفتين",
)
MISSING = ("an amount is missing or unclear", "أحد المبالغ ناقص أو غير واضح")
NO_ORDER = (
    "the record does not say which amount is the allocation",
    "السجل لا يوضح أي المبلغين هو المخصص",
)


def key_of(department: str) -> str:
    bare = re.sub(r"\b(?:department|dept|team|unit|division|the)\b\.?", " ", department, flags=re.I)
    name = " ".join(re.sub(r"[^\w&]+", " ", bare).split()).casefold()
    return {"human resources": "hr", "information technology": "it"}.get(name, name)


def _department_in_title(name: str) -> str:
    bare = _TITLE_NOISE.sub(" ", re.sub(r"[_\u2013\u2014:|()\[\],-]+", " ", name))
    return " ".join(bare.split())


def _fiscal_of(source: Source) -> int | None:
    found = _FY.search(source.name) or _FY.search(source.text[:1500])
    return int(found[1]) if found else None


def _amount(written: str) -> Money | None:
    try:
        return checked.money(written)
    except NotWorked:
        return None


def _add(records: Records, entry: Entry) -> None:
    allocated, spent = _amount(entry.allocated), _amount(entry.spent)
    period = entry.quarter.label if entry.quarter else ""
    where = (entry.source, entry.department, entry.fiscal, period)
    if allocated is None or spent is None or allocated[0] < 0 or spent[0] < 0:
        records.problems.append((*where, MISSING))
    elif not allocated[1] or not spent[1]:
        records.problems.append((*where, NO_CURRENCY))
    elif allocated[1] != spent[1]:
        records.problems.append((*where, MIXED))
    else:
        records.entries.append(entry)


def read_record(source: Source, records: Records) -> None:
    """The allocations and spends one document states, in prose and in tables."""

    fiscal = _fiscal_of(source)
    for found in _RUNS.finditer(source.text.replace("**", "  ")):
        start, end = editions.day(found[2]), editions.day(found[3])
        if start and end and start < end:
            records.ranges.setdefault(int(found[1]), set()).add((start, end))
    before = len(records.entries) + len(records.problems)
    _read_prose(source, fiscal, records)
    _read_tables(source, fiscal, records)
    if len(records.entries) + len(records.problems) == before and _is_record(source):
        department = _department_in_title(source.name) or source.name
        records.problems.append((source, department, fiscal, "", MISSING))


_PLANNED = re.compile(
    r"\b(?:forecast|projection|projected|scenario|proposal|proposed|requested?|example|sample|"
    r"template|training|what[- ]if)s?\b",
    re.I,
)


def _is_record(source: Source) -> bool:
    """Named as a budget record, whether or not its amounts could be read."""

    return bool(re.search(r"\bbudget", source.name, re.I) and _SPENT.search(source.name))


def _sentence(text: str, start: int, end: int) -> tuple[int, int]:
    """The whole sentence, on one line, around ``start`` to ``end``."""

    line = text.rfind("\n", 0, start) + 1
    stop = text.rfind(". ", line, start)
    begin = stop + 2 if stop != -1 else line
    after = re.compile(r"\.(?=\s|$)|\n|$").search(text, end)
    finish = after.end() if after and after.group(0) == "." else after.start() if after else end
    return begin, finish


def _read_prose(source: Source, fiscal: int | None, records: Records) -> None:
    text, department = source.text, _department_in_title(source.name)
    if not department:
        return
    lists: dict[tuple[int, int], list[re.Match[str]]] = {}
    for found in _PAIR.finditer(text):
        lists.setdefault(_sentence(text, found.start(), found.end()), []).append(found)
    for (begin, end), pairs in lists.items():
        if text[text.rfind("\n", 0, begin) + 1 :].lstrip().startswith("|"):
            continue  # a table's own row
        lead = text[begin : pairs[0].start()]
        span = Span(source, begin, end)
        labels = {m[1] for m in _QUARTER_LABEL.finditer(text[begin:end])}
        for found in pairs:
            first = _first_is_allocation(found["l1"] or "", found["l2"] or "", lead)
            quarter = Quarter(int(found["y1"] or found["y2"]), int(found["q1"] or found["q2"]))
            if first is None:
                records.problems.append((source, department, fiscal, quarter.label, NO_ORDER))
                continue
            said = found["l1"] or found["l2"] or lead
            amounts = [checked.written(text, *found.span(g)) for g in ("a", "b")]
            allocated, spent = amounts if first else reversed(amounts)
            quote = (
                span
                if end - begin <= _MAX_QUOTE
                else checked.trimmed(source, found.start(), found.end())
            )
            _add(
                records,
                Entry(
                    source,
                    department,
                    fiscal,
                    quarter,
                    allocated,
                    spent,
                    _spend(said, lead),
                    (quote,),
                ),
            )
        read = {q.group(0) for found in pairs for q in _QUARTER_LABEL.finditer(found.group(0))}
        for label in _QUARTER_LABEL.finditer(text[begin:end]):
            if label.group(0) not in read and labels:
                name = Quarter(int(label["y1"] or label["y2"]), int(label["q1"] or label["q2"]))
                records.problems.append((source, department, fiscal, name.label, MISSING))
    allocated_for_year = _YEAR_ALLOCATED.search(text)
    if fiscal is None or allocated_for_year is None:
        return
    spent_for_year = _YEAR_SPENT.search(text, allocated_for_year.end())
    if spent_for_year is None:
        return
    begin, _ = _sentence(text, allocated_for_year.start(), allocated_for_year.end())
    _, end = _sentence(text, spent_for_year.start(), spent_for_year.end())
    spans = (
        (Span(source, begin, end),)
        if end - begin <= _MAX_QUOTE and "\n\n" not in text[begin:end]
        else (
            Span(source, *_sentence(text, allocated_for_year.start(), allocated_for_year.end())),
            Span(source, *_sentence(text, spent_for_year.start(), spent_for_year.end())),
        )
    )
    called = spent_for_year["label"]
    _add(
        records,
        Entry(
            source,
            department,
            fiscal,
            None,
            checked.written(text, *allocated_for_year.span(1)),
            checked.written(text, *spent_for_year.span("amount")),
            _spend(called, called),
            spans,
        ),
    )


def _spend(said: str, lead: str) -> str:
    return "approved spend" if "approved" in f"{said} {lead}".lower() else "actual spend"


def _first_is_allocation(first: str, second: str, lead: str) -> bool | None:
    """Whether the first amount of a pair is the allocation, by its own words or by the
    words that introduce the list ("allocated then approved"), or None."""

    for one, other in ((first, second), (second, first)):
        if one.strip():
            spent = bool(_SPENT.search(one))
            if other.strip() and bool(_SPENT.search(other)) == spent:
                return None
            return spent == (one is second)
    allocated, spends = _ALLOCATED.search(lead), _SPENT.search(lead)
    if allocated is None or spends is None:
        return None
    return allocated.start() < spends.start()


_COLUMNS = (
    ("spent", re.compile(r"actual|spen[dt]|expens|expenditure|approved spend", re.I)),
    ("allocated", re.compile(r"allocat|budget", re.I)),
    ("currency", re.compile(r"^[ \t]*(?:currency|ccy)\s*$", re.I)),
    ("fiscal", re.compile(r"\bfiscal year\b|^[ \t]*fy\s*$", re.I)),
    ("quarter", re.compile(r"\bquarter\b|\bperiod\b", re.I)),
    ("department", re.compile(r"\b(?:department|dept|unit|team|division|cost cent)", re.I)),
)


def _cells(line: str) -> list[str]:
    return [c.replace("**", "").strip() for c in line.strip().strip("|").split("|")]


def _read_tables(source: Source, fiscal: int | None, records: Records) -> None:
    columns: dict[str, int] = {}
    width, offset = 0, 0
    header: Span | None = None
    stated = _CURRENCY_LINE.search(source.text)
    unit_line = checked.trimmed(source, *_sentence(source.text, *stated.span())) if stated else None
    for line in source.text.splitlines(keepends=True):
        start, offset = offset, offset + len(line)
        if "|" not in line:
            columns = {}
            continue
        cells = _cells(line)
        if not columns:
            found: dict[str, int] = {}
            for i, cell in enumerate(cells):
                name = next((n for n, p in _COLUMNS if p.search(cell)), None)
                if name is not None:
                    found.setdefault(name, i)
            if {"spent", "allocated"} <= found.keys():
                columns, width = found, len(cells)
                header = checked.trimmed(source, start, offset)
            continue
        if len(cells) != width or not any(cells) or set("".join(cells)) <= set("-: "):
            continue
        _read_row(source, fiscal, records, columns, cells, start, offset, header, unit_line)


def _read_row(
    source: Source,
    fiscal: int | None,
    records: Records,
    columns: dict[str, int],
    cells: list[str],
    start: int,
    end: int,
    header: Span | None,
    unit_line: Span | None,
) -> None:
    def cell(name: str) -> str:
        return cells[columns[name]] if name in columns else ""

    department = cell("department") or _department_in_title(source.name)
    if not department or re.fullmatch(r"(?:grand )?totals?|all(?: departments)?", department, re.I):
        return
    if year := re.search(r"(20\d\d)", cell("fiscal")):
        fiscal = int(year[1])
    label = _QUARTER_LABEL.search(cell("quarter"))
    quarter = (
        Quarter(int(label["y1"] or label["y2"]), int(label["q1"] or label["q2"])) if label else None
    )
    if (
        quarter is None
        and "quarter" in columns
        and not re.search(r"total|full year|\bfy\b|fiscal", cell("quarter"), re.I)
    ):
        records.problems.append((source, department, fiscal, cell("quarter"), MISSING))
        return
    spans = [checked.trimmed(source, start, end)]
    amounts = []
    for name in ("allocated", "spent"):
        written = cell(name)
        if AMOUNT.fullmatch(written):
            amounts.append(written)
            continue
        if not re.fullmatch(r"\d[\d,]*(?:\.\d+)?", written):
            amounts.append("")
            continue
        code = re.search(checked.CURRENCY, cell("currency"))
        if code is None and header is not None:
            heading = _cells(header.quote.strip("|"))
            title = heading[columns[name]] if columns[name] < len(heading) else ""
            code = re.search(checked.CURRENCY, title)
            if code is not None:
                spans.append(header)
        if code is None and unit_line is not None:
            code = re.search(checked.CURRENCY, unit_line.quote)
            spans.append(unit_line)
        amounts.append(f"{code.group(0)} {written}" if code else written)
    where = (source, department, fiscal, quarter.label if quarter else "")
    if not all(amounts):
        records.problems.append((*where, MISSING))
        return
    called = _cells(header.quote)[columns["spent"]] if header is not None else ""
    _add(
        records,
        Entry(
            source,
            department,
            fiscal,
            quarter,
            amounts[0],
            amounts[1],
            _spend(called, called),
            tuple(dict.fromkeys(spans)),
        ),
    )


# -- the answer -----------------------------------------------------------------------------

_ARABIC = {
    "engineering": "الهندسة",
    "finance": "المالية",
    "hr": "الموارد البشرية",
    "operations": "العمليات",
    "sales": "المبيعات",
    "marketing": "التسويق",
    "customer support": "دعم العملاء",
    "legal": "الشؤون القانونية",
    "executive management": "الإدارة التنفيذية",
    "it": "تقنية المعلومات",
    "procurement": "المشتريات",
}


def _arabic(department: str) -> str:
    name = _ARABIC.get(key_of(department))
    return f"{name} ({department})" if name else department


@dataclass(frozen=True, slots=True)
class Period:
    """What is compared: a fiscal year of the records, or a calendar year or quarter."""

    english: str
    arabic: str
    fiscal: int | None
    quarters: frozenset[str] | None  # None: every quarter of the fiscal year


def _covers(entry: Entry, period: Period, ranges: dict[int, set[tuple[date, date]]]) -> bool:
    """Whether an entry belongs to the period. A quarter is placed by its own date when the
    records say when the fiscal year runs, not by the title of the record it is in."""

    if entry.quarter is None:
        return period.quarters is None and entry.fiscal == period.fiscal
    if period.quarters is not None:
        return entry.quarter.label in period.quarters
    runs = ranges.get(period.fiscal or 0, set())
    if len(runs) == 1:
        ((start, end),) = runs
        return start <= entry.quarter.start <= end
    return entry.fiscal == period.fiscal


def _period(ask: Ask, records: Records, today: date) -> Period | Said:
    """The period to compare, or why the records do not have it."""

    years = sorted(
        {e.fiscal for e in records.entries if e.fiscal}
        | {fiscal for _, _, fiscal, _, _ in records.problems if fiscal}
    )
    if ask.calendar:
        wanted = {f"{ask.calendar}-Q{n}" for n in ([ask.quarter] if ask.quarter else range(1, 5))}
        have = sorted({e.quarter.label for e in records.entries if e.quarter} & wanted)
        have += sorted({p for _, _, _, p, _ in records.problems if p in wanted} - set(have))
        name = f"{ask.calendar}-Q{ask.quarter}" if ask.quarter else str(ask.calendar)
        if not have:
            return _not_covered(name, name, years)
        if ask.quarter:
            return Period(name, name, None, frozenset(have))
        listed = checked.joined(have)
        return Period(
            f"calendar year {name} ({listed} in the records)",
            f"السنة الميلادية {name} (في السجلات {checked.joined_arabic(have)})",
            None,
            frozenset(have),
        )
    fiscal = ask.fiscal
    if ask.relative and years:
        now = [y for y, runs in records.ranges.items() for a, b in runs if a <= today <= b]
        if not now:
            # The records say when their years run, so the year of today follows from them.
            year = max(records.ranges, default=None)
            runs = records.ranges.get(year or 0, set())
            if year is None or len(runs) != 1:
                return _not_covered(
                    f"the {ask.relative} fiscal year", "السنة المالية المطلوبة", years
                )
            ((start, _),) = runs
            passed = today.year - start.year - ((today.month, today.day) < (start.month, start.day))
            now = [year + passed]
        fiscal = now[0] - (1 if ask.relative == "last" else 0)
    if fiscal is None:
        fiscal = years[-1] if years else None
    if fiscal is None or fiscal not in years:
        name = f"FY{fiscal}" if fiscal else "that fiscal year"
        return _not_covered(name, name if fiscal else "تلك السنة المالية", years)
    runs = records.ranges.get(fiscal, set())
    dates = ""
    arabic_dates = ""
    if len(runs) == 1:
        ((start, end),) = runs
        dates, arabic_dates = f" ({start} to {end})", f" (من {start} إلى {end})"
    english, arabic = f"FY{fiscal}{dates}", f"السنة المالية {fiscal}{arabic_dates}"
    if ask.quarter is None:
        return Period(english, arabic, fiscal, None)
    # "The second quarter of FY2026": the second of the year as the records run it.
    base = Period(english, arabic, fiscal, None)
    labels = sorted(
        {e.quarter.label for e in records.entries if e.quarter and _covers(e, base, records.ranges)}
    )
    if len(labels) != 4:
        return _not_covered(f"quarter {ask.quarter} of FY{fiscal}", f"الربع {ask.quarter}", years)
    label = labels[ask.quarter - 1]
    return Period(
        f"quarter {ask.quarter} of FY{fiscal} ({label})",
        f"الربع {ask.quarter} من السنة المالية {fiscal} ({label})",
        fiscal,
        frozenset([label]),
    )


def _not_covered(english: str, arabic: str, years: list[int]) -> Said:
    listed = [f"FY{y}" for y in years]
    have = f" They cover {checked.joined(listed)}." if listed else ""
    have_arabic = f" وهي تغطي {checked.joined_arabic(listed)}." if listed else ""
    return (
        f"The budget records you can open do not cover {english}.{have}",
        f"سجلات الميزانية المتاحة لك لا تغطي {arabic}.{have_arabic}",
    )


def _named(entries: set[str], words: frozenset[str]) -> set[str] | None:
    """The departments the question names, or None when a word names none of them."""

    chosen = {d for d in entries if d and set(_WORD.findall(d)) <= words}
    left = words - {w for d in chosen for w in _WORD.findall(d)}
    return chosen if chosen and not left else None


def plan(ask: Ask, scan: checked.Scan, today: date) -> Plan | None:
    """The comparison, or None when no readable document is a budget record of what is
    asked: the ordinary search then answers, or finds nothing, as for any question."""

    sources = editions.without_translations(scan.sources)
    kept, aside = editions.standing(sources, today)
    # What was planned or asked for is not what was allocated and spent.
    aside += [s for s in kept if _PLANNED.search(s.name)]
    kept = [s for s in kept if not _PLANNED.search(s.name)]
    records = Records()
    for source in kept:
        read_record(source, records)
    if ask.named:
        keys = {key_of(e.department) for e in records.entries}
        keys |= {key_of(d) for _, d, _, _, _ in records.problems}
        chosen = _named(keys, ask.named)
        if chosen is None:
            return None
        records.entries = [e for e in records.entries if key_of(e.department) in chosen]
        records.problems = [p for p in records.problems if key_of(p[1]) in chosen]
    if not records.entries and not records.problems:
        return None
    period = _period(ask, records, today)
    # Every sentence, note and refusal below says something about these records.
    consulted: tuple[Source | Unread, ...] = (
        *dict.fromkeys(
            [e.source for e in records.entries]
            + [p[0] for p in records.problems]
            + [s for s in aside if _is_record(s)]
        ),
        *scan.unread,
    )
    if not isinstance(period, Period):
        said = checked.both(period, TOO_MANY) if scan.unread else period
        return Plan(
            refusal=(AbstentionCode.NO_SOURCES, "budget_period_absent", said), consulted=consulted
        )
    return replace(_answer(ask, period, records, aside, scan), consulted=consulted)


Slot = tuple[str, str]  # department key, quarter label ("" for the year)


def _settle(entries: list[Entry]) -> tuple[dict[Slot, Entry], dict[Slot, list[Entry]]]:
    """One comparison per department and period. The same amounts in two records count once;
    different ones are a conflict that no rule here may settle."""

    by_slot: dict[Slot, list[Entry]] = {}
    for entry in entries:
        slot = (key_of(entry.department), entry.quarter.label if entry.quarter else "")
        by_slot.setdefault(slot, []).append(entry)
    agreed = {s: found[0] for s, found in by_slot.items() if len({e.amounts for e in found}) == 1}
    return agreed, {s: found for s, found in by_slot.items() if s not in agreed}


def _written(value: Decimal, like: str) -> str:
    """A worked-out amount, with the currency where ``like`` has it."""

    before = re.match(rf"{checked.CURRENCY}\s?", like)
    after = re.search(rf"\s?{checked.CURRENCY}$", like)
    return f"{before.group(0) if before else ''}{value:,.2f}{after.group(0) if after else ''}"


def _overrun(entry: Entry) -> tuple[str, str, Worked]:
    (allocated, _), (spent, _) = entry.amounts
    over = _written(spent - allocated, entry.spent)
    said = "الإنفاق المعتمد" if entry.actual == "approved spend" else "الإنفاق الفعلي"
    return (
        f"{entry.actual} {entry.spent} against an allocation of {entry.allocated}, {over} over",
        f"{said} {entry.spent} مقابل مخصص {entry.allocated}، بزيادة {over}",
        Worked("minus", (entry.spent, entry.allocated), over),
    )


def _spans(entries: list[Entry]) -> tuple[Span, ...]:
    return tuple(dict.fromkeys(s for e in entries for s in e.spans))


def _answer(
    ask: Ask, period: Period, records: Records, aside: list[Source], scan: checked.Scan
) -> Plan:
    inside = [e for e in records.entries if _covers(e, period, records.ranges)]
    agreed, conflicts = _settle(inside)
    problems = [
        p
        for p in records.problems
        if (p[3] in period.quarters if period.quarters is not None else p[2] == period.fiscal)
    ]
    names = {key_of(e.department): e.department for e in reversed(inside)}
    names |= {key_of(p[1]): p[1] for p in problems if key_of(p[1]) not in names}
    unsure = {d for d, q in conflicts if q} | {key_of(p[1]) for p in problems if p[3]}
    order = sorted(names, key=lambda d: names[d].casefold())
    quarters: dict[str, list[Entry]] = {d: [] for d in order}
    for (department, label), entry in sorted(agreed.items()):
        if label:
            quarters[department].append(entry)
    over = {d: [e for e in quarters[d] if e.over] for d in order}
    exceeded = [d for d in order if over[d]]
    if ask.many:
        exceeded.sort(key=lambda d: -len(over[d]))
    within = [d for d in order if quarters[d] and not over[d] and d not in unsure]
    short = {} if period.quarters is not None else _short(order, quarters, conflicts, problems)
    # "No" needs every quarter of every record; an overrun that was found needs only itself.
    known = not (scan.unread or conflicts or problems or short)
    out: list[Statement] = []
    if ask.scope != "year":
        labels = sorted({e.quarter.label for d in exceeded for e in over[d] if e.quarter})
        if ask.many and labels:
            all_over = [e for d in exceeded for e in over[d]]
            yes = len(labels) > 1
            verdict = ("Yes. ", "نعم. ") if yes else ("No. ", "لا. ") if known else ("", "")
            out.append(
                Statement(
                    f"{verdict[0]}In {period.english}, allocations were exceeded in"
                    f" {len(labels)} quarter{'s' if yes else ''}: {checked.joined(labels)}.",
                    _spans(all_over),
                    f"{verdict[1]}في {period.arabic}، تم تجاوز المخصصات في"
                    f" {len(labels)} من أرباع السنة: {checked.joined_arabic(labels)}.",
                )
            )
        for department in exceeded:
            out.append(_over_statement(ask, period, names[department], over[department]))
        if within:
            compared = [(names[d], quarters[d]) for d in within]
            out.append(_within_statement(ask, period, compared, known=known))
        if ask.within and not ask.many:
            out = [*out[len(exceeded) :], *out[: len(exceeded)]]
    if ask.scope != "quarter":
        years = [agreed[d, ""] for d in order if (d, "") in agreed]
        year = _year_statements(ask, period, [(names[key_of(e.department)], e) for e in years])
        out = [*year, *out] if ask.scope == "year" else [*out, *year]
    out += [_conflict(names[d], label, found) for (d, label), found in sorted(conflicts.items())]
    read = [names[d] for d in order]
    notes = [_coverage(period, read, whole=not scan.unread)]
    notes += [_set_aside(source) for source in aside if _is_record(source)]
    gaps = [
        (
            f"I could not compare {names[key_of(p[1])]}{' in ' + p[3] if p[3] else ''}: {p[4][0]}"
            f" (\u201c{p[0].name}\u201d).",
            f"لم أتمكن من مقارنة {_arabic(names[key_of(p[1])])}{' في ' + p[3] if p[3] else ''}:"
            f" {p[4][1]} («{p[0].name}»).",
        )
        for p in problems
    ]
    gaps += [
        (
            f"The records for {checked.joined([names[d] for d in found])} cover only"
            f" {checked.joined(list(covered))} of {period.english}.",
            f"سجلات {checked.joined_arabic([_arabic(names[d]) for d in found])} تغطي فقط"
            f" {checked.joined_arabic(list(covered))} من {period.arabic}.",
        )
        for covered, found in sorted(short.items())
    ]
    gaps += _unequal_totals(period, order, names, quarters, agreed)
    if scan.unread:
        gaps.append(TOO_MANY)
    if not out:
        return Plan(
            refusal=(AbstentionCode.NO_SOURCES, "budget_not_comparable", checked.both(*gaps))
        )
    return Plan(
        tuple(out),
        tuple(notes),
        tuple(gaps),
        stats={
            "records": len({e.source.document_id for e in inside}),
            "departments": len(order),
            "conflicts": len(conflicts),
            "not_compared": len(problems),
            "set_aside": len(aside),
        },
    )


def _short(
    order: list[str],
    quarters: dict[str, list[Entry]],
    conflicts: dict[Slot, list[Entry]],
    problems: list[tuple[Source, str, int | None, str, Said]],
) -> dict[tuple[str, ...], list[str]]:
    """The departments whose records have some quarters of the year and not all four, by the
    quarters they have."""

    out: dict[tuple[str, ...], list[str]] = {}
    for department in order:
        have = {e.quarter.label for e in quarters[department] if e.quarter}
        have |= {q for d, q in conflicts if d == department and q}
        have |= {p[3] for p in problems if key_of(p[1]) == department and p[3]}
        if 0 < len(have) < 4:
            out.setdefault(tuple(sorted(have)), []).append(department)
    return out


TOO_MANY = (
    "I could not read every matching document: there are too many, or one is too long. This is"
    " not a full list.",
    "لم أتمكن من قراءة كل المستندات المطابقة: عددها كبير أو أحدها طويل جدًا، لذلك هذه ليست"
    " قائمة كاملة.",
)


def _over_statement(ask: Ask, period: Period, name: str, over: list[Entry]) -> Statement:
    parts = [_overrun(e) for e in over]
    labels = [e.quarter.label if e.quarter else "" for e in over]
    listed = checked.joined([f"{q} ({p[0]})" for q, p in zip(labels, parts, strict=True)])
    listed_ar = checked.joined_arabic([f"{q} ({p[1]})" for q, p in zip(labels, parts, strict=True)])
    yes = ("Yes. ", "نعم. ") if ask.verdict and len(ask.named) == 1 and not ask.many else ("", "")
    if ask.verdict and len(ask.named) == 1 and ask.within:
        yes = ("No. ", "لا. ")
    return Statement(
        f"{yes[0]}{name} exceeded its allocation in {listed}.",
        _spans(over),
        f"{yes[1]}تجاوز قسم {_arabic(name)} مخصصاته في {listed_ar}.",
        worked=tuple(p[2] for p in parts),
    )


def _within_statement(
    ask: Ask, period: Period, within: list[tuple[str, list[Entry]]], *, known: bool
) -> Statement:
    names = [n for n, _ in within]
    one = len(names) == 1
    no = ("", "")
    if known and ask.verdict and one and ask.named:
        no = ("Yes. ", "نعم. ") if ask.within else ("No. ", "لا. ")
    single = period.quarters is not None and len(period.quarters) == 1
    each = f"in {period.english}" if single else f"in every quarter compared in {period.english}"
    each_ar = f"في {period.arabic}" if single else f"في كل ربع تمت مقارنته في {period.arabic}"
    return Statement(
        f"{no[0]}{checked.joined(names)} stayed within {'its' if one else 'their'} allocation"
        f" {each}.",
        _spans([e for _, entries in within for e in entries]),
        f"{no[1]}لم {'يتجاوز قسم' if one else 'تتجاوز أقسام'}"
        f" {checked.joined_arabic([_arabic(n) for n in names])} المخصصات {each_ar}.",
    )


def _year_statements(ask: Ask, period: Period, years: list[tuple[str, Entry]]) -> list[Statement]:
    out = []
    for name, entry in years:
        if entry.over:
            said, said_ar, worked = _overrun(entry)
            out.append(
                Statement(
                    f"For {period.english} as a whole, {name} exceeded its allocation: {said}.",
                    entry.spans,
                    f"في {period.arabic} ككل، تجاوز قسم {_arabic(name)} مخصصاته: {said_ar}.",
                    worked=(worked,),
                )
            )
    under = [(n, e) for n, e in years if not e.over]
    if under:
        names = [n for n, _ in under]
        out.append(
            Statement(
                f"For {period.english} as a whole, {checked.joined(names)} did not exceed"
                f" {'its' if len(names) == 1 else 'their'} allocation.",
                _spans([e for _, e in under]),
                f"في {period.arabic} ككل، لم يحدث تجاوز للمخصصات في:"
                f" {checked.joined_arabic([_arabic(n) for n in names])}.",
            )
        )
    return out


def _conflict(name: str, label: str, found: list[Entry]) -> Statement:
    when = f" for {label}" if label else " for the year"
    said = "; ".join(
        f"\u201c{e.source.name}\u201d has an allocation of {e.allocated}"
        f" and {e.actual} of {e.spent}"
        for e in found
    )
    said_ar = "؛ ".join(
        f"«{e.source.name}»: المخصص {e.allocated} والإنفاق {e.spent}" for e in found
    )
    return Statement(
        f"The records disagree on {name}{when}, and nothing in them says which one stands, so I"
        f" did not count it: {said}.",
        _spans(found),
        f"السجلات متعارضة بشأن {_arabic(name)}{' في ' + label if label else ''} ولا يوجد فيها ما"
        f" يحدد السجل المعتمد، لذلك لم أحتسبه: {said_ar}.",
    )


def _coverage(period: Period, names: list[str], *, whole: bool) -> Said:
    records = f"{len(names)} department{'s' if len(names) != 1 else ''}"
    which = "you can open" if whole else "I could read"
    which_ar = "المتاحة لك" if whole else "التي تمكنت من قراءتها"
    return (
        f"I compared the budget records {which} for {period.english}, which cover {records}:"
        f" {checked.joined(names)}. A department without a record you can open is not covered.",
        f"قارنت سجلات الميزانية {which_ar} عن {period.arabic}، وعدد الأقسام فيها {len(names)}:"
        f" {checked.joined_arabic([_arabic(n) for n in names])}. لا تشمل الإجابة أي قسم ليس له سجل"
        " متاح لك.",
    )


def _set_aside(source: Source) -> Said:
    return (
        f"I did not use \u201c{source.name}\u201d: it is a draft, a plan, superseded, not yet in"
        " effect or an older version.",
        f"لم أستخدم «{source.name}» لأنه مسودة أو خطة أو ملغى أو لم يبدأ سريانه أو إصدار أقدم.",
    )


def _unequal_totals(
    period: Period,
    order: list[str],
    names: dict[str, str],
    quarters: dict[str, list[Entry]],
    agreed: dict[Slot, Entry],
) -> list[Said]:
    """Records whose four quarters do not add up to the year they state."""

    out: list[Said] = []
    for department in order:
        year = agreed.get((department, ""))
        parts = quarters[department]
        if year is None or len(parts) != 4 or period.quarters is not None:
            continue
        units = {unit for e in [*parts, year] for _, unit in e.amounts}
        sums = [sum(e.amounts[i][0] for e in parts) for i in (0, 1)]
        if len(units) == 1 and sums != [year.amounts[0][0], year.amounts[1][0]]:
            out.append(
                (
                    f"The quarters of {names[department]} do not add up to the yearly totals its"
                    " record states.",
                    f"مجموع أرباع {_arabic(names[department])} لا يساوي الإجمالي السنوي المذكور في"
                    " السجل.",
                )
            )
    return out
