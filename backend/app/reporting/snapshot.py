"""Deterministic snapshot questions. Never infer receipt dates from the PAID flag."""

import calendar
import re
from datetime import date
from typing import Literal

from app.reporting import analysis as an
from app.reporting.contracts import Period
from app.reporting.ledger_scope import FULFILLED
from app.reporting.router import day_period, extract_periods

AGING = re.compile(
    r"\b(?:overdue|past (?:the )?due|past-due|late (?:bills?|invoices?)|"
    r"invoices? (?:are )?late)\b|متأخر|تجاوزت تاريخ الاستحقاق",
    re.I,
)
OUTSTANDING = re.compile(
    r"\b(?:outstanding(?! (?:orders?|work|items?|actions?|questions?|achievements?|"
    r"performance|results?|service))|receivables?|unpaid|owe[ds]?|owing)\b|المستحقة|غير المدفوعة",
    re.I,
)


_RECONCILE = re.compile(r"\binvoiced\b.*\bcollected\b|\bcollected\b.*\binvoiced\b", re.I)


def receivables(text: str) -> bool:
    if re.search(r"\b(?:tasks?|tickets?|projects?|issues?|leave|loans?|payables?)\b", text, re.I):
        return False
    return bool(AGING.search(text) or OUTSTANDING.search(text) or _RECONCILE.search(text))


HISTORY = re.compile(
    r"\b(?:cash (?:arrived|received|collected|reached|deposited|flow|inflow)|cash did|"
    r"collections received|"
    r"payments? received|recognized revenue|recognised revenue|revenue recognition)\b"
    r"|النقدية المحصلة|الإيراد المعترف",
    re.I,
)
CATALOGUE = re.compile(r"\b(?:sku|[a-z]{2,8}-\d{4}|family)\b", re.I)
ALIAS = re.compile(r"\b(?:integration hub|analytics studio)\b", re.I)


def limitation(question: str) -> tuple[str, str] | None:
    if HISTORY.search(question):
        return (
            "Dated payment records or revenue recognition evidence are missing. "
            "An invoice status cannot establish when cash arrived or revenue was earned.",
            "حالة الفاتورة لا تثبت تاريخ التحصيل أو الاعتراف بالإيراد.",
        )
    if ALIAS.search(question):
        return (
            "That product alias is unconfirmed. Please specify the catalogue name or SKU.",
            "الاسم البديل غير مؤكد. يرجى تحديد اسم المنتج في الكتالوج أو رمزه.",
        )
    return None


def invoice_plan(question: str, first: date, snapshot: date) -> an.Plan | None:
    """Only answer supported scopes. An issue window is distinct from the aging date."""
    text = " ".join(question.lower().split())
    if not receivables(text) or first > snapshot:
        return None
    months = [
        "يناير",
        "فبراير",
        "مارس",
        "أبريل",
        "مايو",
        "يونيو",
        "يوليو",
        "أغسطس",
        "سبتمبر",
        "أكتوبر",
        "نوفمبر",
        "ديسمبر",
    ]
    text = text.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    for spelling in (
        snapshot.isoformat(),
        f"{snapshot.day} {snapshot:%B %Y}",
        f"{snapshot:%B} {snapshot.day}, {snapshot.year}",
        f"{snapshot:%B} {snapshot.day} {snapshot.year}",
        f"{snapshot.day} {months[snapshot.month - 1]} {snapshot.year}",
    ):
        text = text.replace(spelling.lower(), "snapshot")
    period = day_period(first, snapshot)
    issued = re.search(
        r"\b(?:issued (?:in |during )?|in |during |for )((?:q[1-4] )?20\d\d)\b", text
    )
    if issued:
        window = an.read_period(issued[1].upper())
        if not window or window.start < first or window.end > snapshot:
            return None
        period = window
        text = text.replace(issued[0], "")
    # Refuse extra scopes rather than silently dropping a customer, date or status.
    text = re.sub(r"(?:haven['\u2019]t|have not) paid", "unpaid", text)
    # Only accept a ranking when both the entity and the ranking measure are clear.
    ranked = re.search(r"\b(?:highest|largest|biggest|most|top(?: (\d{1,2}))?)\b", text)
    leader = bool(ranked and re.search(r"\b(?:customers?|clients?)\b", text))
    leaders = 1
    if ranked and leader:
        plural = re.search(r"\b(?:customers|clients)\b", text)
        leaders = min(int(ranked[1] or 0) or (5 if plural else 1), an.MAX_TOP)
        text = re.sub(
            r"\b(?:which|has|have|by|highest|largest|biggest|most|top(?: \d{1,2})?)\b", "", text
        )
    split = None if leader else re.search(r"\b(?:by|per) (region|country)\b", text)
    if split:
        text = text.replace(split[0], "")
    breakdown = bool(_RECONCILE.search(text) or re.search(r"\b(?:percent(?:age)?|share)\b", text))
    if breakdown:
        text = re.sub(
            r"\b(?:difference|between|invoiced|collected|revenue|percent(?:age)?|share)\b", "", text
        )
    listing = bool(
        re.search(r"\b(?:which|list) (?:unpaid |overdue |outstanding )?invoices\b", text)
    )
    if listing:
        text = re.sub(r"\b(?:which|list)\b", "", text)
    if sum((leader, breakdown, listing, bool(split))) > 1:
        return None
    remaining = re.sub(
        r"\b(?:how|many|much|what|was|were|are|is|there|the|a|of|at|on|as|for|and|in|all|"
        r"fulfilled|orders?|status|underlying|include|showing|please|label|flag|with|"
        r"(?:do not substitute|rather than) (?:the )?order date(?: for the invoice issue date)?|"
        r"invoices?|invocies|bills?|overdue|past|due|unpaid|count|amount|value|total|number|"
        r"outstanding|accounts?|receivables?|owe[ds]?|owing|money|to|still|they|clients?|"
        r"المستحقة|غير|المدفوعة|علينا|لنا|"
        r"late|sum|usd|dollars?|who|customers?|us|that|their|do|we|our|currently|now|balance|"
        r"إجمالي|اجمالي|مجموع|ما|هو|فاتورة|فواتير|متأخرة|"
        r"show|give|me|snapshot|reference|date|marked|stored|labelled|labeled|flagged|"
        r"كم|عدد|الفواتير|المتأخرة|المفتوحة|قيمة|في|بتاريخ|حتى|المصنفة|عند|تاريخ|المرجع)\b",
        "",
        text,
    )
    if re.search(r"\w", remaining):
        return None
    if re.search(r"\b(?:we (?:still )?owe|owe (?:them|customers?))\b", text):
        return None
    labels = ("OVERDUE",) if AGING.search(text) else ("OPEN", "OVERDUE")
    dims: tuple[str, ...] = ()
    top = None
    if listing:
        dims, top = ("invoice_number",), an.MAX_TOP
    elif leader:
        dims, top = ("customer",), leaders
    elif split:
        dims = (split[1],)
    elif breakdown:
        dims = ("invoice_status",)
    return an.Plan(
        measures=("invoiced", "orders") if top or split else ("orders", "invoiced"),
        dims=dims,
        periods=(period,),
        filters=() if breakdown else (("invoice_status", labels),),
        statuses=FULFILLED,
        source="invoices",
        top=top,
        order="desc" if top or split else None,
        extras=("total_row",) if listing else (),
        chart="table",
        date_basis="issue_date",
        invoice_snapshot=snapshot,
        all_invoices=issued is None,
    )


def catalogue_plan(question: str, first: date, last: date, vocab: an.Vocab) -> an.Plan | None:
    """Resolve an explicit SKU or requested family without fuzzy matches."""
    text = question.casefold().strip(" .?")
    period = day_period(first, last)
    if match := re.search(r"\b((?:q[1-4] )?20\d\d)$", text):
        asked = an.read_period(match[1].upper())
        if not asked or asked.start < first or asked.end > last:
            return None
        period = asked
        text = re.sub(r"\s+(?:(?:in|during|for) )?$", "", text[: match.start()])
    text = re.sub(r"^(?:what were |show |find )?(?:net )?(?:fulfilled )?sales for ", "", text)
    text = re.sub(r" (?:net )?(?:fulfilled )?sales$", "", text)
    if text.endswith(" family"):
        name = text.removesuffix(" family")
        values = tuple(
            p for p in vocab.values.get("product", ()) if re.sub(r" \d+$", "", p.casefold()) == name
        )
        dimension = "product"
    else:
        values = tuple(
            s for s in vocab.values.get("sku", ()) if s.casefold() == text.removeprefix("sku ")
        )
        dimension = "sku"
    if not values:
        return None
    return an.Plan(
        measures=("net_sales",),
        dims=(),
        periods=(period,),
        filters=((dimension, values),),
        statuses=("FULFILLED",),
        source="lines",
        top=None,
        order=None,
        chart="table",
    )


TERRITORY = re.compile(
    r"(?:which|list|show) customers (?:are )?in (?P<country>[a-z ]+?) "
    r"(?:(?:but |and )?assigned to|with (?:recorded )?(?:sales )?region) "
    r"(?P<region>[a-z_ ]+)[?.]?",
    re.I,
)


def territory_plan(question: str, first: date, last: date, vocab: an.Vocab) -> an.Plan | None:
    match = TERRITORY.fullmatch(question.strip())
    if not match:
        return None
    country = vocab.match("country", match["country"])
    region = vocab.match("region", match["region"])
    if not country or not region:
        return None
    return an.Plan(
        measures=("orders",),
        dims=("customer",),
        periods=(day_period(first, last),),
        filters=(("country", (country,)), ("region", (region,))),
        statuses=(),
        source="orders",
        top=None,
        order=None,
        chart="table",
        customer_region=True,
    )


FAMILY_RANK = re.compile(
    r"\b(?:which|what|top|largest|best[- ]selling) (?:\w+ ){0,2}sku\b.*\bfamily\b", re.I
)
FISCAL = re.compile(r"\b(?:fiscal year|fy\s*\d{4})\b", re.I)
_FISCAL_TOTAL = re.compile(
    r"(?:(?:what (?:was|were)|show|give me) )?(?:the )?(?:total )?"
    r"(?:fulfilled (?:net )?|net fulfilled )sales (?:in|for|during) (?:the )?"
    r"(?:fiscal year |fy\s*)(\d{4})[, :]+(?:from )?([a-z]+ \d{4}) "
    r"(?:to|through|until) ([a-z]+ \d{4})[?.]?",
    re.I,
)


def fiscal_span(question: str, first: date, last: date) -> Period | None:
    """Validate an explicit, fully covered 12-month fiscal span even when extra filters appear."""

    fy_match = re.search(r"\b(?:fiscal year|fy)\s*(\d{4})\b", question, re.I)
    if fy_match is None:
        return None
    fy_year = int(fy_match.group(1))
    periods = extract_periods(question)
    if len(periods) != 1:
        return None
    period = periods[0]
    if period.start.day != 1:
        return None
    if period.end.day != calendar.monthrange(period.end.year, period.end.month)[1]:
        return None
    months = (period.end.year - period.start.year) * 12 + period.end.month - period.start.month + 1
    if months != 12 or fy_year not in (period.start.year, period.end.year):
        return None
    if period.start < first or period.end > last:
        return None
    return period


def fiscal_total(question: str, first: date, last: date) -> an.Plan | None:
    """Only an explicit, fully covered year. Never compare the two boundary months."""
    match = _FISCAL_TOTAL.fullmatch(" ".join(question.split()))
    if not match:
        return None
    start, end = (an.read_period(label.title()) for label in match.groups()[1:])
    if not start or not end or start.kind != "month" or end.kind != "month":
        return None
    months = (end.end.year - start.start.year) * 12 + end.end.month - start.start.month + 1
    if months != 12 or int(match[1]) not in (start.start.year, end.end.year):
        return None
    if start.start < first or end.end > last:
        return None
    return an.Plan(
        measures=("net_sales",),
        dims=(),
        periods=(day_period(start.start, end.end),),
        filters=(),
        statuses=("FULFILLED",),
        source="orders",
        top=None,
        order=None,
        chart="table",
    )


def month_extreme(question: str) -> tuple[Literal["desc", "asc"], int | None] | None:
    """The direction and the year, if one is named, of an unqualified ranking of months.
    Only then is net sales understood."""

    text = question.casefold()
    year = re.search(r"\b(?:in |of |for |during )?(20\d\d)\b", text)
    if year:
        text = text.replace(year[0], " ")
    match = re.search(r"\b(best|strongest|highest|worst|weakest|lowest)\b", text)
    if not match or not re.search(r"\bmonths?\b", text):
        return None
    rest = re.sub(
        r"\b(?:what|which|when|was|is|were|our|we|had|the|a|for|of|with|did|have|in|"
        r"best|worst|strongest|weakest|highest|lowest|performing|performance|"
        r"months?|sales|revenue|net|show|me|please|by|all|time|ever)\b",
        "",
        text,
    )
    if re.search(r"\w", rest):
        return None
    direction: Literal["desc", "asc"] = (
        "asc" if match[1] in ("worst", "weakest", "lowest") else "desc"
    )
    return direction, int(year[1]) if year else None
