"""Stages 3 and 4: normalise retrieved evidence and reconcile it.

Document passages come from the existing eligible-ID retrieval, which has already checked
the employee's access to each document. Here each passage is cut into lines; the useful
lines become evidence items whose text is an exact quote of the document version (so the
citation opens the precise span), with typed facts read by fixed rules: money with its
currency, percentages, dates, the approval status and policy tiers ("Above 20% up to 30%"
-> approver). Nothing is paraphrased, and retrieved text is never an instruction.

Reconciliation flags what must not be combined silently: different currencies, conflicting
values for the same measure, approved versus proposed plans, old evidence, tax bases and
duplicates.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.consultant.calc import dec
from app.consultant.understand import MONEY, PERCENT, parse_money

MAX_LINES_PER_PASSAGE = 8
MAX_ITEMS = 16
STALE_AFTER_DAYS = 730

_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DATE = re.compile(
    rf"\b(?:\d{{1,2}}\s+(?:{_MONTHS})\s+20\d\d|(?:{_MONTHS})\s+\d{{1,2}},?\s+20\d\d|"
    rf"20\d\d-\d\d-\d\d|Q[1-4]\s+20\d\d|H[12]\s+20\d\d|(?:end of\s+)?Q[1-4]\s+20\d\d)\b"
)
_STATUS = (
    ("approved", re.compile(r"\b(approved|decided|agreed|signed off)\b", re.I)),
    ("proposed", re.compile(r"\b(proposed|proposal|under consideration|recommended)\b", re.I)),
    ("draft", re.compile(r"\bdraft\b", re.I)),
)
_TIER = re.compile(
    r"^\|?\s*(?:(?P<above>above|over|more than)\s+(?P<low>\d+(?:\.\d+)?)\s?%)?\s*"
    r"(?:(?:up\s+to|to|-)\s*(?P<high>\d+(?:\.\d+)?)\s?%)?\s*\|\s*(?P<who>[^|]{2,160})\|?\s*$",
    re.I,
)
_EXTENSION = re.compile(
    r"\badd\s+(?P<n>\d+(?:\.\d+)?)\s+percentage points?\b.*?"
    r"\bnever past\s+(?P<cap>\d+(?:\.\d+)?)\s?%",
    re.I,
)
_TAX = re.compile(
    r"\b(before tax|excluding tax|excl\.? tax|net of tax|including tax|incl\.? tax|gross)\b", re.I
)
_MD = re.compile(r"\*\*|__|`")
_WORD = re.compile(r"[A-Za-z]{3,}")


@dataclass
class Item:
    """One evidence item before it is published (``Evidence`` in the brief)."""

    id: str
    source_type: str
    title: str
    quote: str
    shown: str
    document_id: str | None = None
    version: int | None = None
    generation: int | None = None
    point_id: str | None = None
    char_start: int | None = None
    char_end: int | None = None
    text_sha256: str | None = None
    page: int | None = None
    heading_path: Any = None
    money: list[tuple[Decimal, str]] = field(default_factory=list)
    percents: list[Decimal] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    status: str = "unknown"
    effective_date: str | None = None
    tier: tuple[Decimal | None, Decimal | None, str] | None = None
    extension: tuple[Decimal, Decimal] | None = None
    tax_basis: str | None = None
    score: int = 0
    verification: str = "exact_quote"
    facts: dict[str, str] = field(default_factory=dict)
    retrieved_at: str = ""
    authorization: str = ""

    @property
    def is_budget(self) -> bool:
        return bool(re.search(r"\bbudget\b", self.quote, re.I)) and bool(self.money)


@dataclass(frozen=True)
class Conflict:
    kind: str
    text: str
    evidence_ids: tuple[str, ...]


def _lines(text: str) -> list[tuple[int, int]]:
    """(start, end) of each non-empty line, trimmed of surrounding spaces."""

    out = []
    pos = 0
    for raw in text.split("\n"):
        start = pos + (len(raw) - len(raw.lstrip()))
        end = pos + len(raw.rstrip())
        if end - start >= 6:
            out.append((start, end))
        pos += len(raw) + 1
    return out


def _clean(line: str) -> str:
    text = _MD.sub("", line).strip()
    text = re.sub(r"^(?:[-*+]\s+|\d+\.\s+|#+\s+|>\s+)", "", text)
    if text.startswith("|"):
        cells = [c.strip() for c in text.strip("|").split("|")]
        text = " — ".join(c for c in cells if c)
    return text


def tier_of(line: str) -> tuple[Decimal | None, Decimal | None, str] | None:
    """A policy table row read as (above %, up to %, who approves)."""

    clean = _MD.sub("", line).strip()
    if not clean.startswith("|") or set(clean) <= set("|-: "):
        return None
    m = _TIER.match(clean)
    if not m or not (m.group("low") or m.group("high")):
        return None
    low = dec(m.group("low")) if m.group("low") else None
    high = dec(m.group("high")) if m.group("high") else None
    if m.group("above") is None and low is not None:
        return None
    who = " ".join(m.group("who").split())
    return low, high, who


def _effective(text: str) -> str | None:
    m = re.search(r"effective\s+(\d{4}-\d{2}-\d{2})", text, re.I)
    if m:
        return m.group(1)
    m = re.search(rf"\b(?:on|dated?:?)\s+\**(\d{{1,2}}\s+(?:{_MONTHS})\s+20\d\d)", text, re.I)
    return m.group(1) if m else None


def _status(text: str) -> str:
    for name, pattern in _STATUS:
        if pattern.search(text):
            return name
    return "unknown"


def _score(clean: str, topics: set[str]) -> int:
    words = {w.lower()[:5] for w in _WORD.findall(clean)}
    score = len(words & topics) * 2
    if MONEY.search(clean) or PERCENT.search(clean):
        score += 3
    if DATE.search(clean):
        score += 2
    if re.search(r"\b\d+\b", clean):
        score += 1
    return score


def from_passages(
    passages: list[dict[str, Any]],
    topics: list[str],
    *,
    start: int,
    now: datetime,
    policy_epoch: int,
    policy: bool,
) -> list[Item]:
    """Evidence items from retrieved passages (already access-checked), best lines first."""

    wanted = {t.lower()[:5] for t in topics}
    items: list[Item] = []
    seen: set[str] = set()
    for passage in passages:
        body = passage["span_text"]
        title = str(passage["title"])
        whole_effective = _effective(body)
        candidates: list[tuple[int, Item]] = []
        for a, b in _lines(body):
            quote = body[a:b]
            clean = _clean(quote)
            if len(clean) < 6 or clean.startswith("Synthetic demo document"):
                continue
            key = hashlib.sha256(clean.lower().encode()).hexdigest()
            if key in seen:
                continue
            tier = tier_of(quote)
            ext = _EXTENSION.search(clean)
            score = _score(clean, wanted) + (6 if tier or ext else 0)
            if score < 3:
                continue
            item = Item(
                id="",
                source_type="policy" if policy or "policy" in title.lower() else "document",
                title=title,
                quote=quote,
                shown=clean,
                document_id=str(passage["document_id"]),
                version=int(passage["version"]),
                generation=int(passage["generation"]),
                point_id=str(passage["point_id"]),
                char_start=int(passage["char_start"]) + a,
                char_end=int(passage["char_start"]) + b,
                text_sha256=str(passage["text_sha256"]),
                page=passage.get("page"),
                heading_path=passage.get("heading_path"),
                money=[parse_money(m) for m in MONEY.finditer(clean)],
                percents=[dec(m.group("n").replace(",", "")) for m in PERCENT.finditer(clean)],
                dates=[m.group(0) for m in DATE.finditer(clean)],
                status=_status(clean),
                effective_date=_effective(clean) or whole_effective,
                tier=tier,
                extension=(dec(ext.group("n")), dec(ext.group("cap"))) if ext else None,
                tax_basis=(t.group(1).lower() if (t := _TAX.search(clean)) else None),
                score=score,
                retrieved_at=now.isoformat(timespec="seconds"),
                authorization=f"resource.read at policy epoch {policy_epoch}",
            )
            seen.add(key)
            candidates.append((score, item))
        candidates.sort(key=lambda pair: -pair[0])
        keep = [i for _, i in candidates if i.tier or i.extension]
        keep += [i for _, i in candidates if not (i.tier or i.extension)][:MAX_LINES_PER_PASSAGE]
        items.extend(keep)
    items.sort(key=lambda i: (-(i.tier is not None or i.extension is not None), -i.score))
    items = items[:MAX_ITEMS]
    for offset, item in enumerate(items):
        item.id = f"e{start + offset}"
        item.facts = typed_facts(item)
    return items


def typed_facts(item: Item) -> dict[str, str]:
    facts: dict[str, str] = {}
    for n, (value, currency) in enumerate(item.money, start=1):
        facts[f"amount_{n}"] = f"{currency} {value}".strip()
    for n, share in enumerate(item.percents, start=1):
        facts[f"percent_{n}"] = f"{share}%"
    for n, day in enumerate(item.dates, start=1):
        facts[f"date_{n}"] = day
    if item.tier:
        low, high, who = item.tier
        facts["tier"] = f"above {low or 0}% up to {high if high is not None else 'no limit'}%"
        facts["approver"] = who
    if item.extension:
        facts["extension_points"], facts["extension_cap"] = (str(v) for v in item.extension)
    if item.status != "unknown":
        facts["status"] = item.status
    return facts


def stale(item: Item, today: date) -> bool:
    if not item.effective_date:
        return False
    try:
        when = datetime.strptime(item.effective_date, "%Y-%m-%d").date()
    except ValueError:
        try:
            when = datetime.strptime(item.effective_date, "%d %B %Y").date()
        except ValueError:
            return False
    return (today - when).days > STALE_AFTER_DAYS


def reconcile(items: list[Item], today: date, asked_currencies: set[str]) -> list[Conflict]:
    conflicts: list[Conflict] = []
    budgets = [i for i in items if i.is_budget]
    by_currency: dict[str, list[tuple[Decimal, Item]]] = {}
    for item in budgets:
        for value, currency in item.money:
            by_currency.setdefault(currency, []).append((value, item))
    for currency, found in by_currency.items():
        values = {v for v, _ in found}
        docs = {i.document_id for _, i in found}
        if len(values) > 1 and len(docs) > 1:
            conflicts.append(
                Conflict(
                    "value",
                    f"Different {currency} budget figures appear in different documents; "
                    "the most recent approved document governs until this is confirmed.",
                    tuple(dict.fromkeys(i.id for _, i in found)),
                )
            )
    money_currencies = {c for i in items for _, c in i.money if c}
    if asked_currencies and money_currencies and not money_currencies <= asked_currencies:
        conflicts.append(
            Conflict(
                "currency",
                "The evidence and your figures use different currencies "
                f"({', '.join(sorted(money_currencies | asked_currencies))}); they are not "
                "combined, because no verified conversion rule exists.",
                tuple(i.id for i in items if i.money),
            )
        )
    statuses = {i.status for i in items} - {"unknown"}
    if "approved" in statuses and ({"proposed", "draft"} & statuses):
        conflicts.append(
            Conflict(
                "status",
                "Some evidence describes an approved decision and some a proposal or draft; "
                "only the approved decision is treated as committed.",
                tuple(i.id for i in items if i.status != "unknown"),
            )
        )
    bases = {i.tax_basis for i in items if i.tax_basis}
    if len(bases) > 1:
        conflicts.append(
            Conflict(
                "tax",
                "Amounts are stated on different tax bases; they are not compared directly.",
                tuple(i.id for i in items if i.tax_basis),
            )
        )
    old = [i.id for i in items if stale(i, today)]
    if old:
        conflicts.append(Conflict("stale", "Some evidence is more than two years old.", tuple(old)))
    return conflicts


__all__ = ["Conflict", "Item", "from_passages", "reconcile", "stale", "tier_of", "typed_facts"]
