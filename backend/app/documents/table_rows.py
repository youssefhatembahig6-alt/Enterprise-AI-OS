"""Rows of uploaded tables, read from the stored text (plan PR 8).

A CSV or Excel file is stored as text, one line per row with " | " between the cells. That
is what a citation opens, and a model that tidies a row up ("Forklift Kestrel, bay 9") quotes
something the file does not say. Here the stored lines are read back as rows with their
headers, for one question at a time: nothing is stored, and nothing has to be indexed again.

Three kinds of question are answered from them by fixed rules, and only when every word of
the question is understood: what a named row says, the first or last row (of a kind), and the
total of one column. A total covers every row of the table or there is none: a blank amount, a
cell that is not an amount, mixed ways of writing numbers or a table with broken rows refuse
it, currencies are never added together, and rows that add up others (``table_totals``) are
left out of the sum. A header like "Cost (USD thousands)" gives its amounts their currency and
size. Each answer cites the stored lines, and ``problem`` makes it again from them.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import cached_property
from typing import Any
from uuid import UUID

from sqlalchemy import Connection

from app.documents import access, checked, financial_math, language, store, table_totals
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
        " expense how-much تكلفه تكاليف سعر ثمن قيمه مبلغ كلف كلفت",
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
_MONEY = frozenset({"money", "budget"})


def _listed(words: str) -> frozenset[str]:
    return frozenset(k for w in words.split() for k in _keys(w))


# Words of one kind that are the same name of a column, in both languages. "Cost" and "Price"
# are two names: one stands for the other only where a table has a single column of the kind.
_COST = _listed("cost costs paid pay spend spent expense تكلفه تكاليف كلف كلفت")
_NEUTRAL = tuple(map(_listed, ("price priced سعر ثمن", "amount مبلغ", "value worth قيمه")))
_NAMES = (
    _COST,
    *_NEUTRAL,
    *map(
        _listed,
        (
            "fee charge",
            "budget budgeted ميزانيه موازنه",
            "allocation allocated مخصص",
            "location located locate موقع",
            "place مكان",
            "address عنوان",
            "owner owns owned مالك صاحب",
            "custodian holder",
            "responsible مسؤول",
            "quantity qty كميه",
            "count عدد",
            "status حاله",
        ),
    ),
)
# Of these, each that is said asks for a column of its own.
_MEASURES = _listed("cost costs price fee تكلفه تكاليف سعر ثمن")
# What tells two columns of one kind apart: a selling price is no purchase price.
_SENSES = {
    "buy": _KINDS["buy"],
    "sell": _listed("sell selling sells sold sale sales resale بيع مبيع مبيعات"),
    "unit": _listed("unit وحده قطعه"),
    "total": _listed("total اجمالي"),
}
# An amount of its own beside the price of a thing.
_EXTRA = _listed(
    "shipping delivery freight tax vat discount insurance maintenance repair service"
    " installation handling شحن توصيل ضريبه خصم تامين صيانه تركيب"
)
_WITH = re.compile(
    r"\b(?:incl\w*|excl\w*|with|without|before|after|plus)\b|(?<!\w)(?:شامل\w*|قبل|بعد|بدون|مع)(?!\w)"
)
# A column that is called nothing but a total.
_TOTALS = _listed("total totals subtotal اجمالي مجموع")
_ONLY_TOTAL = _listed("total totals subtotal grand line net gross اجمالي مجموع كلي")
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
_PER_UNIT = re.compile(r"\bper\s+(?:unit|item|piece|one|each)\b|(?<!\w)لكل\s+(?:وحده|قطعه)(?!\w)")
# "The total cost" may be the name of a column; "the total of the costs" is not.
_TOTAL_NAME = re.compile(
    r"\btotal\s+(?!(?:of|for|in|from|up|across|the|all|every|each|these|this|that|to|is|was)\b)\w"
    r"|(?<!\w)(?:ال)?اجمالي\s+(?!(?:عمود|كل|جميع|في)(?!\w))\w"
)
_TOTAL_COLUMN = re.compile(r"\btotal\s+column\b|(?<!\w)عمود\s+(?:ال)?(?:اجمالي|مجموع)(?!\w)")
_COLUMN = re.compile(r"\bcolumn\b|(?<!\w)(?:ال)?عمود(?!\w)")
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
    def parts(self) -> tuple[tuple[str, ...], ...]:
        """The words of each header that a question has to have to name it in full."""

        return tuple(_header_words(cell)[0] for cell in self.header.cells)

    @cached_property
    def kinds(self) -> tuple[frozenset[str], ...]:
        """What each column is about. An amount or a count is only where numbers stand."""

        numbers = [_amounts([r.cells[n] for r in self.rows if r.cells[n]]) for n in self.places]
        out: list[set[str]] = []
        for parts, amounts in zip(self.parts, numbers, strict=True):
            kinds = {k for w in parts for k in _kinds(w)}
            if kinds & _NUMERIC and not amounts:
                kinds -= _NUMERIC | {"buy"}
            if kinds & _MONEY:
                kinds.discard("count")  # a unit price counts nothing
            out.append(kinds)
        if any("money" in kinds for kinds in out):
            for n in self.places:
                if numbers[n] and not out[n] and self.only_total(n):
                    out[n].add("money")  # "Price | Quantity | Total"
        return tuple(map(frozenset, out))

    @property
    def places(self) -> range:
        return range(len(self.header.cells))

    def per_one(self, n: int) -> bool:
        """Whether the amounts of a column are each for one of something, or a share."""

        return bool(_PER_ONE.search(_plain(self.header.cells[n])))

    def only_total(self, n: int) -> bool:
        parts = self.parts[n]
        return any(_keys(p) & _TOTALS for p in parts) and all(_keys(p) & _ONLY_TOTAL for p in parts)

    @cached_property
    def about(self) -> frozenset[str]:
        """The words of its file, sheet and headers."""

        return self.titled | frozenset(k for keys in self.headers for k in keys)

    @cached_property
    def titled(self) -> frozenset[str]:
        """The words of its file, its sheet and the lines above it."""

        return _all_keys(f"{self.source.name} {self.sheet} {self.caption}")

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
        except financial_math.NotWorked:
            good += financial_math.meant_as_number(value)
        else:
            good += 1
    return good * 2 > len(values)


def _split(text: str) -> list[str]:
    return _WORD.findall(text)


def _content(words: Sequence[str]) -> list[str]:
    """The words that say something about a table, of a question as of a header."""

    return [
        w
        for w in words
        if _kinds(w) or not (w in language.STOPWORDS or w in _FILLER or w in _FILLER_AR)
    ]


def _plain(header: str) -> str:
    """A header as words: "unit_price" and "UnitPrice" are a "unit price"."""

    apart = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", header).replace("_", " ")
    return language.fold(apart)


def _header_words(cell: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The words that name a column, and those in brackets that only tell it from another one:
    the currency of "Price (USD)". "Price (selling)" is a selling price."""

    def words(text: str) -> list[str]:
        said = _split(_PER_UNIT.sub(" unit ", _plain(text)).replace("/", " "))
        return ["unit" if w == "each" else w for w in said]

    beside = [w for text in _UNIT.findall(cell) for w in words(text)]
    senses = [w for w in beside if any(_keys(w) & s for s in _SENSES.values())]
    outside = words(_UNIT.sub(" ", cell))
    parts = _content(outside) or outside
    return (*parts, *senses), tuple(w for w in beside if w not in senses)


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
    file: tuple[str, ...] = ()  # those said as the name of a file: "in the tool costs file"
    total: bool = False  # "the total cost", which a column may be called itself
    column: bool = False  # a column is asked for as such


_FILE = re.compile(
    r"\b(?:sheets?|spreadsheets?|worksheets?|workbooks?|csv|excel|xlsx)\b"
    r"|\b(?:asset|equipment|inventory|stock)\s+(?:register|list|file|table)\b"
    r"|\b(?:in|of|from)\s+(?:the|this|that|our|my)\s+(?:[\w-]+\s+){0,4}(?:file|table|register|list)\b"
    r"|\b(?:row|column|cell)s?\b",
    re.I,
)
_FILE_WORD = r"(?:sheet|spreadsheet|worksheet|workbook|csv|excel|xlsx|file|table|register|list)"
_NAME_WORDS = r"(?:(?!(?:in|of|from|for|and|the|column|في|من|عن|علي)(?!\w))[\w-]+\W+){1,6}"
# The name of a file as it is said: before the word "file", or after it.
_FILE_NAME = re.compile(
    rf"\b(?:in|of|from)\s+(?:the|this|that|our|my)\s+({_NAME_WORDS}){_FILE_WORD}\b"
    rf"|(?:\b{_FILE_WORD}|(?<!\w)(?:ملف|جدول|ورقه|سجل))\W+({_NAME_WORDS})"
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
    place, column = 0, bool(_COLUMN.search(text))
    file = [w for m in _FILE_NAME.finditer(f"{text} ") for w in _split(m[1] or m[2])]
    text, called = _TOTAL_COLUMN.subn(" ", text)
    total = bool(_TOTAL_NAME.search(text))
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
    text = re.sub(r"\bhow\s+much\b", " how-much " if form == "row" else " ", text)
    text = re.sub(r"\b(?:the|our)\s+company\b", " ", text)
    kept = _content(_split(_PER_UNIT.sub(" unit ", text)))
    kept += ["total"] if called and form != "edge" else []
    if not kept and form != "edge":
        return None
    return Asked(form, tuple(kept), place, tuple(file), total, column)


def recognised(question: str) -> bool:
    """Whether the words alone say that a table of a file is asked about."""

    want = asked(question)
    if want is None or _ELSEWHERE.search(question):
        return False
    if want.form == "edge":
        return True
    kinds = {k for w in want.words for k in _kinds(w)}
    if want.form == "total":
        return bool((kinds & _NUMERIC or "total" in want.words) and _FILE.search(question))
    return bool(kinds) and bool(_FILE.search(question) or _BESIDE.search(question))


@dataclass(frozen=True)
class _Read:
    """How one table understands the question."""

    columns: tuple[int, ...]  # asked about
    rest: tuple[str, ...]  # words that have to stand in a row
    known: frozenset[str]  # what such a word may also be: the file, or the column by its name
    open: tuple[int, ...] = ()  # columns that could each be meant: the employee is asked


_ADDED = -1  # the place of the "total" in "the total cost"


@dataclass(frozen=True)
class _Fit:
    """A column that has a word that asks for one."""

    column: int
    at: int  # the word that asks for it, by its place in the question
    words: frozenset[int]  # every word of the question that its header has
    missing: tuple[str, ...]  # words of its header that the question does not have
    named: bool  # it is called that, in one of the languages, and not only of the same kind
    exact: bool  # in the very words of the question
    plain: bool  # nothing in its brackets is left unsaid


def _alike(word: str, part: str) -> int:
    """2 for the same word, 1 for the same name of a column in other words, else 0."""

    keys, other = _keys(word), _keys(part)
    if keys & other:
        return 2
    return int(any(keys & same and other & same for same in (*_NAMES, *_SENSES.values())))


def _sense(word: str) -> bool:
    return any(_keys(word) & _SENSES[name] for name in ("buy", "sell", "unit"))


class _Columns:
    """Which columns of a table the words of a question mean. A column that is called so comes
    before one that only means something like it, and the order of the columns decides nothing:
    where several are left, all of them are ``open``."""

    def __init__(self, table: Table, ask: Asked) -> None:
        self.table, self.ask, self.words = table, ask, ask.words
        # The words that ask for a column, each with its kinds. The "unit" of a "unit price"
        # asks for no count.
        self.heads = {
            i: kinds
            for i, w in enumerate(self.words)
            if (kinds := frozenset(_kinds(w) - {"buy"} if w != "unit" else ()))
        }
        naming = [n for n in table.places if _naming(table, n)]
        self.names = frozenset(k for r in table.rows for n in naming for k in r.keys[n])
        self.named = self._file_name()
        self.named |= self._row_names(naming) if ask.form == "row" else frozenset()

    def _besides(self, found: set[int]) -> frozenset[int]:
        """These words, if others are left that ask for a column."""

        return frozenset(found) if set(self.heads) - found else frozenset()

    def _file_name(self) -> frozenset[int]:
        """The words that name the file: the "costs" of "the tool costs file" are no column."""

        words, table = [_keys(w) for w in self.words], self.table
        found: set[int] = set()
        for w in self.ask.file:
            if _keys(w) & table.titled:
                # The last one of them: "the total cost in the tool costs file".
                found.update([i for i, keys in enumerate(words) if keys & _keys(w)][-1:])
        for title in (table.source.name, table.sheet):
            name = [_keys(w) for w in _content(_split(language.fold(title)))]
            size = len(name)
            if size < 2 or all(k & self._called for k in name):
                continue  # "Purchase cost" may be the column as well
            for i in range(len(words) - size + 1):
                if all(a & b for a, b in zip(words[i : i + size], name, strict=True)):
                    found.update(range(i, i + size))
        return self._besides(found)

    @cached_property
    def _called(self) -> frozenset[str]:
        """The words of the headers, and every word for a kind of column."""

        listed = frozenset(k for keys in _KINDS.values() for k in keys)
        return listed | frozenset(k for keys in self.table.headers for k in keys)

    def _row_names(self, naming: Sequence[int]) -> frozenset[int]:
        """Words that stand next to each other in the name of a row: the "unit" of "the price
        of the unit heater" is no unit price."""

        keys = [_keys(w) for w in self.words]
        near = [
            i for i in range(len(keys) - 1) if keys[i] & self.names and keys[i + 1] & self.names
        ]
        found: set[int] = set()
        for row in self.table.rows if near else ():
            for n in naming:
                cell = [_keys(w) for w in _split(row.cells[n])]
                for i in near:
                    if any(a & keys[i] and b & keys[i + 1] for a, b in itertools.pairwise(cell)):
                        found |= {i, i + 1}
        return self._besides(found)

    # -- the columns that have the words -------------------------------------------------------

    def _fit(self, n: int, at: int) -> _Fit | None:
        """Column ``n`` for the word at ``at``, with the other words its header has."""

        table, word = self.table, self.words[at]
        kinds = self.heads[at] & table.kinds[n]
        if not kinds:
            return None
        parts = [*table.parts[n], *(["%"] if re.search("[%٪]", table.header.cells[n]) else [])]
        alike = [_alike(word, p) for p in parts]
        grade = max(alike)
        if grade:
            first = alike.index(grade)
        else:
            first = next((i for i, p in enumerate(parts) if _kinds(p) & kinds), 0)
        found = {i: self._near(p, at) for i, p in enumerate(parts) if i != first}
        beside = {p: self._near(p, at) for p in _header_words(table.header.cells[n])[1]}
        mine = {at, *(i for i in (*found.values(), *beside.values()) if i is not None)}
        # "The purchase price and the cost": "purchase" belongs to the price.
        for i in mine - {at, _ADDED}:
            if any(x in self.heads and x not in mine for x in range(min(i, at) + 1, max(i, at))):
                mine.discard(i)
        said = [i for i in found.values() if i in mine]
        if not grade and not any(i != _ADDED and _sense(self.words[i]) for i in said):
            return None
        return _Fit(
            column=n,
            at=at,
            words=frozenset(mine),
            missing=tuple(parts[i] for i, hit in found.items() if hit not in mine),
            named=grade > 0,
            exact=grade == 2
            and all(
                i == _ADDED or _alike(self.words[i], parts[p]) == 2
                for p, i in found.items()
                if i in mine
            ),
            plain=all(i in mine for i in beside.values()),
        )

    def _near(self, part: str, at: int) -> int | None:
        """The word nearest to ``at`` that is this part of a header."""

        if self.ask.total and _keys(part) & _SENSES["total"]:
            return _ADDED
        hits = [
            i
            for i, w in enumerate(self.words)
            if i != at and i not in self.named and _alike(w, part)
        ]
        return min(hits, key=lambda i: (abs(i - at), i), default=None)

    def _own(self) -> list[_Fit]:
        """The columns without a kind that are named in full: "Supplier", "VAT", "Cost centre"."""

        out = []
        for n in self.table.places:
            if self.table.kinds[n] - {"buy"} and not self.table.only_total(n):
                continue
            keys = [_keys(p) for p in self.table.parts[n]]
            size = len(keys)
            spans = [
                range(i, i + size)
                for i in range(len(self.words) - size + 1)
                if all(any(_keys(self.words[j]) & k for j in range(i, i + size)) for k in keys)
            ]
            for span in spans[:1] if size else ():
                word = self.words[span[0]]
                if size == 1 and _sense(word) and {span[0] - 1, span[0] + 1} & set(self.heads):
                    continue  # the "purchase" of a purchase price
                if not self.named.isdisjoint(span):
                    continue
                out.append(_Fit(n, span[0], frozenset(span), (), True, True, True))
        return out

    # -- the choice ----------------------------------------------------------------------------

    def read(self) -> _Read | None:
        table = self.table
        own = self._own()
        fits = [f for at in self.heads for n in table.places if (f := self._fit(n, at))]
        fits = [
            f for f in (*own, *fits) if not any(f.words < other.words for other in (*own, *fits))
        ]
        columns: list[int] = []
        naming: list[int] = []
        open_: set[int] = set()
        used: set[int] = set()
        for f in own:
            if f in fits:
                (naming if _naming(table, f.column) else columns).append(f.column)
                used |= f.words
        later = []
        for at in self.heads:
            mine = [f for f in fits if at in f.words and f not in own]
            whole = any(not f.missing for f in mine)
            if at in self.named or (self._a_name(at) and not whole):
                continue  # "Value Street depot": looked for in the rows
            if not mine:
                later += [at] if at not in used else []
                continue
            for group in self._by_words(mine):
                chosen, several = self._chosen(at, group)
                columns += chosen
                open_ |= several
                used |= {i for f in group for i in f.words}
        if later and not self._of_a_kind(later, columns, open_):
            return None
        used |= set(later)
        rest = tuple(w for i, w in enumerate(self.words) if i not in used)
        shown = tuple(dict.fromkeys(columns)) or (() if open_ else tuple(naming))
        return _Read(shown, rest, self._known((*shown, *open_)), tuple(sorted(open_)))

    def _a_name(self, at: int) -> bool:
        """A word of a row's name beside another one that asks for a column."""

        return bool(_keys(self.words[at]) & self.names) and any(
            not _keys(self.words[i]) & self.names for i in self.heads if i != at
        )

    def _known(self, columns: Sequence[int]) -> frozenset[str]:
        """The words of the file, of the columns asked about and of the columns without a
        kind. A "purchase date" does not make the only price a purchase price."""

        table = self.table
        plain = {n for n in table.places if not table.kinds[n]}
        return table.titled | frozenset(k for n in {*columns, *plain} for k in table.headers[n])

    def _by_words(self, fits: Sequence[_Fit]) -> list[list[_Fit]]:
        """Fits with the same words of the question compete: the closest to them are left. The
        name in other words ("Expense") and a longer name with the word ("Actual cost") are
        equally close to a "cost"."""

        groups: dict[frozenset[int], list[_Fit]] = {}
        for f in fits:
            groups.setdefault(f.words, []).append(f)
        out = []
        for group in groups.values():
            left = [f for f in group if f.named] or group
            left = (
                [f for f in left if f.exact and not f.missing]
                or [f for f in left if f.exact or not f.missing]
                or left
            )
            out.append([f for f in left if f.plain] or left)
        return out

    def _chosen(self, at: int, group: Sequence[_Fit]) -> tuple[list[int], set[int]]:
        """The column of these that is meant, or all that could be."""

        fits = {f.column: f for f in group}
        if self.ask.form == "total" and (aside := {n for n in fits if self._per_one(fits[n])}):
            fits = {n: f for n, f in fits.items() if n not in aside}
            if not fits:
                return self._added_up(aside)
        found = set(fits)
        if len(fits) == 1:
            ((n, fit),) = fits.items()
            if "money" in self.table.kinds[n]:
                found |= self._rivals(at, fit)
            if self._another(fit):
                return [], found
        return (list(found), set()) if len(found) == 1 else ([], found)

    def _per_one(self, fit: _Fit) -> bool:
        """A column of unit prices, which nobody asked for by that name, in a total."""

        said = " ".join(self.words[i] for i in fit.words if i != _ADDED)
        return self.table.per_one(fit.column) and not (
            _PER_ONE.search(said) or any(_keys(w) & _SENSES["unit"] for w in said.split())
        )

    def _added_up(self, aside: set[int]) -> tuple[list[int], set[int]]:
        """What a total adds up where the column that is named has amounts per unit: the
        amounts of the rows. A price does not stand for a cost beside a unit cost."""

        table = self.table
        others = [n for n in table.places if "money" in table.kinds[n] and not table.per_one(n)]
        lines = [
            n
            for n in others
            if table.only_total(n)
            or any(_keys(p) & same for p in table.parts[n] for same in _NEUTRAL[1:])
        ]
        if len(lines) == 1:
            return lines, set()
        if others:
            return [], {*(lines or [*others, *aside])}
        return (list(aside), set()) if len(aside) == 1 else ([], aside)

    def _another(self, fit: _Fit) -> bool:
        """Whether the header says that this is an amount of its own: a shipping cost."""

        header = _plain(self.table.header.cells[fit.column])
        return not _WITH.search(header) and any(_keys(p) & _EXTRA for p in fit.missing)

    def _rivals(self, at: int, fit: _Fit) -> set[int]:
        """Columns that could be meant as well as the only one that has the word."""

        table, out = self.table, set()
        cost = bool(_keys(self.words[at]) & _COST)
        loose = [
            p
            for p in fit.missing
            if not _keys(p) & (_SENSES["unit"] | _SENSES["total"])
            and not any(_keys(p) & same for same in _NEUTRAL)
            and not (cost and _keys(p) & _SENSES["buy"])
        ]
        adding = self.ask.form == "total"
        for n in table.places:
            if n == fit.column or "money" not in table.kinds[n]:
                continue
            if adding and table.per_one(n):
                continue
            if table.only_total(n):
                # "The total cost" beside the columns "Cost" and "Total" is one or the other.
                if adding and self.ask.total and not self.ask.column and _ADDED not in fit.words:
                    out.add(n)
            elif (
                loose and len(fit.words) == 1 and all("money" in _kinds(p) for p in table.parts[n])
            ):
                out.add(n)  # "cost" beside "Price" and "Actual cost"
        return out

    def _of_a_kind(self, heads: Sequence[int], columns: list[int], open_: set[int]) -> bool:
        """The columns that are only of the kind asked for. One is what is meant; of several
        the employee chooses. False when the table has none."""

        table = self.table
        groups: dict[str, list[int]] = {}
        for at in heads:
            for kind in self.heads[at]:
                groups.setdefault(kind, []).append(at)
        missed = set(heads)
        for kind, asking in groups.items():
            fits = {n for n in table.places if kind in table.kinds[n]}
            if self.ask.form == "total":
                fits = {n for n in fits if not table.per_one(n)} or fits
            if not fits:
                continue
            missed -= set(asking)
            if fits & ({*columns} | open_):
                if any(_keys(self.words[at]) & _MEASURES for at in asking):
                    # "The price and the cost" where no column is a cost: not the price twice.
                    columns[:] = [n for n in columns if n not in fits]
                    open_ |= fits
                continue  # "how much did we pay for it": both words mean the column found
            if len(fits) > 1:
                open_ |= fits
                continue
            (n,) = fits
            # Neither a selling price nor a shipping cost is the cost of a thing.
            costs = all(_keys(self.words[at]) & _COST for at in asking)
            sold = any(_keys(p) & _SENSES["sell"] for p in table.parts[n])
            other = _Fit(n, asking[0], frozenset(asking), table.parts[n], False, False, True)
            if self._another(other) or (costs and sold):
                open_.add(n)
            else:
                columns.append(n)
        return not missed


def _read(table: Table, ask: Asked) -> _Read | None:
    """The columns the words name, and the words that are left for a row. None when a word
    asks for a kind of column that the table has none of."""

    return _Columns(table, ask).read()


def _naming(table: Table, n: int) -> bool:
    """Whether column ``n`` names what its row is about, unlike a place or a state."""

    if table.kinds[n] or not table.header.cells[n]:
        return False
    unit = _said_keys(table.header.cells[n]) & {"currency", "unit", "type", "category", "note"}
    return not unit and any(row.cells[n] and not _number(row.cells[n]) for row in table.rows)


def _matching(table: Table, read: _Read) -> list[tuple[int, tuple[int, ...], tuple[int, ...]]]:
    """The rows that have every word left, one of them in a column that names the row and
    none in a column that is asked about. With each, the columns to show: "the bay and the
    price of the forklift" finds "bay" in its location, which then belongs in the answer. And
    the columns that have the name it was asked for by."""

    out = []
    for index, row in enumerate(table.rows):
        named: set[int] = set()
        shown = list(read.columns)
        for word in read.rest:
            keys = _keys(word)
            own = [n for n, cell in enumerate(row.keys) if keys & cell and n not in read.columns]
            if not own and not keys & read.known:
                break
            if names := [n for n in own if _naming(table, n)]:
                named.update(names)
            else:
                shown += own
        else:
            if named:
                out.append((index, tuple(sorted(set(shown))), tuple(sorted(named))))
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


def _naming_cells(table: Table, row: Row) -> list[int]:
    """The cells that say which row this is: its name rather than its code ("WA-01"), when it
    has both, and more of them while other rows have the same ("HR, Pen"). A total row is
    always called one."""

    names = [n for n in range(len(row.cells)) if _naming(table, n) and row.cells[n]]
    if not names:
        return [n for n, c in enumerate(row.cells) if c][:1]
    codes = all(re.fullmatch(r"\S*\d\S*", r.cells[names[0]]) for r in table.rows)
    used = [names[1] if codes and len(names) > 1 else names[0]]
    for n in names:
        if any(all(r.cells[u] == row.cells[u] for u in used) for r in table.rows if r is not row):
            used += [n] if n not in used else []
    grid = _grid(table, -1)
    index = next(i for i, r in enumerate(table.rows) if r is row)
    try:
        total = table_totals.label(grid, index)
    except table_totals.Unclear:
        total = None
    if total is not None and total.kind != "either" and total.column not in used:
        used.append(total.column)
    return sorted(used)


def _name_of(table: Table, row: Row) -> str:
    return ", ".join(row.cells[n] for n in _naming_cells(table, row))


def _above(table: Table, columns: Sequence[int]) -> tuple[str, str]:
    """What the lines above the table say about the unit of its amounts, in both languages,
    when one of the columns has amounts and does not say it itself."""

    if not table.caption or not any(table.kinds[n] & {"money", "budget"} for n in columns):
        return "", ""
    try:
        if financial_math.declared(table.caption) == ("", 1):
            return "", ""
    except financial_math.NotWorked:
        pass  # unclear, and then the reader has to see it
    said = " ".join(table.caption.split())
    return (
        f" The file says above the table: “{said}”.",
        f" ويذكر الملف فوق الجدول: «{_isolated(said)}».",
    )


def _row_said(
    table: Table, index: int, columns: Sequence[int], place: str, by: Sequence[int] = ()
) -> Statement | None:
    """One row: what it is about, then the asked columns, or all of them. None when the file
    leaves an asked one blank. ``by``: the columns with the name it was asked for by, so that
    "the lamp" is not only called by its supplier when that stands first."""

    row = table.rows[index]
    named = _naming_cells(table, row)
    if not set(by) & set(named):
        named = sorted({*named, *by})
    name = ", ".join(row.cells[n] for n in named)
    said = {name, *(row.cells[n] for n in named)}
    shown = [n for n in dict.fromkeys(columns) if row.cells[n] not in said]
    if not columns:
        unit = _currency_column(table)
        amounts = any(kinds & {"money", "budget"} for kinds in table.kinds)
        shown = [
            n
            for n, c in enumerate(row.cells)
            if c and c not in said and not (n == unit and amounts)  # said with the amount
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
    above = _above(table, shown)
    return Statement(
        text=f"{name}: {english} ({where}{table.name}).{above[0]}",
        arabic=f"{_isolated(name)}: {arabic} ({where_ar}{table.name_ar}).{above[1]}",
        spans=(
            Span(table.source, row.start, row.end),
            Span(
                table.source,
                table.start if above[0] else table.header.start,
                table.header.end,
            ),
        ),
        rows={
            **table.at,
            "form": "row",
            "row": index,
            "columns": list(columns),
            "place": place,
            "by": list(by),
        },
    )


# "Unit price", "Rate per day": such amounts are not parts of one sum.
_PER_ONE = re.compile(
    r"\b(?:unit|per|each|rate|average|avg|percent\w*|share|cumulative|running|balance)\b|%"
    r"|(?<!\w)(?:الوحده|معدل|متوسط|نسبه|تراكمي)(?!\w)"
)


def _grid(table: Table, amount: int) -> table_totals.Grid:
    """The table as ``table_totals`` reads it, around the column that is added up."""

    currency = _currency_column(table)
    text = {
        n
        for n in range(len(table.header.cells))
        if n not in (amount, currency)
        and any(r.cells[n] and not _number(r.cells[n]) for r in table.rows)
    }
    return table_totals.Grid(
        header=table.header.cells,
        cells=[
            # A number in such a column is no label.
            tuple("" if n in text and c and _number(c) else c for n, c in enumerate(r.cells))
            for r in table.rows
        ],
        keys=[r.keys for r in table.rows],
        amount=amount,
        text=frozenset(text),
        # The first one says what a row is, whatever its header: "Category", "Location".
        naming=frozenset(n for n in text if _naming(table, n) or n == min(text)),
    )


def _other_numbers(table: Table, amount: int) -> list[list[Decimal | None]]:
    """The quantities, prices and other amounts beside the column that is added up. A column
    that numbers the rows says nothing about them."""

    out: list[list[Decimal | None]] = []
    for n in range(len(table.header.cells)):
        given = [i for i, r in enumerate(table.rows) if r.cells[n]]
        if n == amount or not given or not all(_number(table.rows[i].cells[n]) for i in given):
            continue
        try:
            figures = financial_math.column([table.rows[i].cells[n] for i in given])
        except financial_math.NotWorked:
            continue
        values: list[Decimal | None] = [None] * len(table.rows)
        for i, figure in zip(given, figures, strict=True):
            values[i] = figure.value
        steps = {b - a for a, b in itertools.pairwise(f.value for f in figures)}
        if steps != {Decimal(1)}:
            out.append(values)
    return out


def _uncertain(table: Table, exc: table_totals.Unclear) -> NotAdded:
    """The row that may add up others, as the employee is told it."""

    row = table.rows[exc.row]
    name = _name_of(table, row) if any(row.cells) else ""
    said = {
        "label": ("may be a total itself", "قد يكون إجماليًا في ذاته"),
        "rows": (
            "may be a total itself, and its amount is not what the rows around it add up to",
            "قد يكون إجماليًا في ذاته، ولا يطابق مبلغه مجموع الصفوف المجاورة",
        ),
        "blank": (
            "has no full label and may be a total of the others",
            "بلا اسم كامل وقد يكون إجماليًا للصفوف الأخرى",
        ),
        "outside": ("stands outside the file's own total", "يقع خارج إجمالي الملف نفسه"),
    }[exc.why]
    return NotAdded(
        f"I can't add up {table.name}: the row “{name}” {said[0]}.",
        f"لا يمكنني جمع {table.name_ar}: الصف «{name}» {said[1]}.",
    )


@dataclass(frozen=True)
class _Amounts:
    """One column as exact amounts: each in its currency and at its full size."""

    values: list[Decimal | None]
    units: list[str]
    factors: list[int]  # what the stored number was multiplied by


def _amounts_of(table: Table, n: int, labels: dict[int, table_totals.Label]) -> _Amounts:
    """The column with the currency and the size that the cell, the row, the header and the
    lines above the table give it. They may not disagree, and rows that are added up must all
    have a currency or none."""

    header = table.header.cells[n]
    given = [i for i, r in enumerate(table.rows) if r.cells[n]]
    try:
        figures = dict(
            zip(given, financial_math.column([table.rows[i].cells[n] for i in given]), strict=True)
        )
    except financial_math.NotWorked as exc:
        raise NotAdded(
            f"I can't add up “{header}” in {table.name}: {exc}.",
            f"لا يمكنني جمع «{header}» في {table.name_ar}: بعض خلاياه لا تُقرأ كمبالغ واضحة.",
        ) from exc
    try:
        unit, factor = financial_math.measure(header)
        above = ("", 1)
        if table.caption and table.kinds[n] & {"money", "budget"}:
            above = financial_math.declared(table.caption)
        if factor != 1 and above[1] not in (1, factor):
            raise financial_math.NotWorked("two sizes are named")
    except financial_math.NotWorked as exc:
        raise NotAdded(
            f"I can't add up “{header}” in {table.name}: the column has an unclear unit.",
            f"لا يمكنني جمع «{header}» في {table.name_ar}: وحدة العمود غير واضحة.",
        ) from exc
    factor = factor if factor != 1 else above[1]
    column = _currency_column(table)
    values: list[Decimal | None] = [None] * len(table.rows)
    units, factors = [""] * len(table.rows), [factor] * len(table.rows)
    for i, figure in figures.items():
        row = table.rows[i]
        beside, size = _currency(row.cells[column]) if column is not None else ("", 1)
        own = [figure.unit, labels[i].unit if i in labels else "", beside, unit]
        said = [u for u in own if u] or [u for u in (above[0],) if u]
        # A total row is taken at its word: the currency it names itself is its currency.
        if "%" in said or size not in (1, factor) or (i not in labels and len(set(said)) > 1):
            raise NotAdded(
                f"I can't add up {table.name}: the row “{_name_of(table, row)}” has an unclear"
                " unit.",
                f"لا يمكنني جمع {table.name_ar}: وحدة الصف «{_name_of(table, row)}» غير واضحة.",
            )
        values[i] = financial_math.scaled(figure.value, factor)
        units[i] = said[0] if said else ""
    body = [i for i in figures if i not in labels]
    if any(units[i] for i in body) and (without := [i for i in body if not units[i]]):
        name = _name_of(table, table.rows[without[0]])
        raise NotAdded(
            f"I can't add up {table.name}: the row “{name}” states no currency.",
            f"لا يمكنني جمع {table.name_ar}: الصف «{name}» لا يذكر العملة.",
        )
    return _Amounts(values, units, factors)


def _currency(cell: str) -> tuple[str, int]:
    """What a cell of the currency column says: a known currency, or else its own words."""

    try:
        unit, factor = financial_math.measure(cell)
    except financial_math.NotWorked:
        unit, factor = "", 1
    return (unit or " ".join(cell.split()).upper(), factor)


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
    if table.per_one(n):
        raise NotAdded(
            f"I can't add up “{header}” in {table.name}: its amounts are not parts of one total.",
            f"لا يمكنني جمع «{header}» في {table.name_ar}: مبالغه ليست أجزاء من إجمالي واحد.",
        )
    grid = replace(_grid(table, n), others=_other_numbers(table, n))
    try:
        found = {i: table_totals.label(grid, i) for i in range(len(table.rows))}
        labels = {i: said for i, said in found.items() if said is not None}
        totals = {i: said for i, said in labels.items() if said.kind == "total"}
        body = [r for i, r in enumerate(table.rows) if i not in totals]
        if blank := [r for r in body if not r.cells[n]]:
            name = _name_of(table, blank[0])
            raise NotAdded(
                f"I can't add up “{header}” in {table.name}: the row “{name}” has no amount.",
                f"لا يمكنني جمع «{header}» في {table.name_ar}: الصف «{name}» بلا مبلغ.",
            )
        if not body:
            raise NotAdded(
                f"{table.name} has only total rows.", f"{table.name_ar} يحتوي على إجماليات فقط."
            )
        amounts = _amounts_of(table, n, totals)
        parts = table_totals.split(grid, labels, amounts.values, amounts.units)
    except table_totals.Unclear as exc:
        raise _uncertain(table, exc) from exc
    above = _above(table, [n])
    span = Span(table.source, table.start if above[0] else table.header.start, table.end)
    out: list[Statement] = []
    units = list(dict.fromkeys(amounts.units[i] for i in parts.body))
    for unit in units:
        summed = {
            i: (table.rows[i], value)
            for i in parts.body
            if amounts.units[i] == unit and (value := amounts.values[i]) is not None
        }
        words = _SumWords(table, n, unit, amounts.factors[parts.body[0]], len(units) == 1)
        said = [words.said(summed, len(parts.body), [i for i in parts.open if i in summed])]
        said += _own_words(amounts, parts, unit, units)
        if unit == units[-1]:
            said.append(above)
            if parts.own:
                count = len(parts.own)
                rows = "total row is" if count == 1 else f"{count} total rows are"
                said.append(
                    (
                        f" The file's {rows} not counted again.",
                        f" لم تُحسب صفوف الإجمالي في الملف مرة أخرى ({count}).",
                    )
                )
            if parts.counted:
                said.append(_counted_words(table, parts.counted))
        out.append(
            Statement(
                text="".join(s[0] for s in said),
                arabic="".join(s[1] for s in said),
                spans=(span,),
                rows={**table.at, "form": "total", "column": n, "unit": unit},
            )
        )
    return out


MAX_ROWS_NAMED = 3


def _rows_named(table: Table, rows: Sequence[int]) -> Said:
    names = [_name_of(table, table.rows[i]) for i in rows[:MAX_ROWS_NAMED]]
    more = len(rows) - len(names)
    english = [*(f"“{name}”" for name in names), *([f"{more} more"] if more else [])]
    arabic = [*(f"«{name}»" for name in names), *([f"{more} غيرها"] if more else [])]
    return " and ".join(filter(None, (", ".join(english[:-1]), english[-1]))), " و".join(arabic)


def _counted_words(table: Table, rows: Sequence[int]) -> Said:
    """The items that have the amount of the rows around them, which the file calls items."""

    name, name_ar = _rows_named(table, rows)
    if len(rows) == 1:
        return (
            f" The row {name} is counted as an item: its amount equals that of other rows"
            " together, but nothing in the file marks it as a total.",
            f" حُسب الصف {name_ar} بندًا مستقلًا: مبلغه يساوي مجموع صفوف أخرى، لكن لا شيء في الملف"
            " يدل على أنه إجمالي.",
        )
    return (
        f" The rows {name} are counted as items: their amounts equal those of other rows"
        " together, but nothing in the file marks them as totals.",
        f" حُسبت الصفوف {name_ar} بنودًا مستقلة: مبالغها تساوي مجاميع صفوف أخرى، لكن لا شيء في"
        " الملف يدل على أنها إجماليات.",
    )


def _own_words(
    amounts: _Amounts, parts: table_totals.Parts, unit: str, units: Sequence[str]
) -> list[Said]:
    """What the file's own total of the whole table says, where that is not the sum. Amounts
    in different currencies, or one without a currency, are never held against each other."""

    out: list[Said] = []
    for i in parts.whole:
        value, own = amounts.values[i], amounts.units[i]
        if value is None or (own != unit and (own in units or unit != units[-1])):
            continue  # said with the sum in its currency, or with the last one
        stated = _money(own, value)
        summed = financial_math.total(
            [
                v
                for j in parts.body
                if amounts.units[j] == unit and (v := amounts.values[j]) is not None
            ]
        )
        wrong = i in parts.differ
        lead, lead_ar = (
            f" The file's own total row says {stated}",
            f" أما صف الإجمالي في الملف نفسه فيذكر {_isolated(stated)}",
        )
        if own == unit and wrong:
            less = "less" if value < summed else "more"
            out.append(
                (
                    f"{lead}, which is {less} than its rows add up to.",
                    f"{lead_ar}، وهو لا يطابق مجموع الصفوف.",
                )
            )
        elif own and unit and own != unit:
            out.append(
                (
                    f"{lead}, in another currency, so the two are not compared.",
                    f"{lead_ar} بعملة أخرى، لذلك لا تصح المقارنة بينهما.",
                )
            )
        elif own and not unit:
            end = (
                (", which its rows do not add up to.", "، وهو لا يطابق مجموع الصفوف.")
                if wrong
                else (", and the rows name no currency.", "، ولا تذكر الصفوف العملة.")
            )
            out.append((lead + end[0], lead_ar + end[1]))
        elif unit and not own and wrong:
            out.append(
                (
                    f"{lead} and names no currency, so it is not compared with this sum.",
                    f"{lead_ar} دون ذكر العملة، لذلك لا يُقارن بهذا المجموع.",
                )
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


def _money(unit: str, value: Decimal) -> str:
    return f"{unit} {financial_math.grouped(value)}".strip()


_Counted = Sequence[tuple[Row, Decimal]]


@dataclass(frozen=True)
class _SumWords:
    """The sum of the rows in one currency in words, with what a reader has to know about it."""

    table: Table
    column: int
    unit: str
    factor: int
    only: bool  # no row is in another currency

    def said(self, rows: dict[int, tuple[Row, Decimal]], every: int, unclear: list[int]) -> Said:
        """Where a row can be a total as well as an item there is no sum to state: both are
        given, each with what it depends on."""

        count = f"{len(rows)} rows" if len(rows) != 1 else "1 row"
        if len(rows) < every:
            count = f"the {count} in {self.unit}"
            count_ar = f"{len(rows)} من الصفوف بعملة {_isolated(self.unit)}"
        else:
            count = f"all {count}" if len(rows) > 1 else count
            count_ar = f"كل الصفوف وعددها {len(rows)}"
        header, table = self.table.header.cells[self.column], self.table
        total, total_ar = self._sum(list(rows.values()))
        size, size_ar = self._size(list(rows.values()))
        again, again_ar = self._repeated(list(rows.values()))
        status, status_ar = self._status(list(rows.values()))
        money, money_ar = self._no_currency()
        listed, listed_ar = self._quantities()
        if not unclear:
            return (
                f"“{header}” in {table.name} adds up to {total} ({count})."
                f"{size}{money}{again}{listed}{status}",
                f"مجموع «{header}» في {table.name_ar} هو {total_ar} ({count_ar})."
                f"{size_ar}{money_ar}{again_ar}{listed_ar}{status_ar}",
            )
        fewer = [row for i, row in rows.items() if i not in unclear]
        less, less_ar = self._sum(fewer)
        without = [self._size(fewer), self._repeated(fewer), self._status(fewer)]
        some = f"{len(fewer)} rows" if len(fewer) != 1 else "1 row"
        name, name_ar = _rows_named(table, unclear)
        if len(unclear) > 1:
            why = (
                f"the rows {name} have the amounts of other rows together, and the file does not"
                " say whether they are totals of them."
            )
            why_ar = (
                f"مبالغ الصفوف {name_ar} تساوي مجاميع صفوف أخرى، ولا يذكر الملف هل هي إجماليات لها."
            )
            first, second = "If all of them are totals", "If all of them are items of their own"
            first_ar, second_ar = "إن كانت كلها إجماليات", "وإن كانت كلها بنودًا مستقلة"
            some_only = " If only some of them are totals, neither sum is right."
            some_only_ar = " وإن كان بعضها فقط إجماليات فلا يصح أي من المجموعين."
        else:
            why = (
                f"the row {name} has the amount of other rows together, and the file does not say"
                " whether it is a total of them."
            )
            why_ar = f"مبلغ الصف {name_ar} يساوي مجموع صفوف أخرى، ولا يذكر الملف هل هو إجمالي لها."
            first, second = "If it is a total", "If it is an item of its own"
            first_ar, second_ar = "إن كان إجماليًا", "وإن كان بندًا مستقلًا"
            some_only = some_only_ar = ""
        return (
            f"“{header}” in {table.name} has no single total I can be sure of: {why}"
            f" {first}, the column adds up to {less} ({some}).{''.join(s[0] for s in without)}"
            f" {second}, it adds up to {total} ({count}).{size}{again}{status}"
            f"{some_only}{money}{listed}",
            f"ليس لعمود «{header}» في {table.name_ar} إجمالي واحد مؤكد: {why_ar}"
            f" {first_ar} فالمجموع {less_ar} (عدد الصفوف {len(fewer)})."
            f"{''.join(s[1] for s in without)}"
            f" {second_ar} فالمجموع {total_ar} ({count_ar}).{size_ar}{again_ar}{status_ar}"
            f"{some_only_ar}{money_ar}{listed_ar}",
        )

    def _sum(self, rows: _Counted) -> Said:
        said = _money(self.unit, financial_math.total([v for _, v in rows]))
        return said, _isolated(said)

    def _size(self, rows: _Counted) -> Said:
        if self.factor == 1:
            return "", ""
        stored = [financial_math.scaled(v, self.factor, back=True) for _, v in rows]
        cells = financial_math.grouped(financial_math.total(stored))
        size = f"{self.factor:,}"
        return (
            f" The file gives these amounts in units of {size}: its cells add up to {cells}.",
            f" المبالغ في الملف بوحدات من {_isolated(size)}، ومجموع خلاياه {_isolated(cells)}.",
        )

    def _no_currency(self) -> Said:
        table = self.table
        header = table.header.cells[self.column]
        if self.unit or "money" not in {k for w in _split(header) for k in _kinds(w)}:
            return "", ""
        if any(financial_math.names_money(c) for r in table.rows for c in r.cells if c):
            return "", ""
        if financial_math.names_money(f"{table.source.name} {table.sheet} {table.caption}"):
            return " The rows name no currency.", " ولا تذكر الصفوف العملة."
        return " The file names no currency.", " ولا يذكر الملف العملة."

    def _repeated(self, rows: _Counted) -> Said:
        seen: dict[tuple[str, ...], list[Decimal]] = {}
        for row, value in rows:
            seen.setdefault(row.cells, []).append(value)
        if not (extra := sum(len(values) - 1 for values in seen.values())):
            return "", ""
        once = _money(self.unit, financial_math.total([values[0] for values in seen.values()]))
        said = "1 row repeats" if extra == 1 else f"{extra} rows repeat"
        return (
            f" {said} another one exactly; counting each only once gives {once}.",
            f" توجد صفوف مكررة تمامًا ({extra})، وبحساب كل صف مرة واحدة يكون المجموع"
            f" {_isolated(once)}.",
        )

    def _quantities(self) -> Said:
        table = self.table
        found = [h for i, h in enumerate(table.header.cells) if "count" in table.kinds[i]]
        if not found or found == [table.header.cells[self.column]]:
            return "", ""
        named = checked.joined([f"“{h}”" for h in found])
        named_ar = checked.joined_arabic([f"«{h}»" for h in found])
        return (
            f" Amounts are added as listed, not multiplied by {named}.",
            f" جُمعت المبالغ كما هي مدرجة دون ضربها في {named_ar}.",
        )

    def _status(self, rows: _Counted) -> Said:
        split = _by_status(self.table, self.unit, rows) if self.only else None
        return (f" {split[0]}", f" {split[1]}") if split else ("", "")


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
            by = at.get("by", ())
            again = [_row_said(table, at["row"], at["columns"], at["place"], by)]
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
    # "purchase_cost" has a cost in it as well.
    return (rf"(?:\m|_)(?:{'|'.join(sorted(map(_as_stored, keys)))})",) if keys else ()


_SPELLED = {"ا": "[اأإآٱ]", "ه": "[هة]", "ي": "[يى]"}  # noqa: RUF001


def _as_stored(key: str) -> str:
    """The pattern of a folded word in text that is not folded: an Arabic header has its
    article ("التكلفة") and any spelling of its letters."""

    if not language.has_arabic(key):
        return re.escape(key)
    letters = "".join(_SPELLED.get(c, re.escape(c)) for c in key)
    return rf"[وفبلك]?(?:ال|لل|ل)?{letters}"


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
        result = _plan_total(pairs) or _plan_own_total(pairs)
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
    several: list[tuple[Table, tuple[int, ...]]] = []
    repeated = 0
    for table, ask in pairs:
        read = _read(table, ask)
        if read is None or not (read.columns or read.open) or not read.rest:
            continue
        rows = _matching(table, read)
        if read.open:
            several += [(table, read.open)] if rows else []
            continue
        for index, columns, by in rows:
            statement = _row_said(table, index, columns, "", by)
            if statement is None:
                return None  # the file leaves it blank: other sources may state it
            repeated += statement.text in said
            said.setdefault(statement.text, statement)
        used += [table] if rows else []
    if several and not said:
        return _which_column("row", several)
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


def _plan_own_total(pairs: Sequence[tuple[Table, Asked]]) -> Plan | None:
    """ "The total cost of the lamp" where the lamp has one row and a column is called "Total
    cost": what that says. Nothing is added up, so several rows are left alone."""

    rows = []
    for table, summed in pairs:
        ask = replace(summed, form="row")
        read = _read(table, ask) if ask.total else None
        if read is None or read.open or not read.rest or len(read.columns) != 1:
            continue
        if any(_keys(p) & _SENSES["total"] for p in table.parts[read.columns[0]]):
            rows += [(table, ask)] * len(_matching(table, read))
    return _plan_rows(rows) if len(rows) == 1 else None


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


def _which_column(form: str, tables_: Sequence[tuple[Table, tuple[int, ...]]]) -> Plan:
    """Several columns fit, or one that is not quite what was asked for: the employee names
    the one that is meant. No value is said, and the names stand in the order of the alphabet,
    whatever their order in the file."""

    named: dict[Source, set[str]] = {}
    for table, columns in tables_:
        named.setdefault(table.source, set()).update(table.header.cells[n] for n in columns)
    english, arabic = [], []
    for source, headers in list(named.items())[:MAX_NAMED]:
        some = sorted(headers, key=lambda h: (h.casefold(), h))[:MAX_NAMED]
        if len(some) == 1:
            english.append(
                f"“{source.name}” has no column for exactly this; the closest one is “{some[0]}”."
            )
            arabic.append(
                f"لا يوجد في «{source.name}» عمود بهذا المعنى تحديدًا، وأقرب عمود هو «{some[0]}»."
            )
            continue
        names = [f"“{h}”" for h in some]
        names_ar = [f"«{h}»" for h in some]
        english.append(
            f"Which column of “{source.name}” do you mean, {', '.join(names[:-1])} or {names[-1]}?"
        )
        arabic.append(
            f"أي عمود في «{source.name}» تقصد: {'، '.join(names_ar[:-1])} أو {names_ar[-1]}؟"
        )
    return Plan(
        refusal=(
            AbstentionCode.CLARIFICATION_NEEDED,
            "several_columns",
            (
                f"{' '.join(english)} Ask again with the name of the column.",
                f"{' '.join(arabic)} اسأل مرة أخرى مع ذكر اسم العمود.",
            ),
        ),
        stats=_stats(form, [t for t, _ in tables_]),
        consulted=tuple(named),
    )


def _plan_total(pairs: Sequence[tuple[Table, Asked]]) -> Plan | None:
    fits: list[tuple[Table, int]] = []
    several: list[tuple[Table, tuple[int, ...]]] = []
    for table, ask in pairs:
        read = _read(table, ask)
        # A word the file, its sheet and its headers do not have may ask for some rows only.
        if read is None or not all(_keys(w) & read.known for w in read.rest):
            continue
        numeric = [n for n in read.columns if table.kinds[n] & _NUMERIC]
        if any(table.kinds[n] & _NUMERIC for n in read.open):
            several.append((table, read.open))
        elif len(numeric) == 1:
            fits.append((table, numeric[0]))
    found = [t for t, _ in (*fits, *several)]
    if not found:
        return None
    if len({t.source for t in found}) > 1 or len(found) > MAX_SAID:
        return _which("total", found)
    if several:
        return _which_column("total", several)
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
