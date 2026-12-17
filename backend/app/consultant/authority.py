"""Financial and policy authority read from document text (PR 1 consultant).

A figure in a document establishes the company's budget only when the evidence says it is
approved, the approval is dated no later than the decision's as-of date, it has not expired,
and it is not a historical, component or target figure. Everything else stays evidence: a
proposal can be shown as a scenario, a rejected or revoked amount never gives spending
authority, and an unknown status never becomes approved.

Reading is deterministic and works on the words of the evidence, not on titles, company
names or currencies:

* ``authority_of`` classifies a clause. Negative and withdrawn states are tested before
  approval, so "approved" inside "previously approved but revoked", "not approved",
  "approval pending" or "approval withdrawn" never reads as a current approval.
* ``doc_context`` reads a document's own status and dates: its ``Status:`` line, else a
  sentence in which a deciding body (board, committee, management...) approves or rejects.
* ``figures`` splits a budget line into clauses and gives each amount its own role
  (``budget``, ``historical``, ``revised``, ``component``) and authority, so that several
  amounts on one line, or in one document, are never collapsed into the first one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from app.consultant.understand import MONEY, parse_money

AUTHORITIES = (
    "approved",
    "proposed",
    "pending",
    "draft",
    "rejected",
    "cancelled",
    "revoked",
    "superseded",
    "unknown",
)
NOT_BINDING = {"rejected", "cancelled", "revoked", "superseded"}
SCENARIO_ONLY = {"proposed", "pending", "draft"}

_APPROVE = r"(?:approv\w*|agreed|authori[sz]ed|ratified|signed off|sanctioned|adopted|endorsed)"
# First match wins: the negative and withdrawn states come before approval.
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "revoked",
        re.compile(
            r"\b(?:revok\w*|rescind\w*|withdrawn|withdrew|retract\w*|annull\w*|"
            r"no longer (?:approved|valid|in force|applies|applicable))\b|"
            r"(?:سحب|ألغي|الغي)\S*\s+(?:\S+\s+){0,2}(?:الموافقة|الاعتماد)",
            re.I,
        ),
    ),
    (
        "rejected",
        re.compile(
            rf"\b(?:reject\w*|declined|turned down|disapprov\w*|refused|vetoed|denied|"
            rf"(?:not|never)\s+(?!yet\b)(?:been\s+)?{_APPROVE}|did not approve)\b|"
            r"مرفوض\S*|رفض\S*|لم\s+(?:\S+\s+)?(?:يعتمد|تعتمد|يوافق|توافق)",
            re.I,
        ),
    ),
    (
        "cancelled",
        re.compile(r"\b(?:cancel+ed|cancel+ation|called off|abandoned)\b|ملغى|ملغاة", re.I),
    ),
    (
        "superseded",
        re.compile(
            r"\b(?:superseded|replaced by|no longer current|obsolete)\b|حل محله|حلت محلها",
            re.I,
        ),
    ),
    (
        "pending",
        re.compile(
            rf"\b(?:pending|awaiting|await\w*|for approval|subject to (?:\w+\s+){{0,2}}approval|"
            rf"to be {_APPROVE}|not yet {_APPROVE}|submitted (?:for|to)|under (?:review|"
            rf"consideration)|will (?:be\s+)?{_APPROVE}|needs? (?:\w+\s+){{0,2}}approval|"
            rf"requires? (?:\w+\s+){{0,2}}approval)\b|قيد المراجعة|بانتظار|في انتظار",
            re.I,
        ),
    ),
    ("proposed", re.compile(r"\b(?:propos\w*|requested|suggested)\b|مقترح\S*", re.I)),
    ("draft", re.compile(r"\bdrafts?\b|مسودة", re.I)),
    (
        "approved",
        re.compile(rf"\b(?:{_APPROVE}|decided)\b|معتمد\S*|تمت الموافقة|اعتمد\S*|وافق\S*", re.I),
    ),
)
_DECIDER = re.compile(
    r"\b(?:board|committee|council|management|executive|cfo|ceo|coo|directors?|"
    r"shareholders?|leadership)\b|مجلس|لجنة|الإدارة",
    re.I,
)
_MD = re.compile(r"\*\*|__|`")
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DAY = rf"\d{{1,2}}\s+(?:{_MONTHS})\s+20\d\d|(?:{_MONTHS})\s+\d{{1,2}},?\s+20\d\d|20\d\d-\d\d-\d\d"
_APPROVAL_DATE = re.compile(
    rf"(?:{_APPROVE}|decided)\b[^.\n]{{0,80}}?\b(?:on|dated)\s+(?P<d>{_DAY})|"
    rf"\b(?:approval date|date approved|approved)\s*[:\-]\s*(?P<d2>{_DAY})",
    re.I,
)
_EFFECTIVE = re.compile(
    rf"\b(?:effective|in force|applies|valid)(?:\s+(?:date|from|on|as of))?\s*[:\-]?\s*"
    rf"(?P<d>{_DAY})",
    re.I,
)
_EXPIRY = re.compile(
    rf"\b(?:expires?|expired|expiry(?:\s+date)?|valid (?:until|through|to)|lapses?|"
    rf"ends? on)\s*(?:on)?\s*[:\-]?\s*(?P<d>{_DAY})",
    re.I,
)
_STATUS_LINE = re.compile(r"^\W*status\W", re.I)

# The role of one amount, read from the words just before it in its clause.
_HISTORICAL = re.compile(
    r"\b(?:original\w*|initial\w*|previous\w*|former\w*|old|earlier)\b[^0-9]{0,40}$", re.I
)
_FROM = re.compile(r"\bfrom\s*$", re.I)  # "revised from EUR 600,000 to ..."
_REVISED = re.compile(
    r"\b(?:revised|updated|amended|new|increased|reduced|raised|cut|now|to)\b[^0-9]{0,40}$",
    re.I,
)
_REVISION = re.compile(r"\b(?:revis\w*|updat\w*|amend\w*|increas\w*|reduc\w*|rais\w*|cut)\b", re.I)
_COMPONENT = re.compile(
    r"\b(?:of which|including|includes|component|portion|part of|earmarked|set aside|"
    r"allocat\w* (?:to|for))\b[^0-9]{0,40}$",
    re.I,
)
_CLAUSE = re.compile(r";|,\s|\(|\)|\s[\u2013\u2014-]\s|\bbut\b|\bwhereas\b|\bwhile\b", re.I)
_GENERIC = {
    "budget", "budgets", "total", "approved", "approval", "board", "committee", "status",
    "amount", "figure", "the", "for", "and", "with", "this", "that", "from", "over", "first",
    "eur", "usd", "gbp", "egp", "sar", "aed", "kwd", "qar", "million", "thousand", "billion",
    "revised", "original", "current", "new", "updated", "was", "were", "is", "are", "of",
    "on", "by", "to", "in", "at", "its", "our", "a", "an",
}  # fmt: skip


_HARAKAT = re.compile(r"[\u064b-\u0652\u0670]")


def plain(text: str) -> str:
    """Text without markdown emphasis, extra spaces or Arabic diacritics (which are
    optional in Arabic writing, so «سُحبت» and «سحبت» read the same)."""

    return " ".join(_HARAKAT.sub("", _MD.sub("", text)).split())


def authority_of(text: str) -> str:
    """The authority a clause states (see ``AUTHORITIES``), or ``unknown``."""

    clean = plain(text)
    for name, pattern in _RULES:
        if pattern.search(clean):
            return name
    return "unknown"


def day(text: str | None) -> date | None:
    """A written date (``2026-10-01``, ``1 October 2026``, ``October 1, 2026``) or None."""

    if not text:
        return None
    text = " ".join(text.replace(",", " ").split())
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%B %d %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


@dataclass(frozen=True)
class Dates:
    approved: date | None = None
    effective: date | None = None
    expires: date | None = None

    def merged(self, outer: Dates) -> Dates:
        return Dates(
            self.approved or outer.approved,
            self.effective or outer.effective,
            self.expires or outer.expires,
        )


def dates_of(text: str) -> Dates:
    clean = plain(text)
    approved = effective = expires = None
    if m := _APPROVAL_DATE.search(clean):
        approved = day(m.group("d") or m.group("d2"))
    if m := _EFFECTIVE.search(clean):
        effective = day(m.group("d"))
    if m := _EXPIRY.search(clean):
        expires = day(m.group("d"))
    return Dates(approved, effective, expires)


@dataclass(frozen=True)
class DocContext:
    authority: str = "unknown"
    dates: Dates = field(default_factory=Dates)


def doc_context(body: str) -> DocContext:
    """A document's own status and dates. Its ``Status:`` line decides; without one, a
    sentence in which a deciding body approves, rejects or revokes does, when all such
    sentences agree. Anything else is unknown."""

    lines = [plain(line) for line in body.splitlines() if line.strip()]
    status_lines = [line for line in lines if _STATUS_LINE.match(line)]
    if status_lines:
        line = status_lines[0]
        return DocContext(authority_of(line), dates_of(line).merged(_labelled_dates(lines)))
    found = {authority_of(line) for line in lines if _DECIDER.search(line)} - {"unknown"}
    if len(found) == 1:
        (authority,) = found
        said = next(
            line for line in lines if _DECIDER.search(line) and authority_of(line) == authority
        )
        return DocContext(authority, dates_of(said).merged(_labelled_dates(lines)))
    return DocContext("unknown", _labelled_dates(lines))


def _labelled_dates(lines: list[str]) -> Dates:
    out = Dates()
    for line in lines:
        if re.match(
            r"^\W*(?:approval date|date approved|effective|expires|expiry|valid)", line, re.I
        ):
            out = out.merged(dates_of(line))
    return out


def in_force(authority: str, dates: Dates, today: date) -> tuple[bool, str | None]:
    """Whether evidence with this authority and these dates binds the company on ``today``,
    and if not, why (a key of ``render.NOT_BINDING``)."""

    if authority != "approved":
        return False, authority
    if dates.approved is not None and dates.approved > today:
        return False, "future_approval"
    if dates.expires is not None and dates.expires < today:
        return False, "expired"
    return True, None


@dataclass(frozen=True)
class Figure:
    """One amount from a budget line, with what the evidence says about it."""

    value: Decimal
    currency: str
    evidence_id: str
    document: str
    title: str
    role: str  # budget / historical / revised / component
    authority: str
    dates: Dates
    scope: frozenset[str]
    line: int  # position of the line in the document's evidence, for ties only

    @property
    def key(self) -> tuple[Decimal, str]:
        return self.value, self.currency


def _clauses(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for m in _CLAUSE.finditer(text):
        spans.append((start, m.start()))
        start = m.end()
    spans.append((start, len(text)))
    return [(a, b) for a, b in spans if text[a:b].strip()]


def scope_words(text: str) -> frozenset[str]:
    words = re.findall(r"[A-Za-z]{3,}|[؀-ۿ]{3,}", MONEY.sub(" ", plain(text)))
    return frozenset(w.lower()[:5] for w in words if w.lower() not in _GENERIC)


def figures(
    text: str,
    *,
    evidence_id: str,
    document: str,
    title: str,
    line: int,
    doc: DocContext,
) -> list[Figure]:
    """Every amount on one budget line, each with its own role, authority and dates."""

    clean = plain(text)
    label = clean.split(":", 1)[0] if ":" in clean[:60] else ""
    line_authority = authority_of(clean)
    line_dates = dates_of(clean).merged(doc.dates)
    out: list[Figure] = []
    for a, b in _clauses(clean):
        clause = clean[a:b]
        own = authority_of(clause)
        authority = (
            own
            if own != "unknown"
            else (line_authority if line_authority != "unknown" else doc.authority)
        )
        dates = dates_of(clause).merged(line_dates)
        for m in MONEY.finditer(clause):
            value, currency = parse_money(m)
            before = clause[: m.start()]
            if _COMPONENT.search(before):
                role = "component"
            elif _HISTORICAL.search(before) or (_FROM.search(before) and _REVISION.search(clean)):
                role = "historical"
            elif _REVISED.search(before) and _REVISION.search(clean):
                role = "revised"
            else:
                role = "budget"
            out.append(
                Figure(
                    value,
                    currency,
                    evidence_id,
                    document,
                    title,
                    role,
                    authority,
                    dates,
                    scope_words(f"{label} {clause}"),
                    line,
                )
            )
    # Amounts that add up to another amount on the same line are its parts.
    for whole in list(out):
        parts = [f for f in out if f is not whole and f.currency == whole.currency]
        if len(parts) >= 2 and sum(f.value for f in parts) == whole.value:
            out = [
                f if f is whole or f.currency != whole.currency else _as(f, "component")
                for f in out
            ]
            break
    return out


def _as(f: Figure, role: str) -> Figure:
    return Figure(
        f.value, f.currency, f.evidence_id, f.document, f.title, role, f.authority, f.dates,
        f.scope, f.line,
    )  # fmt: skip


__all__ = [
    "AUTHORITIES",
    "NOT_BINDING",
    "SCENARIO_ONLY",
    "Dates",
    "DocContext",
    "Figure",
    "authority_of",
    "dates_of",
    "day",
    "doc_context",
    "figures",
    "in_force",
    "plain",
    "scope_words",
]
