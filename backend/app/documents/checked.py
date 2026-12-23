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
from app.reporting.contracts import AbstentionCode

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
    text: str
    text_sha256: str
    source: str = "upload"
    source_revision: dict[str, Any] | None = None
    dataset_bound: bool = False

    @property
    def name(self) -> str:
        """The title without its corpus tag ("[NT-CORPUS/budget/en] ")."""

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


Said = tuple[str, str]  # the same words in English and Arabic


@dataclass(frozen=True, slots=True)
class Plan:
    statements: tuple[Statement, ...] = ()
    notes: tuple[Said, ...] = ()  # uncited: what was read and what the records leave open
    gaps: tuple[Said, ...] = ()  # uncited: something asked that is missing, so not complete
    refusal: tuple[AbstentionCode, str, Said] | None = None  # code, private reason, message
    # Search these documents only, and let the model answer (a named report's other facts).
    only: tuple[UUID, ...] = ()
    stats: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Scan:
    sources: tuple[Source, ...] = ()
    unread: int = 0  # readable records left out for their number or length
    dropped: dict[str, int] = field(default_factory=dict)


def read(
    conn: Connection,
    user_id: UUID,
    document_ids: tuple[UUID, ...],
    patterns: tuple[str, ...] = (),
) -> Scan:
    """The eligible documents that match every pattern, read whole. Access is decided again
    in this transaction, for all of them at once, before any text is loaded."""

    ids = list(document_ids)
    if patterns:
        ids = store.documents_matching(conn, ids, patterns, MAX_SOURCES + 1)
    unread = max(0, len(ids) - MAX_SOURCES)
    rows = store.load_documents(conn, ids[:MAX_SOURCES])
    allowed = access.documents_access(conn, user_id, list(rows.values()))
    dropped: dict[str, int] = {}
    open_now: list[store.DocumentRow] = []
    for row in rows.values():
        if row.deleted_at is not None or row.active_generation is None:
            dropped["document_changed"] = dropped.get("document_changed", 0) + 1
        elif not allowed[row.id].read.allowed:
            dropped["access_recheck"] = dropped.get("access_recheck", 0) + 1
        else:
            open_now.append(row)
    texts = store.load_texts(conn, [r.id for r in open_now], MAX_CHARS)
    total = 0
    for document_id in list(texts):
        total += len(texts[document_id].canonical_text)
        if total > MAX_TOTAL:
            del texts[document_id]
    sources = [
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
        for row in open_now
        if (found := texts.get(row.id)) is not None
    ]
    return Scan(
        tuple(sorted(sources, key=lambda s: (s.name.casefold(), str(s.document_id)))),
        unread + len(open_now) - len(sources),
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
        }
        for st in plan.statements
    ]
    return out, planned


_NUMBER = r"\d(?:[\d,]*\d)?(?:\.\d+)?"  # not the comma after it
CURRENCY = rf"(?:US\$|[$€£₹]|\b{financial_math.CURRENCY_CODE}\b)"
AMOUNT = re.compile(rf"{CURRENCY}\s?{_NUMBER}|(?<![\w.,]){_NUMBER}\s?{CURRENCY}")
_BARE = re.compile(rf"(?<![\w.,]){_NUMBER}(?![\w%]|[.,]\d)")
_CURRENCIES = re.compile(CURRENCY)
Money = tuple[Decimal, str]


def money(written: str) -> Money:
    """An amount as written ("$1,200.50", "EGP 750") as a number and its currency."""

    figure = financial_math.single(written)
    return figure.value, figure.unit


def _stated(quotes: list[str]) -> set[Money]:
    """The amounts of the quotes. A table keeps the currency in its own column or header, so
    a bare number has the quotes' currency when they name exactly one."""

    clean = [q.replace("**", "") for q in quotes]
    out = {money(a) for q in clean for a in AMOUNT.findall(q)}
    units = {money(f"{c} 1")[1] for q in clean for c in _CURRENCIES.findall(q)}
    if len(units) == 1:
        (unit,) = units
        out |= {(Decimal(n.replace(",", "")), unit) for q in clean for n in _BARE.findall(q)}
    return out


def problem(sentence: dict[str, Any], quotes: list[str]) -> str | None:
    """Why a planned sentence does not follow from its quotes, or None. The amounts it
    states are compared as numbers with their currency, never as text."""

    said = "\n".join(quotes)
    plain = " ".join(said.replace("**", "").split()).casefold()
    for fact in sentence["facts"]:
        if " ".join(fact.split()).casefold() not in plain:
            return "a name is not in the quote"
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
        if any(money(amount) not in stated for amount in AMOUNT.findall(text)):
            return "an amount is not in the quote"
    except financial_math.NotWorked:
        return "an amount could not be read"
    return None


def joined(names: list[str]) -> str:
    """ "A", "A and B", "A, B and C"."""

    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def joined_arabic(names: list[str]) -> str:
    """The same list with the Arabic comma and "and"."""

    if len(names) == 1:
        return names[0]
    space = " " if names[-1][:1].isascii() else ""  # the "and" joins an Arabic word only
    return f"{'\u060c '.join(names[:-1])} \u0648{space}{names[-1]}"


def with_gap(plan: Plan, gap: Said) -> Plan:
    return replace(plan, gaps=(*plan.gaps, gap))
