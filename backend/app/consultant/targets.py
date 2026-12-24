"""Actual sales against a target, only when a readable document states a comparable one.

A target is comparable when one approved line gives one amount of the company's whole net sales,
in the currency of the verified figure, for exactly the period asked about, and nothing else in
its document makes it something else (``target_scope``). A proposal, an amount per month, a line
or a section about one region or product, another measure, another year, a target taken back or
two lines that disagree are not compared, and no amount is multiplied or divided to fit: the
brief then says why.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.consultant import calc, dates, render, target_amounts
from app.consultant import sales_text as say
from app.consultant.amounts import MONEY, one_form, parse_money
from app.consultant.decide import Draft, SalesFact
from app.consultant.evidence import Item
from app.consultant.sales_answer import SalesRead
from app.consultant.target_scope import Reader, Why, doubt, without_rates
from app.consultant.words import cue, plain
from app.reporting.contracts import Period

_TARGET = cue(r"targets?|goals?|quotas?", "مستهدف", "مستهدفات", "هدف", "اهداف")
_SALES = cue(r"sales|revenues?|turnover", "مبيعات", "ايرادات")
_APPROVED = frozenset({"approved", "official", "active"})
_NOT_SETTLED = cue(
    r"draft|proposed|proposal|pending|tentative|preliminary|indicative|not (?:yet )?approved|"
    r"unapproved|superseded|previous|old|stretch|not",
    "مسوده", "مقترح", "مقترحه", "مبدئي", "غير",
)  # fmt: skip
# The other end of a range, a tolerance or a shared scale, which is no part of a date: a number
# with thousands, one with a scale, or a short one beside a dash or the word of a range.
_ends = re.compile(
    r"(?<![\w.])(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|"
    r"\d+(?:\.\d+)?\s?(?:k|m|mn|bn|b|thousand|million|billion|مليون|ملايين|ألف|الف|مليار)(?!\w)|"
    r"\d{1,2}(?=\s*(?:[-\u2013\u2014]|to\b|and\b|و|[\u0625\u0627]ل[ىي]|%|percent)))"
    r"|(?<=[-\u2013\u2014])\d+(?:\.\d+)?",
    re.I,
)
_SENTENCE = re.compile(r"(?<=[.;؛])\s+|\n+|\s\|\s")


def _settled(item: Item, wanted: Period, today: date) -> bool:
    """The line is approved, and nothing its document says about itself takes that back: a
    line reading "approved" in a draft, an approval still to come, or one that ended before
    the period began."""

    if item.source_type not in ("document", "policy"):
        return False
    if item.status not in _APPROVED and not (
        # The status may be another target's, in the next sentence; each is read by itself.
        item.context.authority == "approved" and len(_lines(item)) > 1
    ):
        return False
    said = item.context.dates
    return (
        item.context.authority in ("approved", "unknown")
        and not (said.approved is not None and said.approved > today)
        and not (said.expires is not None and said.expires < wanted.start)
    )


def _split(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text) if part.strip()]


def _lines(item: Item) -> list[str]:
    return _split(item.shown or item.quote)


def _stated(
    item: Item, wanted: Period, first: date, last: date, lines: Sequence[str] | None = None
) -> list[tuple[str, Decimal, str, bool]]:
    """The lines of a passage that give an amount as a sales target for ``wanted``:
    (line, amount, currency, whether the line gives that one amount and nothing else). A range,
    a limit, a tolerance or two amounts is kept, with its first amount, so that it is reported
    as a target that cannot be compared and never as a target of that first amount."""

    out = []
    for line in _lines(item) if lines is None else lines:
        text = plain(line)
        if not (_TARGET.search(text) and _SALES.search(text)) or _NOT_SETTLED.search(text):
            continue
        one = target_amounts.single(line)
        norm = one_form(line)
        amounts = [parse_money(m) for m in MONEY.finditer(norm)]
        if not amounts and not one:
            norm = target_amounts.strip_currency_ops(norm)
            amounts = [parse_money(m) for m in MONEY.finditer(norm)]
        if not amounts or not amounts[0][1]:
            continue
        if one and len(list(MONEY.finditer(line))) != 1:
            continue  # only a line that was already read as one amount is read as one
        said = MONEY.sub(" ", norm)
        read = dates.resolve(without_rates(said if one else _ends.sub(" ", said)), first, last)
        if read is None or read.latest or read.relative:
            continue
        if [(p.start, p.end) for p in read.periods] != [(wanted.start, wanted.end)]:
            continue
        out.append((line, amounts[0][0], str(amounts[0][1]), one))
    return out


def documents(items: Sequence[Item]) -> list[str]:
    """The documents to read whole before a target is compared; none when no line states one."""

    found = [i for i in items if i.source_type in ("document", "policy") and i.document_id]
    if not any(_TARGET.search(plain(i.shown or i.quote)) for i in found):
        return []
    return list(dict.fromkeys(str(i.document_id) for i in found))


def _passages(items: Sequence[Item]) -> dict[str, str]:
    """The lines that were retrieved of each document, when it was not read whole."""

    out: dict[str, str] = {}
    for item in items:
        key = str(item.document_id or item.title)
        out[key] = f"{out[key]}\n{item.quote}" if key in out else item.quote
    return out


@dataclass(frozen=True)
class _Found:
    amount: Decimal
    currency: str
    item: Item
    why: Why | None  # what speaks against comparing it
    said_by: str | None  # the other document that does


def _targets(
    items: Sequence[Item], reader: Reader, texts: Mapping[str, str] | None
) -> list[_Found]:
    whole = _passages(items) if texts is None else texts
    out = []
    for item in items:
        if not _settled(item, reader.wanted, reader.today):
            continue
        key = str(item.document_id or item.title)
        for line, amount, currency, one in _stated(item, reader.wanted, *reader.data):
            if not one:
                out.append(_Found(amount, currency, item, "range", None))
                continue
            against = doubt(
                line, amount, reader, title=item.title,
                headings=[str(h) for h in item.heading_path or ()], text=whole.get(key),
                others={k: t for k, t in whole.items() if k != key},
            )  # fmt: skip
            why, said_by = against or (None, None)
            out.append(_Found(amount, currency, item, why, said_by))
        # A line of the same document that the search did not bring, but that gives the
        # target of this period as a range or a limit: there is then no one target.
        for _, amount, currency, one in _stated(
            item, reader.wanted, *reader.data, lines=_split(whole.get(key, ""))
        ):
            if not one:
                out.append(_Found(amount, currency, item, "range", None))
    return out


def _not_compared(
    read: SalesRead, wanted: Period, found: Sequence[_Found], items: Sequence[Item]
) -> None:
    """Say why the target that was found is not set beside the sales, and cite what says so."""

    against = next((f for f in found if f.why == "status"), None)
    against = against or next((f for f in found if f.why), found[0])
    ids = [against.item.id]
    if against.said_by:
        ids += [i.id for i in items if str(i.document_id or i.title) == against.said_by][:1]
    elif against.why is None:  # two amounts for one target
        ids += [f.item.id for f in found if f.amount != against.amount][:1]
    read.target = (say.target_apart(against.why, wanted.label), tuple(ids))


def compare(
    draft: Draft,
    items: Sequence[Item],
    sales: Sequence[SalesFact],
    read: SalesRead,
    data: tuple[date, date],
    today: date,
    own: tuple[str, ...] = (),
    texts: Mapping[str, str] | None = None,
) -> None:
    """Close the ``target`` gap when one approved target and the verified sales of the same
    period can be set side by side; leave it open, and say why, otherwise. ``texts``: the
    documents of ``items`` read whole; one that is not there could not be read."""

    if "target" not in read.gaps or len(read.periods) != 1:
        return
    (wanted,) = read.periods
    every = _targets(items, Reader(wanted, data, today, own), texts)
    if not every:
        return
    found = [f for f in every if f.why is None]
    changed = any(f.why in ("status", "range") for f in every)
    if changed or len({(f.amount, f.currency) for f in found}) != 1:
        _not_compared(read, wanted, every, items)
        return
    amount, currency, item = found[0].amount, found[0].currency, found[0].item
    fact = next(
        (
            s
            for s in sales
            if s.part is None
            and len(s.values) == 1
            and next(iter(s.values.values()))[1] == currency
        ),
        None,
    )
    if fact is None or amount <= 0:
        return
    ((label, (actual, _)),) = fact.values.items()
    whole = data[0] <= wanted.start and wanted.end <= data[1]
    n = len(draft.calculations)
    target = calc.Input(f"sales target {wanted.label}", amount, "money", currency, item.id)
    sold = calc.Input(f"net sales {label}", actual, "money", currency, fact.evidence_id)
    gap = calc.difference(
        f"k{n + 1}", target, sold, f"Net sales in {label} against the {wanted.label} target"
    )
    reached = calc.share(
        f"k{n + 2}", sold, target, f"Share of the {wanted.label} target reached in {label}"
    )
    names = (render.iso(label), render.iso(wanted.label))
    draft.calculations += [
        calc.in_arabic(gap, f"صافي المبيعات في {names[0]} مقابل مستهدف {names[1]}"),
        calc.in_arabic(reached, f"ما تحقق من مستهدف {names[1]} في {names[0]}"),
    ]
    others = {c for s in sales for _, c in s.values.values()} - {currency}
    read.leads.append(
        say.against_target(
            (label, sold.money()),
            (wanted.label, target.money()),
            calc.show(abs(gap.result), "money", currency),
            reached.shown(),
            0 if not whole else 1 if gap.result >= 0 else -1,
        )
    )
    if others:
        read.limits.append(say.CURRENCIES_APART)
    read.basis += [item.id, fact.evidence_id, gap.id, reached.id]
    read.gaps = tuple(g for g in read.gaps if g != "target")


__all__ = ["compare", "documents"]
