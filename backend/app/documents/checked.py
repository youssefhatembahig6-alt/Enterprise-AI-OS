"""Answers the documents workflow makes by fixed rules from whole documents (plan PR 7).

Some questions are not answered by the five best passages: every department's budget
record, every document that names a role, all the steps of one procedure, the total of one
named report. For those the workflow reads the records whole, among the documents this
employee may open now, and rules read and compare what they state:

* ``read`` checks access again before any text, like the search does, and says when it
  could not read everything;
* a planner returns a ``Plan``: statements that each cite exact spans, uncited notes about
  what was and was not read, or a refusal;
* ``problem`` checks each statement before publication, from the stored text: every amount
  in it is in its quotes or is worked out from amounts in them.

No model writes or judges any of it. A hidden document and an absent one give the same
result: nothing here counts, names or hints at documents the employee cannot open.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection

from app.documents import access, financial_math, store
from app.reporting.contracts import AbstentionCode, Period

# A scan reads at most this many records, and none longer than this many characters (a
# procedure or a budget record is a few pages; a data extract is not one).
MAX_SOURCES = 60
MAX_CHARS = 200_000
MAX_TOTAL = 2_000_000  # and no more than this together
_TAG = re.compile(r"^\[[^\]]*\]\s*")


def words(listed: str) -> frozenset[str]:
    """A word list written as running text."""

    return frozenset(listed.split())


def name_of(title: str) -> str:
    return _TAG.sub("", title).strip()


@dataclass(frozen=True, slots=True)
class Source:
    """One document read whole, by an employee who may open it."""

    document_id: UUID
    title: str
    version: int
    generation: int
    text: str = field(hash=False)
    text_sha256: str
    source: str = "upload"
    source_revision: dict[str, Any] | None = field(default=None, hash=False)  # connector files
    dataset_bound: bool = False

    @property
    def name(self) -> str:
        """The title without its corpus tag ("[NT-CORPUS/budget/en] ")."""

        return name_of(self.title)


@dataclass(frozen=True, slots=True)
class Unread:
    """A document the employee may open that a scan had to leave out: too long, or one more
    than it may read. Its text was not seen, so nothing may be concluded from its absence."""

    document_id: UUID
    title: str
    generation: int
    dataset_bound: bool = False

    @property
    def name(self) -> str:
        return name_of(self.title)


@dataclass(frozen=True, slots=True)
class Span:
    source: Source
    start: int
    end: int

    @property
    def quote(self) -> str:
        return self.source.text[self.start : self.end]


@dataclass(frozen=True, slots=True)
class Worked:
    """``result`` is ``args[0] - args[1]``, or the sum of ``args``; every argument is quoted."""

    op: str  # "minus" or "sum"
    args: tuple[str, ...]
    result: str


@dataclass(frozen=True, slots=True)
class Statement:
    text: str
    spans: tuple[Span, ...]
    arabic: str | None = None  # None: translated and checked like a drafted sentence
    facts: tuple[str, ...] = ()  # names and terms that must stand in the quotes
    worked: tuple[Worked, ...] = ()
    # Where the table rows it was made from are read again before publication.
    rows: dict[str, Any] | None = field(default=None, hash=False)


Said = tuple[str, str]  # the same words in English and Arabic


@dataclass(frozen=True, slots=True)
class Stated:
    """The one figure of an answer, for comparing it with another source."""

    amount: str  # as written
    label: str  # what the document calls it
    period: Period
    quote: str = ""  # the cited words, which may qualify the amount


@dataclass(frozen=True, slots=True)
class Plan:
    statements: tuple[Statement, ...] = ()
    notes: tuple[Said, ...] = ()  # uncited: what was read and what the records leave open
    gaps: tuple[Said, ...] = ()  # uncited: something asked that is missing, so not complete
    refusal: tuple[AbstentionCode, str, Said] | None = None  # code, private reason, message
    # Search these documents only, and let the model answer (a named report's other facts).
    only: tuple[UUID, ...] = ()
    stats: dict[str, Any] = field(default_factory=dict)
    # Every document a sentence, note, gap or refusal says something about, also without a
    # citation: access to all of them is decided again at publication and at every replay.
    consulted: tuple[Source | Unread, ...] = ()
    stated: Stated | None = None  # only when the question asks to compare it


@dataclass(frozen=True, slots=True)
class Scan:
    sources: tuple[Source, ...] = ()
    unread: tuple[Unread, ...] = ()  # readable records left out for their number or length
    dropped: dict[str, int] = field(default_factory=dict)


def read(
    conn: Connection,
    user_id: UUID,
    document_ids: tuple[UUID, ...],
    patterns: tuple[str, ...] = (),
) -> Scan:
    """The eligible documents that match every pattern, read whole, the first ids first.
    Access is decided again in this transaction, for all of them at once, before any text is
    loaded. A readable one that is left out is listed, so no answer takes it for absent."""

    ids = list(document_ids)
    if patterns:
        ids = store.documents_matching(conn, ids, patterns, MAX_SOURCES + 1)
    rows = store.load_documents(conn, ids)
    allowed = access.documents_access(conn, user_id, list(rows.values()))
    dropped: dict[str, int] = {}
    open_now: list[tuple[store.DocumentRow, int]] = []
    for row in (rows[i] for i in ids if i in rows):
        if row.deleted_at is not None or row.active_generation is None:
            dropped["document_changed"] = dropped.get("document_changed", 0) + 1
        elif not allowed[row.id].read.allowed:
            dropped["access_recheck"] = dropped.get("access_recheck", 0) + 1
        else:
            open_now.append((row, row.active_generation))
    texts = store.load_texts(conn, [r.id for r, _ in open_now[:MAX_SOURCES]], MAX_CHARS)
    total = 0
    sources: list[Source] = []
    unread: list[Unread] = []
    for row, generation in open_now:
        found = texts.get(row.id)
        total += len(found.canonical_text) if found is not None else 0
        if found is None or total > MAX_TOTAL:
            bound = row.required_dataset_id is not None
            unread.append(Unread(row.id, row.title, generation, bound))
            continue
        sources.append(
            Source(
                document_id=row.id,
                title=row.title,
                version=found.version,
                generation=found.generation,
                text=found.canonical_text,
                text_sha256=found.text_sha256,
                source=row.source,
                source_revision=found.source_revision,
                dataset_bound=row.required_dataset_id is not None,
            )
        )
    return Scan(
        tuple(sorted(sources, key=lambda s: (s.name.casefold(), str(s.document_id)))),
        tuple(unread),
        dropped,
    )


def trimmed(source: Source, start: int, end: int) -> Span:
    """The span without the spaces and list marks around it."""

    body = source.text[start:end]
    lead = re.match(r"[\s>*\u2022-]*", body)
    start += lead.end() if lead else 0
    return Span(source, start, start + len(source.text[start:end].rstrip()))


def passages(conn: Connection, plan: Plan) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The plan as the workflow's passages (one per cited span, tied to the indexed chunk it
    starts in) and planned sentences. A span outside every indexed chunk raises."""

    spans: list[Span] = list(dict.fromkeys(s for st in plan.statements for s in st.spans))
    chunks = store.chunks_at(
        conn, [(s.source.document_id, s.source.generation, s.start) for s in spans]
    )
    out: list[dict[str, Any]] = []
    for number, (span, chunk) in enumerate(zip(spans, chunks, strict=True), start=1):
        if chunk is None:
            raise LookupError("span_not_indexed")
        out.append(
            {
                "source_id": f"s{number}",
                "point_id": str(chunk.point_id),
                "document_id": str(span.source.document_id),
                "title": span.source.title,
                "dataset_bound": span.source.dataset_bound,
                "version": span.source.version,
                "generation": span.source.generation,
                "char_start": span.start,
                "char_end": span.end,
                "page": chunk.page,
                "heading_path": chunk.heading_path,
                "prefix": chunk.prefix,
                "span_text": span.quote,
                "text_sha256": span.source.text_sha256,
                "score": 1.0,
                "source": span.source.source,
                "source_revision": span.source.source_revision,
            }
        )
    number_of = {span: f"s{i}" for i, span in enumerate(spans, start=1)}
    planned = [
        {
            "text": st.text,
            "arabic": st.arabic,
            "cites": [number_of[s] for s in st.spans],
            "facts": list(st.facts),
            "worked": [{"op": w.op, "args": list(w.args), "result": w.result} for w in st.worked],
            "rows": st.rows,
        }
        for st in plan.statements
    ]
    return out, planned


# A number is read whole or not at all: "$119.35M" is never "$119.3", and "1.234.567" is none.
_NUMBER = r"(?>\d(?:[\d,]*\d)?(?:\.\d+)?)(?![.,]?\d)"
_MINUS = r"[-\u2212]"  # directly before the amount, and not a hyphen after a word or number
_SCALE = r"(?:\s?(?:(?i:thousand|million|billion|trillion|mn|bn)|[KkMmBb])\b)?"
CURRENCY = rf"(?:US\$|[$€£₹]|\b{financial_math.CURRENCY_CODE}\b)"
# As written, with its sign and scale. An amount in brackets is judged where it stands.
AMOUNT = re.compile(
    rf"(?<![^\w.,%)]{_MINUS})(?<!^{_MINUS})(?:(?<![\w.,%)]){_MINUS})?{CURRENCY}\s?{_MINUS}?{_NUMBER}{_SCALE}"
    rf"|(?<![\w.,]){_MINUS}?{_NUMBER}{_SCALE}\s?{CURRENCY}"
)
_BARE = re.compile(rf"(?<![\w.,]){_MINUS}?{_NUMBER}(?![\w%])")
_CURRENCIES = re.compile(CURRENCY)
# "budget (USD 5)" repeats an amount in brackets; ": (USD 5)" and "| (USD 5)" are negative.
_REPEATED = re.compile(r"\b(?!(?:was|were|is|are|of|at|to|by)\b)[^\W\d_]+\s*\($", re.I)
Money = tuple[Decimal, str]


def bracketed(text: str, start: int, end: int) -> bool:
    """Whether the brackets around ``text[start:end]`` hold nothing else."""

    return text[:start].rstrip().endswith("(") and text[end:].lstrip().startswith(")")


def written(text: str, start: int, end: int) -> str:
    """The amount at ``text[start:end]``, with its brackets when they make it negative."""

    alone = bracketed(text, start, end) and not _REPEATED.search(text[:start].rstrip())
    return f"({text[start:end]})" if alone else text[start:end]


def money(written: str) -> Money:
    """An amount as written ("$1,200.50", "EGP 750", "-$5", "($5)", "$1.2 million") as a
    signed number and its currency."""

    inside = re.fullmatch(r"\(\s*(.+?)\s*\)", written.strip())
    figure = financial_math.single(inside[1] if inside else written)
    if inside and figure.value < 0:
        raise financial_math.NotWorked("two signs on one amount")
    return figure.value.copy_negate() if inside else figure.value, figure.unit


def _readings(text: str, found: re.Match[str], unit: str = "") -> set[Money]:
    """What an amount in a text may say: itself, or its negative when brackets hold it."""

    value, own = money(f"{unit} {found.group(0)}" if unit else found.group(0))
    if not bracketed(text, found.start(), found.end()):
        return {(value, own)}
    negative = (value.copy_negate(), own)
    repeated = _REPEATED.search(text[: found.start()].rstrip())
    return {negative, (value, own)} if repeated else {negative}


def _stated(quotes: list[str]) -> set[Money]:
    """The amounts of the quotes. A table keeps the currency in its own column or header, so
    a bare number has the quotes' currency when they name exactly one."""

    clean = [q.replace("**", "") for q in quotes]
    out = {m for q in clean for a in AMOUNT.finditer(q) for m in _readings(q, a)}
    units = {money(f"{c} 1")[1] for q in clean for c in _CURRENCIES.findall(q)}
    if len(units) == 1:
        (unit,) = units
        # Without the amounts read above, or "-$5" would also say 5.
        rest = [AMOUNT.sub(lambda m: "\x00" * len(m.group(0)), q) for q in clean]
        out |= {m for q in rest for n in _BARE.finditer(q) for m in _readings(q, n, unit)}
    return out


def problem(sentence: dict[str, Any], quotes: list[str]) -> str | None:
    """Why a planned sentence does not follow from its quotes, or None. The amounts it
    states are compared as signed numbers with their currency, never as text."""

    said = "\n".join(quotes)
    plain = " ".join(said.replace("**", "").split()).casefold()
    for fact in sentence["facts"]:
        if " ".join(fact.split()).casefold() not in plain:
            return "a name is not in the quote"
    if sentence.get("rows"):
        return None  # ``table_rows.problem`` makes the whole sentence again
    text = sentence["text"].replace("**", "")
    if not (sentence["worked"] or AMOUNT.search(text)):
        return None
    try:
        stated = _stated(quotes)
        for step in sentence["worked"]:
            args, result = [money(a) for a in step["args"]], money(step["result"])
            if not set(args) <= stated:
                return "a worked amount is not in the quote"
            if len({unit for _, unit in [*args, result]}) != 1:
                return "a worked amount mixes currencies"
            first, *rest = (value for value, _ in args)
            total = first - sum(rest) if step["op"] == "minus" else first + sum(rest)
            if total != result[0]:
                return "a worked amount is wrong"
            stated = stated | {result}
        if any(not _readings(text, amount) & stated for amount in AMOUNT.finditer(text)):
            return "an amount is not in the quote"
    except financial_math.NotWorked:
        return "an amount could not be read"
    return None


def both(*said: Said) -> Said:
    """Several fixed messages as one."""

    return " ".join(s[0] for s in said), " ".join(s[1] for s in said)


def joined(names: list[str]) -> str:
    """ "A", "A and B", "A, B and C"."""

    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def joined_arabic(names: list[str]) -> str:
    """The same list with the Arabic comma and "and"."""

    if len(names) == 1:
        return names[0]
    space = " " if names[-1][:1].isascii() else ""  # the "and" joins an Arabic word only
    return f"{'\u060c '.join(names[:-1])} \u0648{space}{names[-1]}"


def with_named(plan: Plan, scan: Scan) -> Plan:
    """The plan with every scanned document whose title its words mention also listed as
    consulted, whichever rule wrote them."""

    said = [*plan.notes, *plan.gaps, *((plan.refusal[2],) if plan.refusal else ())]
    texts = [s.text for s in plan.statements] + [english for english, _ in said]
    seen: tuple[Source | Unread, ...] = (*scan.sources, *scan.unread)
    named = [d for d in seen if any(d.name in t for t in texts)]
    return replace(plan, consulted=tuple(dict.fromkeys((*plan.consulted, *named))))
