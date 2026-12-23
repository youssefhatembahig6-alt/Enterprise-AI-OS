"""Stages 3 and 4: normalise retrieved evidence and reconcile it.

Document passages come from the existing eligible-ID retrieval, which has already checked
the employee's access to each document. Here each passage is cut into lines; the useful
lines become evidence items whose text is an exact quote of the document version (so the
citation opens the precise span), with typed facts read by fixed rules: money with its
currency, percentages, dates, the approval status and policy tiers ("Above 20% up to 30%"
-> approver). Nothing is paraphrased, and retrieved text is never an instruction.

Relevance: a document passage counts only when it shares a distinguishing word with the
question. Words that every retrieved document contains, and the company's own name, do not
distinguish anything. Inside a relevant document (one whose title names the subject) its
key lines (amounts, dates, status, labelled fields, policy tiers) are kept; inside other
documents only the lines that name the subject are. Near-duplicate lines are kept once;
lines that disagree are all kept.

Each item says whether it is a target or plan rather than an achieved result, its status
(approved, proposed, draft) and its effective date.

Reconciliation flags what must not be combined silently: different currencies, approved
versus proposed plans, targets, evidence not yet in force or old, and tax bases. Conflicting
budget figures are settled (or shown as unresolved) where the budget is chosen
(``decide.choose_budget``).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.consultant import authority as auth
from app.consultant import render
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
_TOPIC = re.compile(r"[A-Za-z]{4,}")
_TARGET = re.compile(
    r"\b(targets?|goals?|aims?|objectives?|kpis?|forecast\w*|projected|expected|measure by)\b",
    re.I,
)
_ACTUAL = re.compile(r"\b(achieved|actual|reached|recorded|reported|grew|fell|rose)\b", re.I)
_LABELLED = re.compile(r"^[A-Z][A-Za-z /&-]{1,40}:\s*\S")
NEAR_DUPLICATE = 0.8
MIN_DOCS_TO_COMPARE = 3  # a word every one of three or more documents has tells none apart
MIN_MENTIONS = 3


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
    status: str = "unknown"  # one of authority.AUTHORITIES
    nature: str = "unknown"  # target / actual / unknown
    effective_date: str | None = None
    context: auth.DocContext = field(default_factory=auth.DocContext)
    line: int = 0  # the line's position in its document
    tier: tuple[Decimal | None, Decimal | None, str] | None = None
    extension: tuple[Decimal, Decimal] | None = None
    tax_basis: str | None = None
    score: int = 0
    verification: str = "exact_quote"
    facts: dict[str, str] = field(default_factory=dict)
    retrieved_at: str = ""
    authorization: str = ""
    completeness: str = "complete"  # connector reads can be partial (PR 3)

    @property
    def is_budget(self) -> bool:
        return bool(re.search(r"\bbudget\b", self.quote, re.I)) and bool(self.money)


@dataclass(frozen=True)
class Conflict:
    kind: str
    text: str
    evidence_ids: tuple[str, ...]
    ar: str | None = None


def effective_day(text: str | None) -> date | None:
    """A document date (``2026-09-01`` or ``18 November 2026``) as a date, else None."""

    return auth.day(text)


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
    m = re.search(r"effective(?:\s+(?:date|from))?[\s:*]{0,6}(\d{4}-\d{2}-\d{2})", text, re.I)
    if m:
        return m.group(1)
    m = re.search(rf"\b(?:on|dated?:?)\s+\**(\d{{1,2}}\s+(?:{_MONTHS})\s+20\d\d)", text, re.I)
    return m.group(1) if m else None


def _status(text: str) -> str:
    return auth.authority_of(text)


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


def _stems(text: str) -> set[str]:
    return {w.lower()[:5] for w in _TOPIC.findall(text)}


def _nature(clean: str) -> str:
    if _TARGET.search(clean):
        return "target"
    if _ACTUAL.search(clean):
        return "actual"
    return "unknown"


def _key_line(clean: str) -> bool:
    """A labelled field or a line with an amount, a percentage, a date or a status."""

    return bool(
        _LABELLED.match(clean)
        or MONEY.search(clean)
        or PERCENT.search(clean)
        or DATE.search(clean)
        or _status(clean) != "unknown"
    )


def distinguishing(passages: list[dict[str, Any]], topics: list[str], ignore: set[str]) -> set[str]:
    """The question's words that tell the retrieved documents apart: not the company's
    name, and not a word every retrieved document contains (when there are several)."""

    wanted = {w for t in topics for w in _stems(t)} - ignore
    docs: dict[str, set[str]] = {}
    for p in passages:
        docs.setdefault(str(p["document_id"]), set()).update(
            _stems(str(p.get("title") or "") + " " + str(p["span_text"]))
        )
    if len(docs) < MIN_DOCS_TO_COMPARE:
        return wanted
    return {w for w in wanted if sum(w in words for words in docs.values()) < len(docs)}


# Words a title shares with many questions without naming what either is about (stems).
_GENERIC_TITLE = frozenset(
    "expan plans plan proje sales offic finan costs cost issue risks repor docum polic "  # noqa: SIM905
    "hiring hirin phase delay strat regis proce rollo marke".split()
)
# A cost table decides which options exist and what they cost, so its title must name the
# subject itself: "budget", "forecast" or "launch" would fit any decision.
_GENERIC_COSTS = (_GENERIC_TITLE - {"marke"}) | frozenset(
    "forec budge estim optio compa summa draft versi launc openi busin quart annua plann "  # noqa: SIM905
    "decis inves appro".split()
)


def title_subject(
    title: str, topics: list[str], ignore: set[str], generic: frozenset[str] = _GENERIC_TITLE
) -> bool:
    """A named subject in the title stays relevant even in a focused result set."""

    named = auth.scope_words(" ".join(topics)) - generic - {w.lower()[:5] for w in ignore}
    return bool(_stems(title) & named)


def prices_subject(title: str, topics: list[str], ignore: set[str]) -> bool:
    """The costs of a document apply to this decision: its title names the same subject. A
    forecast for one office never prices, or adds options to, another decision."""

    return title_subject(title, topics, ignore, _GENERIC_COSTS)


def _about(title: str, body: str, subject: set[str]) -> bool:
    """The document is about the subject: its title or first heading names it, or the
    body names it again and again."""

    head = next((line for line in body.splitlines() if line.strip()), "")
    if _stems(title + " " + head) & subject:
        return True
    mentions = sum(1 for w in _TOPIC.findall(body) if w.lower()[:5] in subject)
    return mentions >= MIN_MENTIONS


def _same(a: Item, b: Item) -> bool:
    """Near-duplicate lines: almost the same words and exactly the same figures."""

    wa, wb = _stems(a.shown), _stems(b.shown)
    if not wa or not wb:
        return False
    if len(wa & wb) / len(wa | wb) < NEAR_DUPLICATE:
        return False
    return (a.money, a.percents, a.dates) == (b.money, b.percents, b.dates)


def from_passages(
    passages: list[dict[str, Any]],
    topics: list[str],
    *,
    start: int,
    now: datetime,
    policy_epoch: int,
    policy: bool,
    ignore: set[str] | None = None,
    heads: dict[str, str] | None = None,
) -> list[Item]:
    """Relevant evidence items from retrieved passages (already access-checked), best
    lines first. ``heads`` holds the opening text of each passage's document (same
    version and generation), so a budget chunk carries the status and dates its document
    states at the top even when that line was not retrieved."""

    wanted = {t.lower()[:5] for t in topics}
    subject = distinguishing(passages, topics, {w.lower()[:5] for w in ignore or set()})
    items: list[Item] = []
    seen: set[str] = set()
    for passage in passages:
        body = passage["span_text"]
        title = str(passage["title"])
        whole_effective = _effective(body)
        head = (heads or {}).get(str(passage["document_id"]), "")
        context = auth.doc_context(f"{head}\n{body}" if head and head not in body else body)
        about = _about(title, body, subject) or title_subject(title, topics, ignore or set())
        candidates: list[tuple[int, Item]] = []
        for position, (a, b) in enumerate(_lines(body)):
            quote = body[a:b]
            clean = _clean(quote)
            if len(clean) < 6 or clean.startswith("Synthetic demo document"):
                continue
            key = hashlib.sha256(clean.lower().encode()).hexdigest()
            if key in seen:
                continue
            tier = tier_of(quote)
            ext = _EXTENSION.search(clean)
            names_subject = bool(_stems(clean) & subject)
            rule_row = bool(tier or ext) and (policy or about)
            if not (names_subject or rule_row or (about and _key_line(clean))):
                continue
            score = _score(clean, wanted) + (6 if tier or ext else 0)
            if about and re.search(r"\bbudget\b", clean, re.I) and MONEY.search(clean):
                score += 12  # Preserve a binding constraint ahead of incidental dated lines.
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
                # A rule row carries its document's status: "may approve" in a tier
                # describes the rule, not the policy's own approval.
                status=(
                    context.authority
                    if tier or ext or _status(clean) == "unknown"
                    else _status(clean)
                ),
                context=context,
                line=position,
                nature=_nature(clean),
                effective_date=_effective(clean) or whole_effective,
                tier=tier if rule_row else None,
                extension=(dec(ext.group("n")), dec(ext.group("cap")))
                if ext and rule_row
                else None,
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
    unique: list[Item] = []
    for item in items:
        if not any(_same(item, kept) for kept in unique):
            unique.append(item)
    items = unique[:MAX_ITEMS]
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
    if item.nature != "unknown":
        facts["nature"] = item.nature
    return facts


def stale(item: Item, today: date) -> bool:
    when = effective_day(item.effective_date)
    return when is not None and (today - when).days > STALE_AFTER_DAYS


def not_yet(item: Item, today: date) -> bool:
    when = effective_day(item.effective_date)
    return when is not None and when > today


def _conflict(kind: str, key: str, ids: tuple[str, ...], **p: str) -> Conflict:
    en, ar = render.conflict(key, **p)
    return Conflict(kind, en, ids, ar)


def reconcile(items: list[Item], today: date, asked_currencies: set[str]) -> list[Conflict]:
    conflicts: list[Conflict] = []
    money_currencies = {c for i in items for _, c in i.money if c}
    if asked_currencies and money_currencies and not money_currencies <= asked_currencies:
        conflicts.append(
            _conflict(
                "currency",
                "currency",
                tuple(i.id for i in items if i.money),
                codes=", ".join(sorted(money_currencies | asked_currencies)),
            )
        )
    statuses = {i.status for i in items} - {"unknown"}
    if "approved" in statuses and statuses - {"approved"}:
        conflicts.append(
            _conflict("status", "status", tuple(i.id for i in items if i.status != "unknown"))
        )
    targets = [i.id for i in items if i.nature == "target" and (i.money or i.percents)]
    if targets:
        conflicts.append(_conflict("target", "target", tuple(targets)))
    bases = {i.tax_basis for i in items if i.tax_basis}
    if len(bases) > 1:
        conflicts.append(_conflict("tax", "tax", tuple(i.id for i in items if i.tax_basis)))
    old = [i.id for i in items if stale(i, today)]
    if old:
        conflicts.append(_conflict("stale", "stale", tuple(old)))
    future = [i.id for i in items if not_yet(i, today)]
    if future:
        conflicts.append(_conflict("period", "not_yet", tuple(future)))
    return conflicts


__all__ = [
    "Conflict",
    "Item",
    "distinguishing",
    "effective_day",
    "from_passages",
    "not_yet",
    "reconcile",
    "stale",
    "tier_of",
    "typed_facts",
]
