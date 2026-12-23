"""Which rows of a table add up others, so that a total counts every amount once.

A subtotal can stand in any column ("HR | Subtotal | 15", "HR total", "North | HR | | Subtotal"),
above or below its rows, for a group that is written once or on every row, and inside another
subtotal. Its label alone does not settle it: a supplier can be called Total. So a labelled
row is left out of the sum only when its amount is what the rows it can stand for give, in one
currency. A label that fits no rows, an amount without a label that repeats the others, and
rows that stand outside the file's total make the sum uncertain, and ``Unclear`` is raised.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property

from app.documents import financial_math, language

_WORD = re.compile(r"[^\W_]+")
_TOTAL = re.compile(
    r"(?<!\w)(?:(?P<part>sub)[- ]?)?(?:totals?|tot|ttl)(?!\w)"
    r"|^\W*(?:sum|aggregate|combined|altogether)\W*$"
    r"|(?<!\w)[وب]?(?:ال)?(?:مجموع|اجمالي|جمله)(?!\w)|^\W*(?:ال)?(?:جمع|حاصل|محصله)\W*$"
)
_PART_AR = re.compile(r"(?<!\w)(?:ال)?(?:فرعي|جز[ئي]ي)ه?(?!\w)")  # noqa: RUF001
# Other rows that are made from the rows around them, or are already in one of them.
_DERIVED = re.compile(
    r"\W*(?:overall|all(?:\s+\w+)?|average|avg|mean|median|min(?:imum)?|max(?:imum)?|count"
    r"|(?:(?:opening|closing|previous|prior|running|ending)\s+)?balance"
    r"|(?:balance\s+)?(?:(?:carried|brought)\s+(?:forward|down)|[cb]/[fd])"
    r"|(?:of\s+(?:which|that|these|those)|thereof|incl(?:uding|uded)?|less)\b.*"
    r"|(?:ال)?(?:متوسط|معدل|كل|رصيد)"
    r"|(?:(?:ال)?(?:رصيد|مبلغ)\s+)?(?:ال)?(?:مرحل|منقول|مدور|افتتاحي|ختامي|سابق)|ما\s+قبله"
    r"|(?:و?منها|من\s+(?:ذلك|بينها)|(?:ال)?مرحل|شامل)(?!\w).*)\W*"
)
# What a total row says besides its group: what is added up, and joining words.
_PLAIN = frozenset(
    language.fold(
        "cost costs amount amounts value values price prices spend spending expense expenses"
        " budget charges fees paid grand overall general final for of the in and by dept"
        " department departments group section category row rows all"
        " التكلفة تكلفة التكاليف تكاليف المبلغ مبلغ المبالغ مبالغ القيمة قيمة المصروفات مصروفات"
        " الميزانية ميزانية الكلي كلي الكلية العام عام النهائي نهائي الفرعي فرعي الجزئي جزئي"
        " قسم القسم إدارة الإدارة بند فئة"
    ).split()
)
_REMARKS = frozenset(
    language.fold(
        "note notes comment comments remark remarks description details reason justification"
        " ملاحظات ملاحظة وصف الوصف تفاصيل التفاصيل"
    ).split()
)


class Unclear(Exception):
    """The row that leaves the sum uncertain, and why: "label", "rows", "blank" or "outside"."""

    def __init__(self, row: int, why: str) -> None:
        super().__init__(why)
        self.row = row
        self.why = why


@dataclass(frozen=True)
class Grid:
    """The cells of a table around the column that is added up."""

    header: tuple[str, ...]
    cells: Sequence[tuple[str, ...]]
    keys: Sequence[tuple[frozenset[str], ...]]  # the spellings of the words of each cell
    amount: int  # the column
    text: frozenset[int]  # columns that can hold a label
    naming: frozenset[int]  # of these, the ones that say what a row is

    def labels(self, row: int) -> list[int]:
        return [n for n in sorted(self.text) if self.cells[row][n]]

    @cached_property
    def remarks(self) -> frozenset[int]:
        """Columns of notes, where "total" is a word like any other. The first text column
        says what a row is, whatever its name."""

        first = min(self.text, default=-1)
        return frozenset(n for n in self.text if n != first and _words(self.header[n]) & _REMARKS)


@dataclass(frozen=True)
class Label:
    """What a total row says about itself."""

    column: int
    part: bool  # a subtotal by its name
    groups: tuple[frozenset[str], ...]  # the words of each group it names
    beside: bool  # a group stands in a cell after the label
    unit: str


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(language.fold(text)))


def _group(text: str, header: Sequence[str]) -> tuple[frozenset[str], str]:
    """The words of a label that name its group, and the currency it names. "Site" says no
    more than the header of its column does, and "all sites" is no group."""

    rest = _TOTAL.sub(" ", language.fold(text))
    try:
        unit, _ = financial_math.measure(rest)
    except financial_math.NotWorked:
        unit = ""
    if unit:
        rest = financial_math.without_measure(rest)
    known = {language.stem(word) for cell in header for word in _words(cell)}
    words = frozenset(_WORD.findall(rest)) - _PLAIN
    return frozenset(w for w in words if language.stem(w) not in known), unit


def label(grid: Grid, row: int) -> Label | None:
    """How a row is labelled as a total, or None. ``Unclear`` for another derived row."""

    own, found = grid.cells[row], None
    for n in grid.labels(row):
        text = " ".join(language.fold(own[n]).split())
        short = " ".join(w for w in text.split() if w not in _PLAIN)  # "average cost"
        if n in grid.naming and (_DERIVED.fullmatch(text) or _DERIVED.fullmatch(short)):
            raise Unclear(row, "label")
        if (m := _TOTAL.search(text)) is None:
            continue
        group, unit = _group(text, grid.header)
        if group and n in grid.remarks:
            continue  # "total of 3 boxes" in a note
        found = found or (n, bool(m["part"]) or bool(_PART_AR.search(text)), group, unit)
    if found is None:
        return None
    column, part, group, unit = found
    beside = [n for n in grid.labels(row) if n != column and n not in grid.remarks]
    groups = [group] if group else []
    groups += [words for n in beside if (words := _words(own[n]))]
    return Label(column, part, tuple(groups), any(n > column for n in beside), unit)


@dataclass(frozen=True)
class Parts:
    body: tuple[int, ...]  # the rows to add up
    own: tuple[int, ...]  # the file's totals that state an amount, left out
    whole: tuple[int, ...]  # of these, the ones of the whole table
    differ: tuple[int, ...]  # of the whole ones, those that the rows do not give
    alike: tuple[int, ...]  # rows to add up that have the amount of the rows above them


def split(
    grid: Grid, labels: dict[int, Label], values: Sequence[Decimal | None], units: Sequence[str]
) -> Parts:
    """The rows that are added up and the ones that already add up others. Every row that is
    no total has a value here."""

    every = range(len(grid.cells))
    body = [i for i in every if i not in labels]
    own = [i for i in every if i in labels and values[i] is not None]
    group_of = _filled(grid, labels)

    def gives(row: int, rows: Sequence[int], least: int = 1) -> frozenset[int] | None:
        """The rows, when they add up to the amount of ``row`` in one currency."""

        unit = units[row]
        if unit and any(units[i] for i in rows):
            rows = [i for i in rows if units[i] == unit]
        if len(rows) < least or len({units[i] for i in rows}) != 1:
            return None
        summed = financial_math.total([v for i in rows if (v := values[i]) is not None])
        return frozenset(rows) if summed == values[row] else None

    def of_group(row: int, groups: Sequence[frozenset[str]]) -> list[int]:
        return [i for i in body if i != row and all(_names(group_of[i], g) for g in groups)]

    def beside(
        row: int, least: int = 1, among: Sequence[int] | None = None
    ) -> frozenset[int] | None:
        """The rows right above or right below (of those ``among`` them), up to another total
        or the end."""

        near = body if among is None else among
        before = [i for i in near if i < row]
        for start in sorted({-1, *(i for i in own if i < row)}, reverse=True):
            if found := gives(row, [i for i in before if i > start], least):
                return found
        after = [i for i in near if i > row]
        for end in sorted({len(grid.cells), *(i for i in own if i > row)}):
            if found := gives(row, [i for i in after if i < end], least):
                return found
        return None

    whole: list[int] = []
    sections: dict[int, frozenset[int]] = {}
    differ: list[int] = []
    for row in own:
        said = labels[row]
        if said.groups:
            # "Total | Engine oil": a supplier's name, unless several rows confirm it.
            least = 2 if said.beside and not said.part else 1
            named = of_group(row, said.groups)
            # A group may come back in another part of the table: "Total HR" for each region.
            found = gives(row, named, least) or beside(row, least, named)
            if found is None and not (said.part and beside(row)):
                raise Unclear(row, "rows")
        elif said.part:
            if gives(row, body) is None and beside(row) is None:
                raise Unclear(row, "rows")
        elif gives(row, body):
            whole.append(row)
        elif found := beside(row):
            sections[row] = found
        else:
            differ.append(row)
    for row in differ:
        # One stated total that is wrong is said. With a second one, or with rows on both
        # sides of it, nobody can tell what it stands for.
        same = [i for i in (*whole, *sections, *differ) if units[i] == units[row]]
        if len(same) > 1 or min(body, default=row) < row < max(body, default=row):
            raise Unclear(row, "rows")
    if sections and not whole:
        left = set(body) - {i for rows in sections.values() for i in rows}
        if left:
            raise Unclear(min(left), "outside")
    _unlabelled(grid, body, lambda i, groups: gives(i, of_group(i, groups), 2) or beside(i, 2))
    alike = _alike(body, own, lambda i, rows: bool(values[i]) and gives(i, rows, 2) is not None)
    return Parts(tuple(body), tuple(own), (*whole, *differ), tuple(differ), alike)


def _alike(
    body: Sequence[int], own: Sequence[int], same: Callable[[int, Sequence[int]], bool]
) -> tuple[int, ...]:
    """The rows with the amount of the rows above them. "Zwischensumme" is a total by a name
    that no rule knows, "Desk" a coincidence: the answer says so and leaves it open."""

    out: list[int] = []
    for row in body:
        start = max([i for i in (*own, *out) if i < row], default=-1)
        if same(row, [i for i in body if start < i < row]):
            out.append(row)
    return tuple(out)


def _filled(grid: Grid, labels: dict[int, Label]) -> list[list[frozenset[str]]]:
    """The words of each text cell, where a blank one has those of the cell above: a group is
    often written on its first row only."""

    out: list[list[frozenset[str]]] = []
    last = {n: frozenset[str]() for n in grid.text}
    for i, cells in enumerate(grid.cells):
        for n in grid.text:
            if cells[n] and not (i in labels and labels[i].column == n):
                last[n] = grid.keys[i][n] | _words(cells[n])
        out.append([last[n] for n in sorted(grid.text)])
    return out


def _names(cells: Sequence[frozenset[str]], group: frozenset[str]) -> bool:
    """Whether one of the cells has every word of the group."""

    def has(cell: frozenset[str], word: str) -> bool:
        return bool(({word} | language.forms(word)) & cell)

    return any(cell and all(has(cell, word) for word in group) for cell in cells)


def _unlabelled(
    grid: Grid,
    body: Sequence[int],
    repeats: Callable[[int, Sequence[frozenset[str]]], frozenset[int] | None],
) -> None:
    """A row that leaves out what every other row says, with just the amount that others give,
    may be a total that nobody labelled."""

    if not grid.naming:
        return
    for i in body:
        shown = grid.labels(i)
        if not shown:
            raise Unclear(i, "blank")
        others = [j for j in body if j != i]
        missing = [
            n
            for n in grid.naming
            if not grid.cells[i][n] and len(others) > 1 and all(grid.cells[j][n] for j in others)
        ]
        if missing and repeats(i, [_words(grid.cells[i][n]) for n in shown]):
            raise Unclear(i, "blank")
