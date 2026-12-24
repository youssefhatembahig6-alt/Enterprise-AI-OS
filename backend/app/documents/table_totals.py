"""Which rows of a table add up others, so that a total counts every amount once.

A subtotal can stand in any column ("HR | Subtotal | 15", "HR total", "North | HR | | Subtotal"),
above or below its rows, for a group that is written once or on every row, and inside another
subtotal. Its label alone does not settle it: a supplier can be called Total. So a labelled
row is left out of the sum only when its amount is what the rows it can stand for give, in one
currency. A label that fits no rows, an amount without a label that repeats the others, and
rows that stand outside the file's total make the sum uncertain, and ``Unclear`` is raised.

A row can also be a total without such a label ("HR aggregate", "Combined cost"), and an item
can have the amount of the rows above it. What such a row is follows from its name, from the
rows around it and from the file's own totals. Where they leave it open it is reported in
``Parts.open``: there is then no one sum of the column.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import cached_property

from app.documents import financial_math, language

_WORD = re.compile(r"[^\W_]+")
_TOTAL = re.compile(
    r"(?<!\w)(?:(?P<part>sub)[- ]?)?(?:totals?|tot|ttl)(?!\w)"
    r"|(?<!\w)[وب]?(?:ال)?(?:مجموع|اجمالي(?:ه|ات)?|جمله)(?!\w)"  # noqa: RUF001
)
# Other words for a sum. Each has another meaning too ("combined printer", "concrete
# aggregate", "جمع النفايات"), so the words beside it decide: see ``_kind``.
_SUM = re.compile(
    r"(?<!\w)(?:(?P<said>sums?|summation|aggregates?)|(?P<joint>(?:ال)?(?:مجمعه?|حصيله))|(?P<after>combined|altogether|together|summed"
    r"|aggregated|معا|سويا|(?:ال)?مجتمع(?:ه|ين))|(?P<only>\w*(?:summe|totaa?l(?:e|es)?)"  # noqa: RUF001
    r"|(?:ins)?gesamt|somme|totaux|suma|somma|toplam|итого|всего"
    r"|(?:ال)?(?:حاصل|محصله)|مجمل|اجمال|\N{GREEK SMALL LETTER SIGMA})"
    r"|overall|all|everything|cumulative|(?:ال)?(?:جمع|جميع|كليه?)|كافه|كل)(?!\w)|(?P<sign>∑)"
)
_SAID = frozenset(("sum", "sums", "summation", "aggregate", "aggregates"))
_SUM_OF = re.compile(
    r"(?<!\w)(?:sums?|summation|aggregates?)(?:\s*:|\s+(?:of|for|from|over|total)(?!\w))"
)
# "Stationery total", "إجمالي القرطاسية": the total of what it names. "Total station" may be an
# instrument.
_TOTAL_OF = re.compile(
    r"(?<!\w)(?:sub[- ]?)?totals?(?:\W*$|\s*:|\s+(?:of|for)(?!\w))|(?:مجموع|اجمالي)\s+\w"
)
# "All items", which stands for the whole table or for all that is above it.
_EVERY = re.compile(r"(?<!\w)(?:all|overall|everything|(?:ال)?جميع|كافه|كل|مجمل)(?!\w)")
# A price that is called a sum.
_PRICE = re.compile(
    r"(?<!\w)(?:(?:lump|provisional|contract|agreed)\s+sum|sum\s+(?:insured|assured))(?!\w)"
)
# "Concrete aggregate" is gravel.
_GRAVEL = frozenset(
    language.fold(
        "concrete stone stones crushed gravel sand coarse fine recycled lightweight granite"
        " limestone basalt mineral natural washed graded road base building construction"
    ).split()
)
_PART_AR = re.compile(r"(?<!\w)(?:ال)?(?:فرعي|جز[ئي]ي)ه?(?!\w)")  # noqa: RUF001
# A longer period stands for the shorter ones beside it: "H1" for "Q1" and "Q2".
_PERIODS = [
    re.compile(rf"\W*(?:{name})(?:\W*(?:fy|year|عام|سنه)?\W*\d{{2,4}})?\W*")
    for name in (
        r"q[1-4]|[1-4]q|(?:first|second|third|fourth|1st|2nd|3rd|4th)\s+quarter"
        r"|(?:ال)?ربع\s+(?:ال)?(?:اول|ثاني|ثالث|رابع)",
        r"h[12]|[12]h|(?:first|second|1st|2nd)\s+half|(?:ال)?نصف\s+(?:ال)?(?:اول|ثاني)",
        r"fy|ytd|year\s+to\s+date|full\s+year|(?:ال)?سنه(?:\s+كامله)?|(?:ال)?عام(?:\s+كامل)?",
    )
]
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
_MEASURES = frozenset(
    language.fold(
        "cost costs amount amounts value values price prices spend spending expense expenses"
        " budget charges fees"
        " التكلفة تكلفة التكاليف تكاليف المبلغ مبلغ المبالغ مبالغ القيمة قيمة المصروفات مصروفات"
        " الميزانية ميزانية"
    ).split()
)
# "Sum of above", "ما سبق": the rows beside it, and not the whole table.
_NEAR = frozenset(
    language.fold(
        "above below preceding these those far أعلاه أدناه سبق السابقة المذكورة"  # "so far"
    ).split()
)
# What a total row says besides its group: what is added up, and joining words.
_PLAIN = (
    _MEASURES
    | _NEAR
    | frozenset(
        language.fold(
            "paid grand overall general final for of the in and by dept so items item lines line"
            " entries entry"
            " department departments group section category row rows all"
            " الكلي كلي الكلية العام عام النهائي نهائي الفرعي فرعي الجزئي جزئي"
            " قسم القسم إدارة الإدارة بند فئة البنود بنود الأصناف الصفوف ما"
        ).split()
    )
)
# "Net cost", "Amount due": no item is named, and no total either. "Stationery" under a pen and
# a book is no item beside them, though it is one under other kinds of things.
_NO_ITEM = frozenset(
    language.fold(
        "net gross due payable result whole entire full صافي الصافي مستحق المستحق الناتج"
        " summary ملخص"
        " stationery supplies equipment materials furniture hardware software services utilities"
        " accessories consumables tools goods products travel training maintenance operating"
        " capital other others misc miscellaneous sundry general office"
        " قرطاسية القرطاسية مستلزمات المستلزمات معدات المعدات مواد المواد أثاث الأثاث أجهزة"
        " الأجهزة خدمات الخدمات أدوات الأدوات سلع منتجات السفر سفر التدريب تدريب الصيانة صيانة"
        " أخرى متنوعة متفرقات نثريات مكتبية المكتبية المكتب"
    ).split()
)
_TEAMS = frozenset(
    language.fold(
        "hr it finance accounting sales marketing operations ops legal admin administration"
        " procurement purchasing logistics engineering security support management quality"
        " الموارد البشرية المالية المحاسبة المبيعات التسويق العمليات القانونية المشتريات تقنية"
        " التقنية المعلومات الهندسة"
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
    others: Sequence[Sequence[Decimal | None]] = ()  # the other columns of numbers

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
    # "total": it says so, and has to fit its rows. Else it is a total only when it fits them:
    # "likely" is then taken for one, and with "either" it may still be an item.
    kind: str = "total"
    near: bool = False  # it stands for the rows beside it, where a plain "Total" is for all
    every: bool = False  # and for all of them


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(language.fold(text)))


def _group(text: str, header: Sequence[str]) -> tuple[frozenset[str], str]:
    """The words of a label that name its group, and the currency it names. "Site" says no
    more than the header of its column does, and "all sites" is no group."""

    rest = _SUM.sub(" ", _TOTAL.sub(" ", language.fold(text)))
    try:
        unit, _ = financial_math.measure(rest)
    except financial_math.NotWorked:
        unit = ""
    if unit:
        rest = financial_math.without_measure(rest)
    known = {language.stem(word) for cell in header for word in _words(cell)}
    words = frozenset(w for w in _WORD.findall(rest) if not w.isdigit()) - _PLAIN
    return frozenset(w for w in words if language.stem(w) not in known), unit


def _kind(grid: Grid, text: str, group: frozenset[str]) -> str | None:
    """How sure another word for a sum is to mean one, from the words beside it."""

    found = list(_SUM.finditer(text))
    if not found:
        return None
    if _PRICE.search(text):
        return "either"
    if (
        not group - _TEAMS
        or _SUM_OF.search(text)
        or any(m["only"] for m in found)
        or _is_group(grid, group)
    ):
        return "total"  # nothing is named but a measure, a department or a group of the table
    last = _WORD.findall(text)[-1]
    if any(m["after"] == last for m in found):
        return "total"  # "pens and books combined"
    measured = bool(_words(text) & _MEASURES)
    if any(m["said"] for m in found):  # "stationery sum", "aggregate stationery cost"
        return "likely" if measured or (last in _SAID and not group & _GRAVEL) else "either"
    # "All stationery costs", but "combined printer cost" can be the cost of one printer.
    joint = any(m["after"] or m["joint"] for m in found)
    return "likely" if measured and not joint else "either"


def _is_group(grid: Grid, group: frozenset[str]) -> bool:
    """Whether the words are a cell that several rows share, beside what each of them is."""

    if len(grid.naming) < 2:
        return False
    cells = [c[n] for c in grid.cells for n in grid.naming if c[n]]
    return sum(_words(c) == group for c in cells) > 1


def label(grid: Grid, row: int) -> Label | None:
    """How a row is labelled as a total, or None. ``Unclear`` for another derived row."""

    own, found = grid.cells[row], None
    for n in grid.labels(row):
        text = " ".join(language.fold(own[n]).split())
        rest = _SUM.sub(" ", text)
        short = " ".join(w for w in rest.split() if w not in _PLAIN)  # "average cost"
        if n in grid.naming and (_DERIVED.fullmatch(text) or _DERIVED.fullmatch(short)):
            raise Unclear(row, "label")
        group, unit = _group(text, grid.header)
        total, kind = _TOTAL.search(text), None
        if total is None and n not in grid.remarks:
            kind = _kind(grid, text, group)
            if n not in grid.naming and (kind != "total" or len(_words(text)) < 2):
                kind = None  # a material of the type "aggregate"
        if (total is None and kind is None) or (group and n in grid.remarks):
            continue  # "total of 3 boxes" in a note
        if found is None or (total is not None and found.kind != "total"):
            part = total is not None and (bool(total["part"]) or bool(_PART_AR.search(text)))
            near = kind is not None or bool(_words(text) & _NEAR)
            near |= bool(group and _TOTAL_OF.search(text))
            named = (group,) if group else ()
            every = bool(_EVERY.search(text))
            found = Label(n, part, named, False, unit, kind or "total", near, every)
    if found is None:
        return None
    beside = [n for n in grid.labels(row) if n != found.column and n not in grid.remarks]
    groups = (*found.groups, *(words for n in beside if (words := _words(own[n]))))
    return replace(found, groups=groups, beside=any(n > found.column for n in beside))


@dataclass(frozen=True)
class Parts:
    body: tuple[int, ...]  # the rows to add up
    own: tuple[int, ...]  # the file's totals that state an amount, left out
    whole: tuple[int, ...]  # of these, the ones of the whole table
    differ: tuple[int, ...]  # of the whole ones, those that the rows do not give
    partial: bool = False  # a row that says it is for all stands for a part of them only
    open: tuple[int, ...] = ()  # rows of ``body`` that are totals or items: nothing settles it
    counted: tuple[int, ...] = ()  # items with the amount of the rows above them


class _Sums:
    """Which rows give the amount of another one, in one currency."""

    def __init__(self, values: Sequence[Decimal | None], units: Sequence[str]) -> None:
        self.exact = _whole_numbers(values)
        self.units = units

    def gives(self, row: int, rows: Sequence[int], least: int = 1) -> frozenset[int] | None:
        """The rows, when they add up to the amount of ``row``."""

        unit = self.units[row]
        if unit and any(self.units[i] for i in rows):
            rows = [i for i in rows if self.units[i] == unit]
        if len(rows) < least or len({self.units[i] for i in rows}) != 1:
            return None
        return frozenset(rows) if self._sum(rows) == self.exact[row] else None

    def _sum(self, rows: Iterable[int]) -> int:
        return sum(v for i in rows if (v := self.exact[i]) is not None)

    def beside(
        self, row: int, rows: Sequence[int], own: Sequence[int], least: int = 1
    ) -> frozenset[int] | None:
        """The rows right above or right below, up to another total or the end."""

        before = [i for i in rows if i < row]
        for start in sorted({-1, *(i for i in own if i < row)}, reverse=True):
            if found := self.gives(row, [i for i in before if i > start], least):
                return found
        after = [i for i in rows if i > row]
        for end in sorted({len(self.units), *(i for i in own if i > row)}):
            if found := self.gives(row, [i for i in after if i < end], least):
                return found
        return None

    def run(self, row: int, rows: Sequence[int], *, below: bool = True) -> frozenset[int] | None:
        """Two or more of the rows right above, or right below, however many it takes."""

        exact, units, unit, wanted = self.exact, self.units, self.units[row], self.exact[row]
        above = [i for i in reversed(rows) if i < row]
        for side in (above, [i for i in rows if i > row] if below else []):
            taken: list[int] = []
            summed = 0
            for i in side:
                if units[i] != unit and unit and units[i]:
                    continue
                if taken and units[i] != units[taken[0]]:
                    break
                taken.append(i)
                summed += exact[i] or 0
                if summed == wanted and len(taken) > 1:
                    return frozenset(taken)
        return None

    def by_chance(self, rows: Sequence[int]) -> frozenset[int]:
        """The rows where equal sums are nothing rare among such round amounts: beside 10, 5
        and 20, 15 is three steps of 5. 2,221.66 beside 1,234.56 and 987.10 is many thousand."""

        steps = dict.fromkeys(self.units, 0)
        for i in rows:
            steps[self.units[i]] = math.gcd(steps[self.units[i]], self.exact[i] or 0)
        return frozenset(
            i for i in rows if abs(self.exact[i] or 0) <= CHANCE_STEPS * steps[self.units[i]]
        )


CHANCE_STEPS = 100


def _whole_numbers(values: Sequence[Decimal | None]) -> list[int | None]:
    """The amounts in their smallest unit, so that sums and comparisons are exact."""

    ratios = [None if v is None else v.as_integer_ratio() for v in values]
    size = math.lcm(*(r[1] for r in ratios if r is not None))
    return [None if r is None else r[0] * (size // r[1]) for r in ratios]


def split(
    grid: Grid, labels: dict[int, Label], values: Sequence[Decimal | None], units: Sequence[str]
) -> Parts:
    """The rows that are added up and the ones that already add up others. Every row that is
    not labelled a total has a value here."""

    sums = _Sums(values, units)
    sure = {i: said for i, said in labels.items() if said.kind == "total"}
    roles = _roles(grid, labels, sums)
    if not roles:
        return _split(grid, sure, sums, {})
    likely, unclear, items, stray = (
        frozenset(i for i, role in roles.items() if role.kind == kind)
        for kind in ("likely", "either", "item", "stray")
    )
    here = {"", *(units[i] for i in roles)}

    def taken(totals: frozenset[int]) -> Parts | None:
        """The parts with these rows as totals, when the file's own totals agree."""

        more = {
            i: Label(max(grid.labels(i), default=-1), True, (), False, "", near=True)
            for i in totals
        }
        try:
            parts = _split(grid, {**sure, **more}, sums, {i: roles[i].rows for i in totals})
        except Unclear:
            return None
        if any(units[i] in here for i in parts.differ):
            return None
        # "Camping sum" that is no sum of the rows is an item when the file's total says so.
        return parts if not stray or confirmed(parts) else None

    def confirmed(parts: Parts) -> bool:
        return any(units[i] in here for i in parts.whole)

    readings = dict.fromkeys((likely, likely | unclear, frozenset[int](), frozenset(roles) - stray))
    fitting = {totals: parts for totals in readings if (parts := taken(totals)) is not None}
    # "Sum of all items" stands for all of them, where any reading lets it.
    full = {totals: parts for totals, parts in fitting.items() if not parts.partial}

    def possible(totals: frozenset[int], rows: frozenset[int]) -> frozenset[int]:
        """Which of the rows could be totals as well: all of them, or some only by themselves."""

        def fits(more: frozenset[int]) -> bool:
            parts = taken(totals | more)
            return parts is not None and not (full and parts.partial)

        if not rows or fits(rows):
            return rows
        return frozenset(i for i in sorted(rows)[:MAX_TRIED] if fits(frozenset({i})))

    for totals, parts in (full or fitting).items():
        # Another reading than the likely one takes a total of the whole table to confirm it.
        if totals != likely and not confirmed(parts):
            continue
        still = possible(totals, unclear) if totals == likely else frozenset[int]()
        if len(still) > 1 and taken(totals | still) is None:
            break  # either, but not both
        counted = possible(totals, items - totals)
        return replace(parts, open=tuple(sorted(still)), counted=tuple(sorted(counted)))
    parts = _split(grid, sure, sums, {})  # says what does not agree
    if stray:
        raise Unclear(min(stray), "rows")
    if likely or unclear:
        raise Unclear(min(likely | unclear), "label")
    return parts


MAX_TRIED = 5


@dataclass(frozen=True)
class _Role:
    """What a row may be that is not labelled a total and has the amount of other rows."""

    # "likely" a total, "either", or an "item" that is equal by chance. A "stray" one is called
    # a sum and equal to nothing.
    kind: str
    rows: frozenset[int]  # the ones it is equal to


def _roles(grid: Grid, labels: dict[int, Label], sums: _Sums) -> dict[int, _Role]:
    every = range(len(grid.cells))
    own = [i for i in every if i in labels and labels[i].kind == "total"]
    body = [i for i in every if i not in own]
    names = _filled(grid, {i: labels[i] for i in own})
    blocks, common = _blocks(sums, body), sums.by_chance(body)
    groups: dict[tuple[int, frozenset[str]], list[int]] = {}
    for i in body:
        for key in enumerate(names[i]):
            groups.setdefault(key, []).append(i)
    out: dict[int, _Role] = {}
    for row in body:
        if not sums.exact[row]:
            continue
        said, chance = labels.get(row), row in common
        totals = [*own, *(i for i, role in out.items() if role.kind != "item")]
        found = blocks.get(row)
        above = [i for i in body if i < row]
        # Up to an unclear row, which is then a total; with it as an item; or past it.
        for before, rows in ((totals, above), (own, above), (own[:0], _without(above, totals))):
            start = max((t for t in before if t < row), default=-1)
            found = found or sums.gives(row, [i for i in rows if i > start], 2)
        for key in enumerate(names[row]):
            if found is None and key[1] and len(groups[key]) > 2:
                found = sums.run(row, groups[key], below=False)
        if found is None:
            others = _without(body, totals)
            found = sums.beside(row, others, totals, 2) if said is not None else None
            found = found or sums.run(row, others)
            # Two rows of round amounts that make a third are nothing to mention.
            if (
                found
                and said is None
                and chance
                and not _names_nothing(grid, names, row, found)
                and not _longer_period(grid, row, found)
            ):
                continue
        item = _has_code(grid, row, body)
        if found is None:
            if said is not None and said.kind == "likely" and not item:
                out[row] = _Role("stray", frozenset())
            continue
        beside = _other_numbers(grid, row, found)
        if _longer_period(grid, row, found):
            out[row] = _Role("likely", found)
        elif said is not None and said.kind == "likely":
            out[row] = _Role("either" if item or beside == "item" else "likely", found)
        elif item or beside == "item":
            out[row] = _Role("item", found)
        elif (
            said is not None
            or not chance
            or row in blocks
            or beside == "total"
            or _names_nothing(grid, names, row, found)
        ):
            out[row] = _Role("either", found)
        else:
            out[row] = _Role("item", found)
    return out


def _without(rows: Sequence[int], left_out: Iterable[int]) -> list[int]:
    out = frozenset(left_out)
    return [i for i in rows if i not in out]


def _blocks(sums: _Sums, body: Sequence[int]) -> dict[int, frozenset[int]]:
    """The rows that close (or open) a block of others with its sum, where two or more such
    blocks make up the whole table: "Pen 10, Book 5, Stationery 15, Router 20, Switch 7,
    Network 27"."""

    if len({sums.units[i] for i in body}) != 1:
        return {}
    for rows in (body, body[::-1]):
        out: dict[int, frozenset[int]] = {}
        block: list[int] = []
        for i in rows:
            if sums.exact[i] and sums.gives(i, block, 2):
                out[i], block = frozenset(block), []
            else:
                block.append(i)
        if not block and len(out) > 1:
            return out
    return {}


def _other_numbers(grid: Grid, row: int, found: Iterable[int]) -> str | None:
    """What the other columns of numbers say about a row with the amount of ``found``: a total
    has the sum of their quantities, or none; an item has a quantity or a price of its own."""

    said = None
    for column in grid.others:
        values = _whole_numbers([column[row], *(column[i] for i in found)])
        own, rest = values[0], [v for v in values[1:] if v is not None]
        if len(rest) < len(values) - 1 or len(set(values)) == 1:
            continue  # a column with gaps, or with the same number everywhere
        if own is not None and own != sum(rest):
            return "item"
        said = "total"
    return said


def _longer_period(grid: Grid, row: int, found: Iterable[int]) -> bool:
    def level(i: int) -> int:
        cells = [language.fold(grid.cells[i][n]) for n in grid.labels(i)]
        return max(
            (k for k, p in enumerate(_PERIODS, 1) if any(map(p.fullmatch, cells))), default=0
        )

    return level(row) > max(map(level, found))


def _has_code(grid: Grid, row: int, body: Sequence[int]) -> bool:
    """Whether the row has a code or date of its own like every other one ("WA-03")."""

    def coded(cell: str) -> bool:
        return re.fullmatch(r"(?=\S*\d)(?=\S*[^\W\d_]|\d+[-/]\d+)\S+", cell) is not None

    return any(
        coded(grid.cells[row][n])
        and all(coded(grid.cells[i][n]) for i in body)
        and sum(grid.cells[i][n] == grid.cells[row][n] for i in body) == 1
        for n in range(len(grid.header))
        if n != grid.amount
    )


def _names_nothing(
    grid: Grid, names: Sequence[Sequence[frozenset[str]]], row: int, found: Iterable[int]
) -> bool:
    """Whether the name of a row is no item beside the rows it is equal to: "Net cost", "HR
    costs" or "Pen and book" under a pen and a book, but not "HR costs" under "IT costs"."""

    def has(i: int, word: str) -> bool:
        one = word.removesuffix("s")  # "pens and books"
        return any(one in cell for cell in names[i]) or _names(names[i], frozenset({word}))

    def said(i: int) -> set[str]:
        words = {w for n in grid.naming for w in _words(grid.cells[i][n])}
        words -= _PLAIN | _NO_ITEM | _TEAMS
        return {w for w in words if not all(has(j, w) for j in rows)}

    rows = list(found)
    mine = said(row)
    if not mine:
        return all(said(i) for i in rows)
    return all(any(has(i, w) for i in rows) for w in mine) and not any(
        all(has(i, w) for w in mine) for i in rows
    )


def _split(
    grid: Grid, labels: dict[int, Label], sums: _Sums, fits: dict[int, frozenset[int]]
) -> Parts:
    """The parts when just the labelled rows are totals. ``fits`` has the rows that some of
    them are known to stand for."""

    every, units = range(len(grid.cells)), sums.units
    body = [i for i in every if i not in labels]
    own = [i for i in every if i in labels and sums.exact[i] is not None]
    group_of = _filled(grid, labels)

    def of_group(row: int, groups: Sequence[frozenset[str]]) -> list[int]:
        return [i for i in body if i != row and all(_names(group_of[i], g) for g in groups)]

    def beside(row: int) -> frozenset[int] | None:
        near = sums.beside(row, body, own)
        return near or (sums.run(row, body) if labels[row].near else None)

    partial = False
    whole: list[int] = []
    sections: dict[int, frozenset[int]] = {}
    differ: list[int] = []
    for row in own:
        said = labels[row]
        if row in fits and fits[row] <= set(body):
            continue
        if said.groups:
            # "Total | Engine oil": a supplier's name, unless several rows confirm it.
            least = 2 if said.beside and not said.part else 1
            named = of_group(row, said.groups)
            # A group may come back in another part of the table: "Total HR" for each region.
            found = sums.gives(row, named, least) or sums.beside(row, named, own, least)
            # "HR aggregate" where no row says HR.
            free = said.part or (said.near and not named)
            if found is None and not (free and beside(row)):
                raise Unclear(row, "rows")
        elif said.part:
            if sums.gives(row, body) is None and beside(row) is None:
                raise Unclear(row, "rows")
        elif sums.gives(row, body):
            whole.append(row)
        elif found := beside(row):
            partial |= said.every and sums.beside(row, body, own) is None
            if not said.near:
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
    _unlabelled(
        grid,
        body,
        lambda i, groups: (sums.gives(i, of_group(i, groups), 2) or sums.beside(i, body, own, 2)),
    )
    return Parts(tuple(body), tuple(own), (*whole, *differ), tuple(differ), partial)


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
