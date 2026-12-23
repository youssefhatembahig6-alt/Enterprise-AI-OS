"""Actual sales against a target, only when a readable document states a comparable one.

A target is comparable when one approved line gives one amount of the company's whole net sales,
in the currency of the verified figure, for exactly the period asked about. A proposal, a line
about one region or product, another measure, another year or two lines that disagree are not
compared: the brief then says that no comparable target was found.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from app.consultant import asked, calc, dates, render
from app.consultant import sales_text as say
from app.consultant.decide import Draft, SalesFact
from app.consultant.evidence import Item
from app.consultant.sales_answer import SalesRead
from app.consultant.understand import MONEY, parse_money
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
# Words that a line about the whole company's sales target may hold; any other one ("Gulf",
# "gross", "new customers", "per branch") makes it a target of something else.
_KNOWN = frozenset(
    """
    approved official board set sets fiscal calendar full annual yearly quarterly monthly is was
    be at of the our for in million thousand billion m bn k usd eur egp gbp sar aed kwd qar goal
    goals quota target targets status final confirmed executive management committee by on dated
    معتمد معتمده رسمي مستهدف مستهدفات هدف مليون الف مجلس اداره سنوي ربع سنوي شهري كامل
    """.split()  # noqa: SIM905 - a word list
)
_SENTENCE = re.compile(r"(?<=[.;؛])\s+|\n+|\s\|\s")


def _settled(item: Item, wanted: Period, today: date) -> bool:
    """The line is approved, and nothing its document says about itself takes that back: a
    line reading "approved" in a draft, an approval still to come, or one that ended before
    the period began."""

    if item.source_type not in ("document", "policy") or item.status not in _APPROVED:
        return False
    said = item.context.dates
    return (
        item.context.authority in ("approved", "unknown")
        and not (said.approved is not None and said.approved > today)
        and not (said.expires is not None and said.expires < wanted.start)
    )


def _lines(item: Item) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(item.shown or item.quote) if part.strip()]


def _stated(
    item: Item, wanted: Period, first: date, last: date, own: tuple[str, ...]
) -> list[tuple[Decimal, str]]:
    """The comparable (amount, currency) that a passage gives for ``wanted``."""

    out = []
    for line in _lines(item):
        text = plain(line)
        if not (_TARGET.search(text) and _SALES.search(text)) or _NOT_SETTLED.search(text):
            continue
        amounts = [parse_money(m) for m in MONEY.finditer(line)]
        if len(amounts) != 1 or not amounts[0][1]:
            continue
        read = dates.resolve(MONEY.sub(" ", line), first, last)
        if read is None or read.latest or read.relative:
            continue
        if [(p.start, p.end) for p in read.periods] != [(wanted.start, wanted.end)]:
            continue
        if asked.order_part(plain(MONEY.sub(" ", line)), own, _KNOWN):
            continue
        out.append((amounts[0][0], str(amounts[0][1])))
    return out


def compare(
    draft: Draft,
    items: Sequence[Item],
    sales: Sequence[SalesFact],
    read: SalesRead,
    data: tuple[date, date],
    today: date,
    own: tuple[str, ...] = (),
) -> None:
    """Close the ``target`` gap when one approved target and the verified sales of the same
    period can be set side by side; leave it open otherwise."""

    if "target" not in read.gaps or len(read.periods) != 1:
        return
    (wanted,) = read.periods
    found = [
        (amount, currency, item)
        for item in items
        if _settled(item, wanted, today)
        for amount, currency in _stated(item, wanted, *data, own)
    ]
    if len({(amount, currency) for amount, currency, _ in found}) != 1:
        return
    amount, currency, item = found[0]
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


__all__ = ["compare"]
