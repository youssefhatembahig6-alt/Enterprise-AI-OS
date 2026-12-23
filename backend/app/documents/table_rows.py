"""Rows of uploaded tables, read from the stored text (plan PR 8).

A CSV or Excel file is stored as text, one line per row with " | " between the cells. That
is what a citation opens, and a model that tidies a row up ("Forklift Kestrel, bay 9") quotes
something the file does not say. Here the stored lines are read back as rows with their
headers, for one question at a time: nothing is stored, and nothing has to be indexed again.

Three kinds of question are answered from them by fixed rules, and only when every word of
the question is understood: what a named row says, the first or last row (of a kind), and the
total of one column. A total covers every row of the table or there is none: a blank amount, a
cell that is not an amount, mixed ways of writing numbers or a table with broken rows refuse
it, currencies are never added together, and the file's own total rows are left out of the
sum. Each answer cites the stored lines, and ``problem`` makes it again from them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import cached_property
from typing import Any
from uuid import UUID

from sqlalchemy import Connection

from app.documents import access, checked, financial_math, language, store
from app.documents.checked import Plan, Said, Source, Span, Statement
from app.reporting.contracts import AbstentionCode

MAX_ROWS = 500  # of a table that is added up
MAX_TABLE_CHARS = 20_000  # it is cited whole
MAX_SAID = 4  # rows one answer names
MAX_NAMED = 6  # files a question back to the employee names

_WORD = re.compile(r"[^\W_]+(?:[-./][^\W_]+)*")
_UNIT = re.compile(r"\(([^)]*)\)")


def _keys(word: str) -> frozenset[str]:
    """The spellings a word is compared by, with its parts ("WA-01": also "wa" and "01")."""

    folded = language.fold(word)
    if language.has_arabic(folded):
        return language.forms(folded)
    whole = language.stem(folded)
    more = {folded[2:]} if re.fullmatch(r"fy\d{4}", folded) else set()
    if len(folded) > 3 and re.search(r"[^su]s$", folded):
        more.add(language.stem(folded[:-1]))  # "centres" is a "centre"
    return frozenset({folded, whole, *more})


# What a word of a question or a header is about, in both languages (folded stems).
_KINDS: dict[str, frozenset[str]] = {
    name: frozenset(k for w in listed.split() for k in _keys(w))
    for name, listed in {
        "money": "cost costs price priced amount value worth paid pay fee charge spend spent"
        " expense تكلفه تكاليف سعر ثمن قيمه مبلغ كلف",
        "buy": "purchase purchased acquisition acquired acquire buying bought buy procurement"
        " شراء اقتناء مشتريات",
        "budget": "budget budgeted allocation allocated ميزانيه موازنه مخصص",
        "place": "where location located locate place site stored kept situated address"
        " اين موقع مكان يقع تقع يوجد توجد عنوان",
        "person": "who whose owner owns owned responsible custodian holder assigned manager"
        " من مسؤول مالك صاحب",
        "date": "when date متي تاريخ",
        "count": "quantity qty count stock units كميه عدد",
        "status": "status state condition حاله",
    }.items()
}
_NUMERIC = frozenset({"money", "budget", "count"})
_FILLER = checked.words(
    "please show tell me give find look up say says state stated states listed list lists"
    " mentioned recorded shown appear appears beside next alongside against all every each any"
    " these those this that current currently exactly get named called item items entry"
    " entries come comes line lines record records cell column row rows read calculate compute"
    " work out together it them they file files sheet sheets spreadsheet worksheet workbook"
    " register table csv excel xlsx document attachment upload uploaded data one ones made"
    " there been be"
)
_FILLER_AR = checked.words(
    language.fold(
        "الملف ملف الجدول جدول الورقة ورقة السجل سجل المذكورة المذكور المدرجة الواردة الموجودة"
        " المسجلة كل جميع هذه هذا في من على ما هو هي كم التي الذي لنا لدينا أعرض اقرأ أوجد احسب"
        " اجمع الصف صف السطر المستند"
    )
)
_TOTAL_WORD = re.compile(
    r"\b(?:total|totals|sum|altogether|combined|overall)\b|\badd(?:ed)?(?:\s+up)?\b"
    r"|(?<!\w)[وب]?(?:ال)?(?:اجمالي|مجموع)(?!\w)",
    re.I,
)
_SPLIT = re.compile(r"\b(?:per|by|each|every)\b|(?<!\w)(?:حسب|لكل)(?!\w)")
_PLACES: dict[str, int] = {"first": 0, "top": 0, "last": -1, "final": -1, "bottom": -1}
_EDGE = re.compile(
    r"\b(first|top|last|final|bottom)\s+(?:([\w-]+)\s+)?(?:row|line|entry|record)\b", re.I
)
_ASKS = re.compile(
    r"^\W*(?:and\s+|please\s+|can\s+you\s+|could\s+you\s+)*(?:what|how\s+(?:much|many)|where|who"
    r"|whose|when|which|locate|find|show|give|tell|read|look\s+up|add|sum|total|calculate"
    r"|compute|on\s+what|at\s+what|in\s+which)\b"
    r"|^\W*(?:ما|ماذا|اين|متي|من|كم|اعرض|اوجد|احسب|اجمع|اقرا|في\s+اي)(?!\w)",
    re.I,
)
# A reason, a rule, a condition or a comparison is not in one row.
_MORE = re.compile(
    r"\b(?:why|how\s+(?:do|does|did|can|should|to|long)|should|must|allowed|policy|rule|if|unless"
    r"|compare|compared|versus|vs|than|between|before|after|average|mean|highest|lowest|most"
    r"|least|cheapest|percent\w*|share|not|except|without|excluding|only)\b|%",
    re.I,
)


@dataclass(frozen=True)
class Row:
    start: int  # in the stored text
    end: int
    cells: tuple[str, ...]

    @cached_property
    def keys(self) -> tuple[frozenset[str], ...]:
        return tuple(_all_keys(cell) for cell in self.cells)


@dataclass(frozen=True)
class Table:
    source: Source
    start: int  # in the stored text
    sheet: str
    caption: str  # lines above the header, which belong to no row
    header: Row
    rows: tuple[Row, ...]
    end: int
    whole: bool  # every line of it was read as a row

    @property
    def at(self) -> dict[str, Any]:
        """Where to read it again."""

        return {"start": self.start, "end": self.end, "sheet": self.sheet}

    @cached_property
    def headers(self) -> tuple[frozenset[str], ...]:
        """The words of each header without its unit in brackets."""

        return tuple(_said_keys(_UNIT.sub(" ", cell)) for cell in self.header.cells)

    @cached_property
    def kinds(self) -> tuple[frozenset[str], ...]:
        """What each column is about. An amount or a count is only where numbers stand."""

        out = []
        for n, cell in enumerate(self.header.cells):
            kinds = {k for w in _split(_UNIT.sub(" ", cell)) for k in _kinds(w)}
            if kinds & _NUMERIC and not _amounts([r.cells[n] for r in self.rows if r.cells[n]]):
                kinds -= _NUMERIC | {"buy"}
            out.append(frozenset(kinds))
        return tuple(out)

    @cached_property
    def about(self) -> frozenset[str]:
        """The words of its file, sheet and headers."""

        said = _all_keys(f"{self.source.name} {self.sheet} {self.caption}")
        return said | frozenset(k for keys in self.headers for k in keys)

    @property
    def name(self) -> str:
        return f"“{self.source.name}”" + (f", sheet “{self.sheet}”" if self.sheet else "")

    @property
    def name_ar(self) -> str:
        return f"«{self.source.name}»" + (f"، ورقة «{self.sheet}»" if self.sheet else "")


def _amounts(values: Sequence[str]) -> bool:
    """Whether most of the values are amounts, so that a blank or a note does not hide a
    column that a total then has to refuse."""

    good = 0
    for value in values:
        try:
            financial_math.column([value])
        except financial_math.NotWorked as exc:
            good += "ambiguous" in str(exc)
        else:
            good += 1
    return good * 2 > len(values)


def _split(text: str) -> list[str]:
    return _WORD.findall(text)


def _all_keys(text: str) -> frozenset[str]:
    parts = [p for w in _split(text) for p in (w, *re.split(r"[-./]", w)) if p]
    return frozenset(k for p in parts for k in _keys(p))


def _said_keys(text: str) -> frozenset[str]:
    return frozenset(k for w in _split(text) for k in _keys(w))


def _kinds(word: str) -> set[str]:
    keys = _keys(word)
    return {name for name, listed in _KINDS.items() if keys & listed}


# -- the stored lines as rows ----------------------------------------------------------------


def _cells(line: str) -> tuple[str, ...]:
    line = line.strip()
    if line.startswith("|") and line.endswith("|") and len(line) > 1:
        line = line[1:-1]  # a Markdown table's border
    return tuple(cell.strip() for cell in line.split("|"))


_RULE = re.compile(r"[\s|:-]*-{2,}[\s|:-]*")


def rows_of(text: str, start: int, end: int) -> tuple[str, Row, tuple[Row, ...], bool] | None:
    """(caption, header, rows, whether every line fitted) of the table at ``start``..``end``.
    None without a header row: a column that has no name cannot be asked about."""

    lines: list[Row] = []
    at = start
    for line in text[start:end].split("\n"):
        if line.strip() and not _RULE.fullmatch(line):
            lead = len(line) - len(line.lstrip())
            lines.append(Row(at + lead, at + len(line.rstrip()), _cells(line)))
        at += len(line) + 1
    for n, row in enumerate(lines):
        named = [c for c in row.cells if c]
        if len(named) < 2 or len(named) * 2 < len(row.cells):
            continue  # "Asset list 2026 |  |  |": a title over the table
        if any(_number(c) for c in named) or len({c.casefold() for c in named}) < len(named):
            return None
        body = tuple(r for r in lines[n + 1 :] if len(r.cells) == len(row.cells))
        caption = " ".join(c for r in lines[:n] for c in r.cells if c)
        whole = len(body) == len(lines) - n - 1
        return (caption, row, body, whole) if body else None
    return None


def _number(cell: str) -> bool:
    try:
        return bool(financial_math.column([cell]))
    except financial_math.NotWorked as exc:
        return "ambiguous" in str(exc)


def tables(source: Source, chunks: Sequence[store.ChunkRow]) -> list[Table]:
    """The tables of a file that is nothing but tables. A long one was indexed in parts,
    which stand next to each other in the stored text."""

    if any(c.element_type != "table" for c in chunks):
        return []
    spans: list[tuple[int, int, tuple[str, ...]]] = []
    for c in chunks:
        path = tuple(c.heading_path)
        if spans and spans[-1][2] == path and c.char_start - spans[-1][1] <= 1:
            spans[-1] = (spans[-1][0], c.char_end, path)
        else:
            spans.append((c.char_start, c.char_end, path))
    read = (_table(source, start, end, path[-1] if path else "") for start, end, path in spans)
    return [table for table in read if table is not None]


def _table(source: Source, start: int, end: int, sheet: str) -> Table | None:
    found = rows_of(source.text, start, end)
    if found is None:
        return None
    caption, header, rows, whole = found
    return Table(source, start, sheet, caption, header, rows, end, whole)


# -- the question ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Asked:
    form: str  # "row", "edge" or "total"
    words: tuple[str, ...]  # what the table has to know, in order
    place: int = 0  # of an edge row: the first or the last one


_FILE = re.compile(
    r"\b(?:sheets?|spreadsheets?|worksheets?|workbooks?|csv|excel|xlsx)\b"
    r"|\b(?:asset|equipment|inventory|stock)\s+(?:register|list|file|table)\b"
    r"|\b(?:in|of|from)\s+(?:the|this|that|our|my)\s+(?:[\w-]+\s+){0,4}(?:file|table|register|list)\b"
    r"|\b(?:row|column|cell)s?\b",
    re.I,
)
_BESIDE = re.compile(
    r"\b(?:appears?|stands?|is|shown|listed)\s+(?:beside|next\s+to|against)\b", re.I
)
# Questions with their own handler: orders and sales are read from the sales data.
_ELSEWHERE = re.compile(
    r"\b(?:sales|sold|revenue|orders?|invoices?|receivables?|contracts?|repositor(?:y|ies)|code"
    r"|function|commit|class)\b",
    re.I,
)


def asked(question: str) -> Asked | None:
    """What a question wants of a table, or None. Whether a table knows its words is decided
    with the table."""

    text = " ".join(language.fold(question).split())
    if not _ASKS.match(text) or _MORE.search(text) or len(text) > 200:
        return None
    place = 0
    if edge := _EDGE.search(text):
        form, place = "edge", _PLACES[edge.group(1)]
        text = f"{text[: edge.start()]} {edge.group(2) or ''} {text[edge.end() :]}"
    elif _TOTAL_WORD.search(text):
        if _SPLIT.search(text):
            return None  # "total cost per location": not one sum
        form, text = "total", _TOTAL_WORD.sub(" ", text)
    else:
        form = "row"
    how_many = re.search(r"\bhow\s+many\b|(?<!\w)كم\s+عدد(?!\w)", text)
    if form == "row" and how_many:
        return None  # "How many assets do we have?" counts rows
    # "How much did the company pay": an amount, and who asks.
    text = re.sub(r"\bhow\s+much\b", " cost " if form == "row" else " ", text)
    text = re.sub(r"\b(?:the|our)\s+company\b", " ", text)
    kept = []
    for word in _split(text):
        plain = word in language.STOPWORDS or word in _FILLER or word in _FILLER_AR
        if _kinds(word) or not plain:
            kept.append(word)
    return Asked(form, tuple(kept), place) if kept or form == "edge" else None


def recognised(question: str) -> bool:
    """Whether the words alone say that a table of a file is asked about."""

    want = asked(question)
    if want is None or _ELSEWHERE.search(question):
        return False
    if want.form == "edge":
        return True
    kinds = {k for w in want.words for k in _kinds(w)}
    if want.form == "total":
        return bool(kinds & _NUMERIC and _FILE.search(question))
    return bool(kinds) and bool(_FILE.search(question) or _BESIDE.search(question))


@dataclass(frozen=True)
class _Read:
    """How one table understands the question."""

    columns: tuple[int, ...]  # asked about
    rest: tuple[str, ...]  # words that have to stand in a row


def _read(table: Table, words: Sequence[str]) -> _Read | None:
    """The columns the words name, and the words that are left for a row. None when a word
    names a kind of column that the table has none of, or several of."""

    left = list(words)
    columns: list[int] = []
    naming: list[int] = []  # "the cost centre Harbour Larch": names the row, asks nothing
    names = {
        k
        for row in table.rows
        for n, keys in enumerate(row.keys)
        if _naming(table, n)
        for k in keys
    }

    def says(word: str, header: frozenset[str], kinds: frozenset[str]) -> bool:
        return bool(_keys(word) & header) or bool(_kinds(word) & kinds)

    # Whole headers first ("purchase price" is the Purchase cost), the longest one first.
    sizes = [len(_split(_UNIT.sub(" ", c))) for c in table.header.cells]
    for n in sorted(range(len(sizes)), key=lambda n: -sizes[n]):
        parts = _split(_UNIT.sub(" ", table.header.cells[n]))
        used: list[str] = []
        for part in parts:
            kinds = frozenset(_kinds(part)) & table.kinds[n]
            hit = next((w for w in left if w not in used and says(w, _keys(part), kinds)), None)
            if hit is None:
                break
            used.append(hit)
        if parts and len(used) == len(parts):
            (naming if _naming(table, n) else columns).append(n)
            left = [w for w in left if w not in used]
    for word in list(left):
        wanted = _kinds(word)
        if not wanted:
            continue
        if any(wanted & table.kinds[n] for n in columns):
            left.remove(word)  # "how much did it cost": both words mean the column found
            continue
        if _keys(word) & names:
            continue  # "Value Street depot": a name, looked for in the rows below
        fits = [n for n, kinds in enumerate(table.kinds) if wanted & kinds]
        if len(fits) != 1:
            return None
        columns += fits
        left.remove(word)
    return _Read(tuple(columns or naming), tuple(left))


def _naming(table: Table, n: int) -> bool:
    """Whether column ``n`` names what its row is about, unlike a place or a state."""

    if table.kinds[n] or not table.header.cells[n]:
        return False
    unit = _said_keys(table.header.cells[n]) & {"currency", "unit", "type", "category", "note"}
    return not unit and any(row.cells[n] and not _number(row.cells[n]) for row in table.rows)


def _matching(table: Table, read: _Read) -> list[tuple[int, tuple[int, ...]]]:
    """The rows that have every word left, one of them in a column that names the row and
    none in a column that is asked about. With each, the columns to show: "the bay and the
    price of the forklift" finds "bay" in its location, which then belongs in the answer."""

    out = []
    for index, row in enumerate(table.rows):
        named, shown = False, list(read.columns)
        for word in read.rest:
            keys = _keys(word)
            own = [n for n, cell in enumerate(row.keys) if keys & cell and n not in read.columns]
            if not own and not keys & table.about:
                break
            if any(_naming(table, n) for n in own):
                named = True
            else:
                shown += own
        else:
            if named:
                out.append((index, tuple(sorted(set(shown)))))
    return out


# -- what is said ----------------------------------------------------------------------------


class NotAdded(Exception):
    """Why a column has no total, as the employee is told it."""

    def __init__(self, english: str, arabic: str) -> None:
        super().__init__(english)
        self.said: Said = (english, arabic)


def _isolated(value: str) -> str:
    """Left to right, so a value is not reordered inside the Arabic line."""

    return value if language.has_arabic(value) else f"\u2066{value}\u2069"


_CURRENCY_HEADERS = frozenset(map(language.fold, ("currency", "ccy", "curr", "العملة", "عملة")))


def _currency_column(table: Table) -> int | None:
    found = [
        n for n, c in enumerate(table.header.cells) if language.fold(c).strip() in _CURRENCY_HEADERS
    ]
    return found[0] if len(found) == 1 else None


def _value(table: Table, row: Row, n: int) -> str:
    """The cell as stored, with its row's currency when that has a column of its own."""

    unit = _currency_column(table)
    if unit is None or unit == n or not table.kinds[n] & {"money", "budget"}:
        return row.cells[n]
    return f"{row.cells[n]} {row.cells[unit]}".strip()


def _name_of(table: Table, row: Row) -> str:
    """What the row is about: its name rather than its code ("WA-01"), when it has both."""

    names = [n for n in range(len(row.cells)) if _naming(table, n) and row.cells[n]]
    if not names:
        return next((c for c in row.cells if c), "")
    codes = all(re.fullmatch(r"\S*\d\S*", r.cells[names[0]]) for r in table.rows)
    return row.cells[names[1] if codes and len(names) > 1 else names[0]]


def _row_said(table: Table, index: int, columns: Sequence[int], place: str) -> Statement | None:
    """One row: what it is about, then the asked columns, or all of them. None when the file
    leaves an asked one blank."""

    row, name = table.rows[index], _name_of(table, table.rows[index])
    shown = [n for n in dict.fromkeys(columns) if row.cells[n] != name]
    if not columns:
        unit = _currency_column(table)
        amounts = any(kinds & {"money", "budget"} for kinds in table.kinds)
        shown = [
            n
            for n, c in enumerate(row.cells)
            if c and c != name and not (n == unit and amounts)  # said with the amount
        ]
    if not shown or not name or any(not row.cells[n] for n in shown):
        return None
    facts = [(table.header.cells[n], _value(table, row, n)) for n in shown]
    english = "; ".join(f"{h}: {v}" for h, v in facts)
    arabic = "؛ ".join(f"{_isolated(h)}: {_isolated(v)}" for h, v in facts)
    before = {
        "first": ("the first such row of ", "أول صف مطابق في "),
        "last": ("the last such row of ", "آخر صف مطابق في "),
    }
    where, where_ar = before.get(place, ("", ""))
    return Statement(
        text=f"{name}: {english} ({where}{table.name}).",
        arabic=f"{_isolated(name)}: {arabic} ({where_ar}{table.name_ar}).",
        spans=(
            Span(table.source, row.start, row.end),
            Span(table.source, table.header.start, table.header.end),
        ),
        rows={**table.at, "form": "row", "row": index, "columns": list(columns), "place": place},
    )


_OWN_TOTAL = re.compile(
    r"(?P<part>sub[- ]?)?(?:grand\s+)?totals?(?:\s+(?:cost|costs|amount|value|price|budget|usd|egp"
    r"|eur|sar|aed))?\s*:?|(?:ال)?(?:اجمالي|مجموع)(?:\s+(?P<part_ar>فرعي|الفرعي|جزيي|الجزيي)"
    r"|\s+(?:الكلي|العام|التكلفه|المبلغ))?\s*:?"
)
_LIKE_TOTAL = re.compile(r"(?:sub[- ]?|grand\s+)?totals?\b|(?:ال)?(?:اجمالي|مجموع)(?!\w)")
# "Unit price", "Rate per day": such amounts are not parts of one sum.
_PER_ONE = re.compile(
    r"\b(?:unit|per|each|rate|average|avg|percent\w*|share|cumulative|running|balance)\b|%"
    r"|(?<!\w)(?:الوحده|معدل|متوسط|نسبه|تراكمي)(?!\w)"
)


def _parts(table: Table) -> tuple[list[Row], list[Row]]:
    """The rows to add up, and the file's own total rows among them, which would count
    everything twice."""

    body: list[Row] = []
    own: list[Row] = []
    for row in table.rows:
        first = next((c for c in row.cells if c), "")
        label = " ".join(language.fold(first).split())
        if _OWN_TOTAL.fullmatch(label):
            own.append(row)
        elif _LIKE_TOTAL.match(label):
            raise NotAdded(
                f"I can't add up {table.name}: the row “{first}” may be a total itself.",
                f"لا يمكنني جمع {table.name_ar}: قد يكون الصف «{first}» إجماليًا في ذاته.",
            )
        else:
            body.append(row)
    return body, own


def _units(table: Table, n: int, rows: Sequence[Row], cells: Sequence[str]) -> list[str]:
    """The currency of each row: in the cell, in a column of its own or in the header."""

    column = _currency_column(table)
    header = " ".join(re.findall(checked.CURRENCY, table.header.cells[n]))
    in_header = financial_math.unit_of(header) if header else ""
    units = []
    for row, cell in zip(rows, cells, strict=True):
        said = {cell} if cell else set()
        if column is not None and row.cells[column]:
            said.add(financial_math.unit_of(row.cells[column]))
        if in_header:
            said.add(in_header)
        if len(said) > 1 or "%" in said:
            raise NotAdded(
                f"I can't add up {table.name}: the row “{_name_of(table, row)}” has an unclear"
                " unit.",
                f"لا يمكنني جمع {table.name_ar}: وحدة الصف «{_name_of(table, row)}» غير واضحة.",
            )
        units.append(said.pop() if said else "")
    if "" in units and any(units):
        row = rows[units.index("")]
        raise NotAdded(
            f"I can't add up {table.name}: the row “{_name_of(table, row)}” states no currency.",
            f"لا يمكنني جمع {table.name_ar}: الصف «{_name_of(table, row)}» لا يذكر العملة.",
        )
    return units


def _total_said(table: Table, n: int) -> list[Statement]:
    """The exact sum of column ``n`` over every row, once per currency."""

    header = table.header.cells[n]
    size = table.end - table.header.start
    if not table.whole or len(table.rows) > MAX_ROWS or size > MAX_TABLE_CHARS:
        why = (
            ("is too long", "أطول من الحد المتاح")
            if table.whole
            else ("has rows that don't fit its columns", "يحتوي على صفوف لا تطابق أعمدته")
        )
        raise NotAdded(
            f"I can't add up {table.name}: it {why[0]}.",
            f"لا يمكنني جمع {table.name_ar}: {why[1]}.",
        )
    if _PER_ONE.search(language.fold(header)):
        raise NotAdded(
            f"I can't add up “{header}” in {table.name}: its amounts are not parts of one total.",
            f"لا يمكنني جمع «{header}» في {table.name_ar}: مبالغه ليست أجزاء من إجمالي واحد.",
        )
    body, own = _parts(table)
    if blank := [r for r in body if not r.cells[n]]:
        name = _name_of(table, blank[0])
        raise NotAdded(
            f"I can't add up “{header}” in {table.name}: the row “{name}” has no amount.",
            f"لا يمكنني جمع «{header}» في {table.name_ar}: الصف «{name}» بلا مبلغ.",
        )
    try:
        figures = financial_math.column([r.cells[n] for r in [*body, *own] if r.cells[n]])
    except financial_math.NotWorked as exc:
        raise NotAdded(
            f"I can't add up “{header}” in {table.name}: {exc}.",
            f"لا يمكنني جمع «{header}» في {table.name_ar}: بعض خلاياه لا تُقرأ كمبالغ واضحة.",
        ) from exc
    if not body:
        raise NotAdded(
            f"{table.name} has only total rows.", f"{table.name_ar} يحتوي على إجماليات فقط."
        )
    values = [f.value for f in figures[: len(body)]]
    units = _units(table, n, body, [f.unit for f in figures[: len(body)]])
    span = Span(table.source, table.header.start, table.end)
    out: list[Statement] = []
    for unit in dict.fromkeys(units):
        mine = [i for i, u in enumerate(units) if u == unit]
        summed = [(body[i], values[i]) for i in mine]
        said = _sum_words(table, header, unit, summed, len(body))
        if len(out) == 0 and len(set(units)) == 1 and (split := _by_status(table, unit, summed)):
            said = (f"{said[0]} {split[0]}", f"{said[1]} {split[1]}")
        out.append(
            Statement(
                text=said[0],
                arabic=said[1],
                spans=(span,),
                rows={**table.at, "form": "total", "column": n, "unit": unit},
            )
        )
    grand = [r for r in own if r.cells[n] and not _is_part(r)]
    if len(grand) == 1 and len(out) == 1:
        stated = figures[[r for r in [*body, *own] if r.cells[n]].index(grand[0])].value
        if stated != (computed := financial_math.total(values)):
            own_total = _money(units[0], stated)
            less = "less" if stated < computed else "more"
            out[0] = replace(
                out[0],
                text=f"{out[0].text} The file's own total row says {own_total}, which is {less}"
                " than its rows add up to.",
                arabic=f"{out[0].arabic} أما صف الإجمالي في الملف نفسه فيذكر"
                f" {_isolated(own_total)}، وهو لا يطابق مجموع الصفوف.",
            )
    return out


def _by_status(
    table: Table, unit: str, rows: Sequence[tuple[Row, Decimal]]
) -> tuple[str, str] | None:
    """The sum for each status, when the rows differ in one: a draft and an approved amount
    are not the same kind of money, and a question may have meant only one of them."""

    found = [n for n, kinds in enumerate(table.kinds) if "status" in kinds]
    if len(found) != 1:
        return None
    sums: dict[str, list[Decimal]] = {}
    for row, value in rows:
        sums.setdefault(row.cells[found[0]] or "—", []).append(value)
    if not 1 < len(sums) <= MAX_NAMED:
        return None
    header = table.header.cells[found[0]]
    each = {k: _money(unit, financial_math.total(v)) for k, v in sums.items()}
    english = "; ".join(f"{k} {each[k]} ({len(v)})" for k, v in sums.items())
    arabic = "؛ ".join(f"{_isolated(k)} {_isolated(each[k])} ({len(v)})" for k, v in sums.items())
    return f"By “{header}”: {english}.", f"حسب «{header}»: {arabic}."


def _is_part(row: Row) -> bool:
    m = _OWN_TOTAL.fullmatch(" ".join(language.fold(next(c for c in row.cells if c)).split()))
    return m is not None and bool(m["part"] or m["part_ar"])


def _money(unit: str, value: Decimal) -> str:
    return f"{unit} {financial_math.grouped(value)}".strip()


def _sum_words(
    table: Table, header: str, unit: str, rows: Sequence[tuple[Row, Decimal]], every: int
) -> tuple[str, str]:
    """The total in words, with what a reader has to know about it."""

    said = _money(unit, financial_math.total([v for _, v in rows]))
    count = f"{len(rows)} rows" if len(rows) != 1 else "1 row"
    if len(rows) < every:
        count, count_ar = f"the {count} in {unit}", f"{len(rows)} من الصفوف بعملة {_isolated(unit)}"
    else:
        count, count_ar = (
            f"all {count}" if len(rows) > 1 else count,
            f"كل الصفوف وعددها {len(rows)}",
        )
    english = f"“{header}” in {table.name} adds up to {said} ({count})."
    arabic = f"مجموع «{header}» في {table.name_ar} هو {_isolated(said)} ({count_ar})."
    if not unit and "money" in {k for w in _split(header) for k in _kinds(w)}:
        english += " The file names no currency."
        arabic += " ولا يذكر الملف العملة."
    seen: dict[tuple[str, ...], list[Decimal]] = {}
    for row, value in rows:
        seen.setdefault(row.cells, []).append(value)
    if repeated := [values for values in seen.values() if len(values) > 1]:
        once = _money(unit, financial_math.total([values[0] for values in seen.values()]))
        extra = sum(len(v) - 1 for v in repeated)
        rows_said = "1 row repeats" if extra == 1 else f"{extra} rows repeat"
        english += f" {rows_said} another one exactly; counting each only once gives {once}."
        arabic += (
            f" توجد صفوف مكررة تمامًا ({extra})، وبحساب كل صف مرة واحدة يكون المجموع"
            f" {_isolated(once)}."
        )
    quantities = [h for i, h in enumerate(table.header.cells) if "count" in table.kinds[i]]
    if quantities and quantities != [header]:
        english += f" Amounts are added as listed, not multiplied by “{quantities[0]}”."
        arabic += f" جُمعت المبالغ كما هي مدرجة دون ضربها في «{quantities[0]}»."
    return english, arabic


def problem(planned: dict[str, Any], title: str, found: store.TextRow) -> str | None:
    """Why a sentence made from rows does not follow from the stored text as it is now, or
    None. The rows are read again from that text and the sentence is made again from them."""

    at = planned["rows"]
    source = Source(
        document_id=found.document_id,
        title=title,
        version=found.version,
        generation=found.generation,
        text=found.canonical_text,
        text_sha256=found.text_sha256,
    )
    again: list[Statement | None] = []
    if (table := _table(source, at["start"], at["end"], at["sheet"])) is not None:
        if at["form"] == "row" and at["row"] < len(table.rows):
            again = [_row_said(table, at["row"], at["columns"], at["place"])]
        elif at["form"] == "total":
            try:
                again = [s for s in _total_said(table, at["column"]) if s.rows == at]
            except NotAdded:
                again = []
    same = [s.text for s in again if s is not None] == [planned["text"]]
    return None if same else "the rows do not say this"


# -- a row that a model tidied up --------------------------------------------------------------

_TOKEN = re.compile(r"\d[\d.,]*\d|[^\W_]+")
_JOINING = checked.words("and the is at for in of its it a an costs cost located")


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(language.fold(text))


def bind(quote: str, passage: dict[str, Any]) -> tuple[tuple[int, int], str] | None:
    """The stored row a quote was made from, with its headers, when a model wrote "Forklift
    Kestrel, bay 9, USD 14,820.50" for a line of cells: everything in the quote is a whole
    cell or a header of exactly one row, two cells or more. The stored row is then what is
    cited and checked. None for anything else: a quote is never made to fit."""

    text, before = passage["span_text"], passage.get("prefix") or ""
    found = rows_of(text, 0, len(text))
    header, rows = (found[1], found[2]) if found is not None else (None, ())
    if above := [line for line in before.split("\n") if "|" in line]:
        header = Row(0, 0, _cells(above[0]))  # repeated for a later part of a long table
        rows = tuple(
            Row(m.start(), m.end(), _cells(m.group(0)))
            for m in re.finditer(r"[^\n]*\S", text)
            if not _RULE.fullmatch(m.group(0))
        )
    if header is None:
        return None
    said = _tokens(quote)
    names = [_tokens(_UNIT.sub(" ", cell)) for cell in header.cells]
    fits: list[tuple[tuple[int, int], str]] = []
    for row in rows:
        if len(row.cells) != len(header.cells):
            continue
        left = " ".join(["", *said, ""])
        cells = 0
        for cell in sorted(row.cells, key=len, reverse=True):
            if (tokens := _tokens(cell)) and (whole := " ".join(["", *tokens, ""])) in left:
                left = left.replace(whole, " \u241f ", 1)
                cells += 1
        for tokens in sorted(names, key=len, reverse=True):
            if tokens:
                left = left.replace(" ".join(["", *tokens, ""]), " \u241f ", 1)
        rest = [t for t in left.split() if t != "\u241f" and t not in _JOINING]
        if cells >= 2 and not rest:
            view = "; ".join(
                f"{h}: {c}" for h, c in zip(header.cells, row.cells, strict=True) if h and c
            )
            fits.append(((row.start, row.end), view))
    return fits[0] if len(fits) == 1 else None


# -- planning --------------------------------------------------------------------------------


def _patterns(words: Sequence[str]) -> tuple[str, ...]:
    """One pattern that a file with an answer matches: any of the words, or for a kind of
    column any word for it."""

    keys = {k for w in words for k in _keys(w)}
    keys |= {k for w in words for kind in _kinds(w) for k in _KINDS[kind]}
    return (rf"\m(?:{'|'.join(sorted(map(re.escape, keys)))})",) if keys else ()


def plan(
    conn: Connection,
    user_id: UUID,
    elig: access.Eligibility,
    question: str,
    original: str | None = None,
) -> tuple[Plan, checked.Scan] | None:
    """What the readable table files answer, or None: then nothing changes for the question."""

    want, own = asked(question), asked(original) if original else None
    if want is None and own is None:
        return None
    files = [
        i
        for i in store.table_files(conn, elig.point_ids)
        if i in elig.candidates and elig.candidates[i].required_dataset_id is None
    ]
    words = [*(want.words if want else ()), *(own.words if own else ())]
    scan = checked.read(conn, user_id, tuple(files), _patterns(words)) if files else checked.Scan()
    if not scan.sources:
        return None
    parts = store.document_chunks(conn, {s.document_id: s.generation for s in scan.sources})
    found = [t for s in scan.sources for t in tables(s, parts.get(s.document_id, []))]
    pairs = [
        (table, ask)
        for table in found
        if (ask := own if own and language.is_arabic(table.source.text) else want) is not None
    ]
    forms = {ask.form for _, ask in pairs}
    if forms == {"total"}:
        result = _plan_total(pairs)
    elif forms == {"edge"}:
        result = _plan_edge(pairs)
    elif forms == {"row"}:
        result = _plan_rows(pairs)
    else:
        result = None
    return (result, scan) if result is not None else None


def _stats(form: str, tables_: Sequence[Table]) -> dict[str, Any]:
    return {"method": "table_rows", "form": form, "tables": len(tables_)}


def _plan_rows(pairs: Sequence[tuple[Table, Asked]]) -> Plan | None:
    said: dict[str, Statement] = {}
    used: list[Table] = []
    repeated = 0
    for table, ask in pairs:
        read = _read(table, ask.words)
        if read is None or not read.columns or not read.rest:
            continue
        rows = _matching(table, read)
        for index, columns in rows:
            statement = _row_said(table, index, columns, "")
            if statement is None:
                return None  # the file leaves it blank: other sources may state it
            repeated += statement.text in said
            said.setdefault(statement.text, statement)
        used += [table] if rows else []
    if not said or len(said) > MAX_SAID:
        return None
    notes: list[Said] = []
    if len(said) > 1:
        notes.append(
            (f"{len(said)} rows match the question.", f"هناك {len(said)} صفوف تطابق السؤال.")
        )
    if repeated:
        notes.append(("The same row is listed more than once.", "الصف نفسه مدرج أكثر من مرة."))
    return Plan(
        statements=tuple(said.values()),
        notes=tuple(notes),
        stats=_stats("row", used),
        consulted=tuple(dict.fromkeys(t.source for t in used)),
    )


def _which(form: str, tables_: Sequence[Table]) -> Plan:
    """Several files fit: the employee says which one, and nothing is guessed."""

    sources = list(dict.fromkeys(t.source for t in tables_))
    names = [f"“{s.name}”" for s in sources[:MAX_NAMED]]
    names_ar = [f"«{s.name}»" for s in sources[:MAX_NAMED]]
    more = len(sources) > MAX_NAMED
    return Plan(
        refusal=(
            AbstentionCode.CLARIFICATION_NEEDED,
            "several_files",
            (
                f"Which file do you mean? {checked.joined(names)}{' and others' if more else ''}"
                " could each answer this. Ask again with the name of the file.",
                f"أي ملف تقصد؟ يمكن أن يجيب عن هذا أكثر من ملف: {checked.joined_arabic(names_ar)}"
                f"{' وغيرها' if more else ''}. اسأل مرة أخرى مع ذكر اسم الملف.",
            ),
        ),
        stats=_stats(form, tables_),
        consulted=tuple(sources),
    )


def _plan_total(pairs: Sequence[tuple[Table, Asked]]) -> Plan | None:
    fits: list[tuple[Table, int]] = []
    for table, ask in pairs:
        read = _read(table, ask.words)
        if read is None:
            continue
        numeric = [n for n in read.columns if table.kinds[n] & _NUMERIC]
        # A word the file, its sheet and its headers do not have may ask for some rows only.
        if len(numeric) == 1 and all(_keys(w) & table.about for w in read.rest):
            fits.append((table, numeric[0]))
    if not fits:
        return None
    found = [t for t, _ in fits]
    if len({t.source for t in found}) > 1 or len(fits) > MAX_SAID:
        return _which("total", found)
    statements: list[Statement] = []
    try:
        for table, n in fits:
            statements += _total_said(table, n)
    except NotAdded as exc:
        return Plan(
            refusal=(AbstentionCode.VERIFICATION_FAILED, "column_not_added", exc.said),
            stats=_stats("total", found),
            consulted=(table.source,),
        )
    notes: list[Said] = []
    if len(statements) > len(fits):
        notes.append(
            (
                "Amounts in different currencies are not added together.",
                "لا تُجمع المبالغ بعملات مختلفة معًا.",
            )
        )
    if len(fits) > 1:
        notes.append(("Each sheet is added up on its own.", "جُمعت كل ورقة على حدة."))
    return Plan(
        statements=tuple(statements),
        notes=tuple(notes),
        stats=_stats("total", found),
        consulted=(found[0].source,),
    )


def _plan_edge(pairs: Sequence[tuple[Table, Asked]]) -> Plan | None:
    fits: list[tuple[Table, int, str]] = []
    for table, ask in pairs:
        # "approved" has to stand in the rows; "of the budgets file" names the file.
        some = [w for w in ask.words if not _keys(w) & table.about or _in_cells(table, w)]
        if any(not _in_cells(table, w) for w in some):
            continue
        rows = [
            i
            for i, row in enumerate(table.rows)
            if all(any(_keys(w) & cell for cell in row.keys) for w in some)
        ]
        if rows:
            fits.append((table, rows[ask.place], "last" if ask.place else "first"))
    if not fits:
        return None
    if len(fits) > 1:
        return _which("edge", [t for t, *_ in fits])
    ((table, index, place),) = fits
    statement = _row_said(table, index, (), place)
    if statement is None:
        return None
    return Plan(statements=(statement,), stats=_stats("edge", [table]), consulted=(table.source,))


def _in_cells(table: Table, word: str) -> bool:
    keys = _keys(word)
    return any(keys & cell for row in table.rows for cell in row.keys)
