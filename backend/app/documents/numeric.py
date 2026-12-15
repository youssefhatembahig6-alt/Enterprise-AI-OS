"""Shared signed numeric normalization and typed evidence extraction.

Used across document ranking, answer number verification, and Arabic translation
verification so signed monetary amounts, percentages, accounting parentheses,
Arabic/Persian digits, and Arabic separators are handled consistently without
duplicating regex logic.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date as _date
from typing import Literal

from app.documents.identifiers import IDENTIFIER

NumberKind = Literal["amount", "percent", "quantity", "year"]

ID_RE = re.compile(r"\b[a-z]{2,}-\d+(?:-\d+)*\b", re.I)
ISO_DATE_RE = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")
YEAR_ONLY_RE = re.compile(r"\b(?:19|20)\d{2}\b")

_NUM_RE = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_PCT_UNIT = r"(?:%|(?:percent|per\s+cent|في\s+الما?ئ[ةه]|بالما?ئ[ةه]|بالمئ[ةه])(?!\w))"

CURRENCY_ALIASES: dict[str, str] = {
    "usd": "USD",
    "us$": "USD",
    "$": "USD",
    "dollar": "USD",
    "dollars": "USD",
    "دولار": "USD",
    "دولارات": "USD",
    "دولار أمريكي": "USD",
    "دولار امريكي": "USD",
    "eur": "EUR",
    "€": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "يورو": "EUR",
    "egp": "EGP",
    "جنيه": "EGP",
    "جنيها": "EGP",
    "جنيهاً": "EGP",
    "جنيهات": "EGP",
    "ج.م": "EGP",
    "gbp": "GBP",
    "£": "GBP",
    "pound": "GBP",
    "pounds": "GBP",
    "جنيه إسترليني": "GBP",
    "جنيه استرليني": "GBP",
    "aed": "AED",
    "dirham": "AED",
    "dirhams": "AED",
    "درهم": "AED",
    "دراهم": "AED",
    "sar": "SAR",
    "riyal": "SAR",
    "riyals": "SAR",
    "ريال": "SAR",
    "ريالات": "SAR",
}
_CURR_RE = "|".join(re.escape(k) for k in sorted(CURRENCY_ALIASES, key=len, reverse=True))

# Accounting parenthesized negatives require currency, percent, comma-thousands, or decimals,
# so ordinary parenthetical references like "(2)" or "(2026)" are never treated as negative.
_PAREN_PCT_RE = re.compile(rf"\(\s*({_NUM_RE})\s*{_PCT_UNIT}\s*\)", re.I)
_PAREN_MONEY_PREFIX_RE = re.compile(rf"\(\s*({_CURR_RE})\s*({_NUM_RE})\s*\)", re.I)
_PAREN_MONEY_SUFFIX_RE = re.compile(rf"\(\s*({_NUM_RE})\s*({_CURR_RE})\s*\)", re.I)
_CURR_PAREN_NUM_RE = re.compile(rf"(?<!\w)({_CURR_RE})\s*\(\s*({_NUM_RE})\s*\)", re.I)
_PAREN_FIN_NUM_RE = re.compile(r"\(\s*(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+)\s*\)")

# Signed percentages, monetary amounts, and quantities.
# (?<![A-Za-z0-9_.]) allows Arabic joined conjunctions ("و30%", "ب250") while rejecting
# identifiers like "v2" or "Q1", and (?<!\d) before "-" keeps numeric ranges ("3-5") positive.
_PCT_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])(?P<sign1>(?<!\d)[-+]|\bسالب\s+|(?<![A-Za-z0-9_])سالب\s+)?"  # noqa: RUF001
    rf"(?P<num>{_NUM_RE})(?P<neg2>-(?=\s*%))?\s*{_PCT_UNIT}",
    re.I,
)
_MONEY_PREFIX_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])(?P<sign1>(?<!\d)[-+])?\s*(?P<curr>{_CURR_RE})\s*"
    rf"(?P<sign2>[-+])?\s*(?P<num>{_NUM_RE})(?!\w|[.,]\d)",
    re.I,
)
_MONEY_SUFFIX_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])(?P<sign1>(?<!\d)[-+]|\bسالب\s+|(?<![A-Za-z0-9_])سالب\s+)?"  # noqa: RUF001
    rf"(?P<num>{_NUM_RE})(?P<neg2>-(?!\w))?\s*(?P<curr>{_CURR_RE})(?!\w)",
    re.I,
)
_QTY_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])(?P<sign1>(?<!\d)[-+]|\bسالب\s+|(?<![A-Za-z0-9_])سالب\s+)?"  # noqa: RUF001
    rf"(?P<num>{_NUM_RE})(?P<neg2>-(?!\w))?(?![.,]\d)(?=ms\b|s\b|[^A-Za-z0-9_]|$)"
)

AR_NUM_TRANS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹\u066c\u066b\u066a\u2212",
    "01234567890123456789,.%-",
)

# Local directional restatement cues that allow an unsigned positive figure to restate
# a negative source figure (e.g., "-15%" -> "decreased by 15%", "USD -250" -> "credit of USD 250").
_NEG_RESTATEMENT_BEFORE = re.compile(
    r"(?:\b(?:under\s+budget\s+by|below\s+budget\s+by|decreased\s+(?:by\s+)?|"
    r"decrease\s+of|fell\s+(?:by\s+)?|dropped\s+(?:by\s+)?|drop\s+of|declined\s+(?:by\s+)?|"
    r"decline\s+of|down\s+(?:by\s+)?|reduced\s+(?:by\s+)?|reduction\s+of|negative\s+|"
    r"minus\s+|deficit\s+of|shortfall\s+of|(?:net\s+)?loss\s+of|overdrawn\s+(?:by\s+)?|"
    r"(?:a\s+)?credit\s+(?:balance\s+)?of|credited\s+(?:with\s+)?|"
    r"(?:a\s+)?refund\s+of|refunded\s+|rebate\s+of|unfavorable\s+(?:variance\s+of\s+)?)"
    r"|(?:انخفض\w*|تراجع\w*|هبوط|نقص|عجز|خسار[ةه]|استرداد|(?:رصيد\s+)?دائن|"
    r"أقل\s+من\s+الميزاني[ةه]|اقل\s+من\s+الميزاني[ةه]|دون\s+الميزاني[ةه]|سالب|ناقص)"
    r"(?:\s+\S+){0,3}?"
    r"(?:\s+(?:بنسب[ةه]|بمقدار|بـ?|بقيم[ةه]|قدره[ا]?|من))?)\s*"  # noqa: RUF001
    rf"(?:(?:{_CURR_RE})\s*)?$",
    re.I,
)
_NEG_RESTATEMENT_AFTER = re.compile(
    r"^\s*(?:%|percent|per\s+cent)?\s*(?:under\s+budget|below\s+budget|decrease|drop|decline|"
    r"reduction|deficit|shortfall|loss|credit|refund|أقل\s+من\s+الميزاني[ةه]|اقل\s+من\s+الميزاني[ةه]|"
    r"عجز|خسار[ةه]|انخفاض|تراجع)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class SignedNumber:
    """One normalized numeric span extracted from text."""

    value: str  # canonical signed number string, e.g. "-250", "1500", "0"
    raw: str
    raw_num: str  # numeric token with original grouping/sign, without currency
    start: int
    end: int
    kind: NumberKind
    currency: str | None = None
    explicit_plus: bool = False


@dataclass(frozen=True, slots=True)
class PassageEvidence:
    """Typed evidence extracted from a passage for bilingual consistency checks."""

    ids: frozenset[str]
    dates: frozenset[str]
    percentages: frozenset[str]
    amounts: frozenset[tuple[str, str]]
    quantities: frozenset[str]
    years: frozenset[str]

    def typed_items(self) -> set[tuple[str, str]]:
        items: set[tuple[str, str]] = set()
        items.update(("id", v) for v in self.ids)
        items.update(("date", v) for v in self.dates)
        items.update(("pct", v) for v in self.percentages)
        items.update(("amt", f"{c}:{v}") for c, v in self.amounts)
        items.update(("qty", v) for v in self.quantities)
        return items


def normalize_number(
    token: str, *, negative: bool = False, strip_trailing_zeros: bool = True
) -> str:
    """Normalize commas, leading/trailing zeros, and sign (canonicalizing -0 to 0)."""

    num = token.replace(",", "")
    if "." in num:
        whole, frac = num.split(".", 1)
        whole = whole.lstrip("0") or "0"
        if strip_trailing_zeros:
            frac = frac.rstrip("0")
        num = f"{whole}.{frac}" if frac else whole
    else:
        num = num.lstrip("0") or "0"
    is_zero = num.replace("0", "").replace(".", "") == ""
    return f"-{num}" if negative and not is_zero else num


def _mask_span(text: str, start: int, end: int) -> str:
    return text[:start] + " " * (end - start) + text[end:]


def _is_negative_sign(sign1: str | None, sign2: str | None = None) -> tuple[bool, bool]:
    """Return ``(is_negative, is_explicit_plus)`` from matched sign groups."""

    s1 = (sign1 or "").strip()
    s2 = (sign2 or "").strip()
    neg = s1.startswith(("-", "سالب")) or s2 == "-"
    plus = not neg and (s1 == "+" or s2 == "+")
    return neg, plus


def extract_signed_numbers(
    text: str, *, strip_trailing_zeros: bool = True
) -> tuple[list[SignedNumber], frozenset[str], frozenset[str]]:
    """Extract non-overlapping signed numbers, exact IDs, and full ISO dates.

    Masks identifiers and ISO dates first so their hyphens are never misread as
    negative signs. Returns ``(numbers, ids, dates)`` sorted by start offset.
    """

    norm = text.translate(AR_NUM_TRANS)
    ids: set[str] = set()
    dates: set[str] = set()
    spans: list[SignedNumber] = []

    masked = norm
    for m in ID_RE.finditer(norm):
        ids.add(m.group(0).lower())
        masked = _mask_span(masked, m.start(), m.end())
    work = masked
    for m in ISO_DATE_RE.finditer(work):
        dates.add(m.group(0))
        masked = _mask_span(masked, m.start(), m.end())

    def add(
        m: re.Match[str],
        num_text: str,
        kind: NumberKind,
        *,
        negative: bool,
        explicit_plus: bool = False,
        currency: str | None = None,
    ) -> None:
        nonlocal masked
        val = normalize_number(
            num_text, negative=negative, strip_trailing_zeros=strip_trailing_zeros
        )
        raw_num = f"-{num_text}" if val.startswith("-") else num_text
        spans.append(
            SignedNumber(
                value=val,
                raw=text[m.start() : m.end()],
                raw_num=raw_num,
                start=m.start(),
                end=m.end(),
                kind=kind,
                currency=currency,
                explicit_plus=explicit_plus,
            )
        )
        masked = _mask_span(masked, m.start(), m.end())

    for m in _PAREN_PCT_RE.finditer(masked):
        add(m, m.group(1), "percent", negative=True)
    for m in _PCT_RE.finditer(masked):
        neg, plus = _is_negative_sign(m.group("sign1"), m.group("neg2"))
        add(m, m.group("num"), "percent", negative=neg, explicit_plus=plus)
    for m in _PAREN_MONEY_PREFIX_RE.finditer(masked):
        curr = CURRENCY_ALIASES[m.group(1).lower()]
        add(m, m.group(2), "amount", negative=True, currency=curr)
    for m in _PAREN_MONEY_SUFFIX_RE.finditer(masked):
        curr = CURRENCY_ALIASES[m.group(2).lower()]
        add(m, m.group(1), "amount", negative=True, currency=curr)
    for m in _CURR_PAREN_NUM_RE.finditer(masked):
        curr = CURRENCY_ALIASES[m.group(1).lower()]
        add(m, m.group(2), "amount", negative=True, currency=curr)
    for m in _MONEY_PREFIX_RE.finditer(masked):
        curr = CURRENCY_ALIASES[m.group("curr").lower()]
        neg, plus = _is_negative_sign(m.group("sign1"), m.group("sign2"))
        add(m, m.group("num"), "amount", negative=neg, explicit_plus=plus, currency=curr)
    for m in _MONEY_SUFFIX_RE.finditer(masked):
        curr = CURRENCY_ALIASES[m.group("curr").lower()]
        neg, plus = _is_negative_sign(m.group("sign1"), m.group("neg2"))
        add(m, m.group("num"), "amount", negative=neg, explicit_plus=plus, currency=curr)
    for m in _PAREN_FIN_NUM_RE.finditer(masked):
        add(m, m.group(1), "quantity", negative=True)
    for m in YEAR_ONLY_RE.finditer(masked):
        add(m, m.group(0), "year", negative=False)
    for m in _QTY_RE.finditer(masked):
        neg, plus = _is_negative_sign(m.group("sign1"), m.group("neg2"))
        add(m, m.group("num"), "quantity", negative=neg, explicit_plus=plus)

    spans.sort(key=lambda s: s.start)
    return spans, frozenset(ids), frozenset(dates)


def extract_evidence(text: str) -> PassageEvidence:
    """Extract typed PassageEvidence using the shared signed-number extractor."""

    spans, ids, dates = extract_signed_numbers(text, strip_trailing_zeros=True)
    percentages: set[str] = set()
    amounts: set[tuple[str, str]] = set()
    quantities: set[str] = set()
    years: set[str] = set()
    for s in spans:
        if s.kind == "percent":
            percentages.add(f"{s.value}%")
        elif s.kind == "amount" and s.currency is not None:
            amounts.add((s.currency, s.value))
        elif s.kind == "year":
            years.add(s.value)
        else:
            quantities.add(s.value)
    return PassageEvidence(
        ids=ids,
        dates=dates,
        percentages=frozenset(percentages),
        amounts=frozenset(amounts),
        quantities=frozenset(quantities),
        years=frozenset(years),
    )


def has_negative_restatement(text: str, start: int, end: int) -> bool:
    """Whether the local clause immediately around ``text[start:end]`` expresses
    a negative direction (decrease, credit, refund, under budget, deficit, loss)."""

    before = _CLAUSE_SPLIT_RE.split(text[max(0, start - 65) : start])[-1]
    before = _AR_CLAUSE_CONJ_RE.split(before)[-1]
    after = _CLAUSE_SPLIT_RE.split(text[end : min(len(text), end + 40)])[0]
    after = _AR_CLAUSE_CONJ_RE.split(after)[0]
    return bool(_NEG_RESTATEMENT_BEFORE.search(before) or _NEG_RESTATEMENT_AFTER.search(after))


# -- Complete date extraction (ISO, English written, Arabic written) ------------------------

_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "يناير": 1,
    "كانون الثاني": 1,
    "feb": 2,
    "february": 2,
    "فبراير": 2,
    "شباط": 2,
    "mar": 3,
    "march": 3,
    "مارس": 3,
    "آذار": 3,
    "اذار": 3,
    "apr": 4,
    "april": 4,
    "أبريل": 4,
    "ابريل": 4,
    "نيسان": 4,
    "may": 5,
    "مايو": 5,
    "أيار": 5,
    "ايار": 5,
    "jun": 6,
    "june": 6,
    "يونيو": 6,
    "حزيران": 6,
    "jul": 7,
    "july": 7,
    "يوليو": 7,
    "تموز": 7,
    "aug": 8,
    "august": 8,
    "أغسطس": 8,
    "اغسطس": 8,
    "آب": 8,
    "اب": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "سبتمبر": 9,
    "أيلول": 9,
    "ايلول": 9,
    "oct": 10,
    "october": 10,
    "أكتوبر": 10,
    "اكتوبر": 10,
    "تشرين الأول": 10,
    "تشرين الاول": 10,
    "nov": 11,
    "november": 11,
    "نوفمبر": 11,
    "تشرين الثاني": 11,
    "dec": 12,
    "december": 12,
    "ديسمبر": 12,
    "كانون الأول": 12,
    "كانون الاول": 12,
}
_MONTH_NAMES_RE = "|".join(re.escape(k) for k in sorted(_MONTH_MAP, key=len, reverse=True))
_SLASH_ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2})/(\d{1,2})/(\d{1,2})\b")
_DMY_WRITTEN_RE = re.compile(
    rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+|من\s+)?({_MONTH_NAMES_RE})\.?,?\s+((?:19|20)\d{{2}})\b",
    re.I,
)
_MDY_WRITTEN_RE = re.compile(
    rf"(?<!\w)({_MONTH_NAMES_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{{2}})\b",
    re.I,
)


def _iso_or_none(year: int, month: int, day: int) -> str | None:
    try:
        return _date(year, month, day).isoformat()
    except ValueError:
        return None


def extract_dates(text: str) -> frozenset[str]:
    """Extract canonical ``YYYY-MM-DD`` dates from ISO, slash-ISO, and written dates."""

    norm = text.translate(AR_NUM_TRANS)
    found: set[str] = set()
    for m in ISO_DATE_RE.finditer(norm):
        parts = m.group(0).split("-")
        iso = _iso_or_none(int(parts[0]), int(parts[1]), int(parts[2]))
        if iso is not None:
            found.add(iso)
    for m in _SLASH_ISO_DATE_RE.finditer(norm):
        iso = _iso_or_none(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if iso is not None:
            found.add(iso)
    for m in _DMY_WRITTEN_RE.finditer(norm):
        month = _MONTH_MAP.get(m.group(2).lower())
        if month is not None:
            iso = _iso_or_none(int(m.group(3)), month, int(m.group(1)))
            if iso is not None:
                found.add(iso)
    for m in _MDY_WRITTEN_RE.finditer(norm):
        month = _MONTH_MAP.get(m.group(1).lower())
        if month is not None:
            iso = _iso_or_none(int(m.group(3)), month, int(m.group(2)))
            if iso is not None:
                found.add(iso)
    return frozenset(found)


def mask_dates(text: str) -> str:
    """Replace valid complete dates (ISO, slash-ISO, English/Arabic written) with spaces."""

    norm = text.translate(AR_NUM_TRANS)
    out = text
    for pattern, kind in (
        (ISO_DATE_RE, "iso"),
        (_SLASH_ISO_DATE_RE, "slash"),
        (_DMY_WRITTEN_RE, "dmy"),
        (_MDY_WRITTEN_RE, "mdy"),
    ):
        for m in pattern.finditer(norm):
            if kind == "iso":
                parts = m.group(0).split("-")
                valid = _iso_or_none(int(parts[0]), int(parts[1]), int(parts[2])) is not None
            elif kind == "slash":
                valid = _iso_or_none(int(m.group(1)), int(m.group(2)), int(m.group(3))) is not None
            elif kind == "dmy":
                month = _MONTH_MAP.get(m.group(2).lower())
                valid = (
                    month is not None
                    and _iso_or_none(int(m.group(3)), month, int(m.group(1))) is not None
                )
            else:
                month = _MONTH_MAP.get(m.group(1).lower())
                valid = (
                    month is not None
                    and _iso_or_none(int(m.group(3)), month, int(m.group(2))) is not None
                )
            if valid:
                out = _mask_span(out, m.start(), m.end())
    return out


def extract_ids_with_raw(text: str) -> list[tuple[str, str, int, int]]:
    """Return ``(lowercased_id, raw_id, start, end)`` for exact identifiers in ``text``."""

    norm = text.translate(AR_NUM_TRANS)
    return [
        (m.group(0).lower(), text[m.start() : m.end()], m.start(), m.end())
        for m in ID_RE.finditer(norm)
    ]


# -- Clause-level financial figure association ----------------------------------------------

_CLAUSE_SPLIT_RE = re.compile(
    r"[.;\n!?|،؛]|,(?!\d{3}\b)|\b(?:and|while|whereas|but|versus|vs\.?)\b", re.I
)
_AR_CLAUSE_CONJ_RE = re.compile(r"\s+و(?=[\u0600-\u06ff]{2,})")

_FIELD_CONCEPTS: dict[str, str] = {
    "balance": "balance",
    "رصيد": "balance",
    "الرصيد": "balance",
    "fee": "fee",
    "fees": "fee",
    "charge": "fee",
    "charges": "fee",
    "رسم": "fee",
    "الرسم": "fee",
    "رسوم": "fee",
    "الرسوم": "fee",
    "refund": "refund",
    "refunds": "refund",
    "استرداد": "refund",
    "الاسترداد": "refund",
    "credit": "credit",
    "credits": "credit",
    "دائن": "credit",
    "ائتمان": "credit",
    "debit": "debit",
    "debits": "debit",
    "مدين": "debit",
    "discount": "discount",
    "discounts": "discount",
    "خصم": "discount",
    "الخصم": "discount",
    "تخفيض": "discount",
    "tax": "tax",
    "taxes": "tax",
    "vat": "tax",
    "ضريبة": "tax",
    "الضريبة": "tax",
    "ضرائب": "tax",
    "الضرائب": "tax",
    "total": "total",
    "subtotal": "total",
    "إجمالي": "total",
    "الإجمالي": "total",
    "اجمالي": "total",
    "المجموع": "total",
    "net": "net",
    "صافي": "net",
    "الصافي": "net",
    "revenue": "revenue",
    "revenues": "revenue",
    "sales": "revenue",
    "إيراد": "revenue",
    "إيرادات": "revenue",
    "الإيرادات": "revenue",
    "مبيعات": "revenue",
    "المبيعات": "revenue",
    "cost": "cost",
    "costs": "cost",
    "expense": "cost",
    "expenses": "cost",
    "تكلفة": "cost",
    "التكلفة": "cost",
    "مصروف": "cost",
    "مصروفات": "cost",
    "المصروفات": "cost",
    "profit": "profit",
    "profits": "profit",
    "margin": "profit",
    "ربح": "profit",
    "أرباح": "profit",
    "الأرباح": "profit",
    "هامش": "profit",
    "loss": "loss",
    "losses": "loss",
    "خسارة": "loss",
    "الخسارة": "loss",
    "خسائر": "loss",
    "budget": "budget",
    "ميزانية": "budget",
    "الميزانية": "budget",
    "variance": "variance",
    "difference": "variance",
    "change": "variance",
    "تباين": "variance",
    "انحراف": "variance",
    "فرق": "variance",
    "الفرق": "variance",
    "تغير": "variance",
    "التغير": "variance",
    "payment": "payment",
    "paid": "payment",
    "دفع": "payment",
    "دفعة": "payment",
    "مدفوع": "payment",
    "المدفوع": "payment",
    "deposit": "deposit",
    "وديعة": "deposit",
    "الوديعة": "deposit",
    "penalty": "penalty",
    "fine": "penalty",
    "غرامة": "penalty",
    "الغرامة": "penalty",
    "interest": "interest",
    "فائدة": "interest",
    "الفائدة": "interest",
    "adjustment": "adjustment",
    "تعديل": "adjustment",
    "التعديل": "adjustment",
    "تسوية": "adjustment",
    "التسوية": "adjustment",
    "commission": "commission",
    "عمولة": "commission",
    "العمولة": "commission",
    "shipping": "shipping",
    "freight": "shipping",
    "delivery": "shipping",
    "شحن": "shipping",
    "الشحن": "shipping",
    "توصيل": "shipping",
}

_CLAUSE_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "to",
        "of",
        "in",
        "on",
        "for",
        "at",
        "by",
        "with",
        "from",
        "as",
        "it",
        "its",
        "this",
        "that",
        "there",
        "has",
        "have",
        "had",
        "usd",
        "eur",
        "egp",
        "gbp",
        "aed",
        "sar",
        "dollar",
        "dollars",
        "euro",
        "euros",
        "pound",
        "pounds",
        "dirham",
        "dirhams",
        "riyal",
        "riyals",
        "percent",
        "في",
        "من",
        "على",
        "إلى",
        "الى",
        "هو",
        "هي",
        "كان",
        "كانت",
        "تبلغ",
        "يبلغ",
        "بلغ",
        "بلغت",
        "دولار",
        "دولارات",
        "يورو",
        "جنيه",
        "درهم",
        "ريال",
        "سالب",
        "ناقص",
    }
)


def _clause_around(text: str, start: int, end: int) -> str:
    """Return the local clause surrounding ``text[start:end]`` (excluding the number itself)."""

    left = text[max(0, start - 90) : start]
    right = text[end : min(len(text), end + 45)]
    left_parts = _CLAUSE_SPLIT_RE.split(left)
    left_clause = _AR_CLAUSE_CONJ_RE.split(left_parts[-1])[-1]
    right_parts = _CLAUSE_SPLIT_RE.split(right)
    right_clause = _AR_CLAUSE_CONJ_RE.split(right_parts[0])[0]
    return f"{left_clause} {right_clause}"


def figure_context(text: str, span: SignedNumber) -> tuple[frozenset[str], frozenset[str]]:
    """Return ``(canonical_concepts, content_words)`` associated with ``span`` in ``text``."""

    clause = _clause_around(text, span.start, span.end)
    tokens = [t.lower() for t in re.findall(r"[A-Za-z\u0600-\u06ff]+", clause)]
    concepts: set[str] = set()
    words: set[str] = set()
    for tok in tokens:
        if tok in _FIELD_CONCEPTS:
            concepts.add(_FIELD_CONCEPTS[tok])
        elif tok.startswith("وال") and tok[1:] in _FIELD_CONCEPTS:
            concepts.add(_FIELD_CONCEPTS[tok[1:]])
        if tok not in _CLAUSE_STOPWORDS and len(tok) > 1:
            words.add(tok)
    return frozenset(concepts), frozenset(words)


def field_values(text: str, spans: list[SignedNumber]) -> dict[str, set[str]]:
    """Index clearly labelled financial figures, allowing multiple values per field."""
    fields: dict[str, set[str]] = {}
    for span in spans:
        if span.kind == "year":
            continue
        concepts, _ = figure_context(text, span)
        if len(concepts) == 1:
            fields.setdefault(next(iter(concepts)), set()).add(span.value)
    return fields


def wrong_field(fields: dict[str, set[str]], text: str, span: SignedNumber, value: str) -> bool:
    """Reject a copied figure when only another field supports that value."""
    if len(fields) < 2 or span.kind == "year":
        return False
    concepts, _ = figure_context(text, span)
    if len(concepts) != 1:
        return False
    expected = fields.get(next(iter(concepts)))
    return bool(expected and value not in expected and any(value in vs for vs in fields.values()))


def translation_codes(text: str) -> frozenset[str]:
    """Include product codes with letter segments alongside numeric record IDs."""
    norm = text.translate(AR_NUM_TRANS)
    return frozenset(
        match.group().lower()
        for pattern in (ID_RE, IDENTIFIER)
        for match in pattern.finditer(norm)
        if not re.fullmatch(r"FY(?:19|20)\d{2}", match.group(), re.I)
    )


def financial_figures(
    spans: list[SignedNumber], values: list[str] | None = None
) -> Counter[tuple[str, str]]:
    """Keep units paired with signed values, including repeated amounts."""
    return Counter(
        (span.currency or span.kind, values[i] if values is not None else span.value)
        for i, span in enumerate(spans)
        if span.kind in ("amount", "percent")
    )
