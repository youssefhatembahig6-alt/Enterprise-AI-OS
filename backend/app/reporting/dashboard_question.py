"""Chat questions asked from the sales dashboard, limited to the view they came from.

The browser sends filters only. The server writes the view's period and region into the
question where the question leaves them out, saves the view with the run, and, whatever plan
the model or the rules then make, refuses any plan that looks outside it: a question asked
about one region is never answered for the whole company.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

from app.reporting import analysis as an
from app.reporting.contracts import Period
from app.reporting.dashboard_scope import Window, comparison_window
from app.reporting.requirements import Needs
from app.reporting.router import extract_periods
from app.schemas.dashboard import DashboardContext

_COMPARES = re.compile(
    r"\b(?:chang\w*|compar\w*|vs|versus|against|grow\w*|grew|rose|rise|fell|fall\w*|drop\w*|"
    r"declin\w*|increas\w*|decreas\w*|differen\w*|why|drove|driv\w*|contribut\w*|previous|prior|"
    r"better|worse)\b",
    re.I,
)
_DAYS = re.compile(
    r"\b(?:which|what|top|best|worst|highest|lowest|busiest|strongest|weakest)\s+"
    r"(?:\w+\s+){0,2}days?\b",
    re.I,
)
_SALES = re.compile(
    r"\b(?:sales|sold|sell\w*|revenue|orders?|customers?|products?|regions?|units|tiers?|aov|"
    r"average\s+order)\b|المبيعات|الطلبات|العملاء|المنتجات|المناطق|الإيرادات",
    re.I,
)
_MONTH_NUMBER = {name.lower(): i for i, name in enumerate(calendar.month_abbr) if name}
# "May" and "March" only as written with a capital: they are also ordinary words.
_BARE_MONTH = re.compile(
    r"\b(?P<month>(?i:january|february|april|june|july|august|september|october|november"
    r"|december)|March|May(?!\s+(?:I|we|you)\b)|Jan|Feb|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\b"
    r"(?:\s+(?P<day>\d{1,2}(?:st|nd|rd|th)?"
    r"(?:\s*(?:-|\u2013|to|and)\s*\d{1,2}(?:st|nd|rd|th)?)?)(?!\w)|(?!\s*\d))"
)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


class OutsideView(Exception):
    """The plan needs figures the dashboard view does not hold."""

    def __init__(self, english: str, arabic: str) -> None:
        super().__init__(english)
        self.messages = (english, arabic)


@dataclass(frozen=True, slots=True)
class ViewLimit:
    window: Window
    previous: Window | None
    region: str | None
    currency: str

    @classmethod
    def of(cls, context: DashboardContext) -> ViewLimit:
        window = Window(context.start, context.end)
        return cls(
            window=window,
            previous=comparison_window(window) if context.compare else None,
            region=context.region,
            currency=context.currency,
        )

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> ViewLimit:
        def read(part: dict[str, str] | None) -> Window | None:
            if part is None:
                return None
            return Window(date.fromisoformat(part["start"]), date.fromisoformat(part["end"]))

        window = read(record["period"])
        assert window is not None  # noqa: S101 - always saved
        region = record.get("region")
        return cls(
            window, read(record.get("comparison")), region and region["value"], record["currency"]
        )

    def record(self) -> dict[str, Any]:
        """Saved with the run's first event: shown on the answer and read by the worker."""

        def part(window: Window | None) -> dict[str, str] | None:
            if window is None:
                return None
            return {
                "start": window.start.isoformat(),
                "end": window.end.isoformat(),
                "label": window.label,
            }

        return {
            "period": part(self.window),
            "comparison": part(self.previous),
            "region": {"value": self.region, "label": self.region_label} if self.region else None,
            "currency": self.currency,
            "source": "Company sales dataset",
        }

    @property
    def region_label(self) -> str:
        return an.show_value("region", self.region)

    def describe(self) -> str:
        parts = [self.window.label]
        if self.previous is not None:
            parts.append(f"compared with {self.previous.label}")
        parts.append(self.region_label if self.region else "all regions")
        return f"{', '.join(parts)}, {self.currency}"


def _year_for(month: int, view: ViewLimit) -> int:
    """The year a month named without one means on this page: the month of the period, else of
    the comparison, else of the period's last year (which the view then refuses)."""

    for window in (view.window, view.previous):
        if window is None:
            continue
        day = window.end.replace(day=1)
        while day >= window.start.replace(day=1):
            if day.month == month:
                return day.year
            day = (day - timedelta(days=1)).replace(day=1)
    return view.window.end.year


def _dated(question: str, view: ViewLimit) -> str:
    """ "net sales in June" → "net sales in June 2026". Left without a year, the view's period
    would be added beside the month ("in June in June 2026")."""

    def year(found: re.Match[str]) -> str:
        month = _MONTH_NUMBER[found["month"][:3].lower()]
        day = f" {found['day']}," if found["day"] else ""
        return f"{found['month']}{day} {_year_for(month, view)}"

    return _BARE_MONTH.sub(year, question)


def scoped_question(question: str, view: ViewLimit) -> str:
    """The question with the view's region and period where it names none of its own."""

    body = " ".join(question.split())
    end = body[-1] if body[-1:] in ("?", ".", "!") else ""
    body = body[: len(body) - len(end)].rstrip()
    compare_with = None
    if view.previous is not None and _COMPARES.search(question):
        compare_with = view.previous.label
    if extract_periods(body) or _YEAR.search(body):
        compare_with = None  # the question names its own periods
    else:
        body = _dated(body, view)
    if view.region and view.region_label.lower() not in body.lower():
        body += f" in the {view.region_label} region"
    named = [(p.start, p.end) for p in extract_periods(body)]
    if not named and not _YEAR.search(body):
        body += f" in {view.window.label}"
    elif named != [(view.window.start, view.window.end)]:
        compare_with = None  # "compare May and June"
    if compare_with:
        body += f" compared with {compare_with}"
    return body + (end or "?")


_SIMPLE = re.compile(
    r"(?:(?:what (?:was|were|is|are)|show(?: me)?|how many) )?"
    r"(?:(?:our|the|total|fulfilled) )*"
    r"(?:(?:net |gross )?sales|revenue|orders|customers|units sold|average order value|"
    r"top (?:[0-9]+ )?products(?: by net sales)?|which product generated the most revenue)"
    r"(?: by (?:day|region|product))?",
    re.I,
)


def simple_view_question(question: str, view: ViewLimit) -> bool:
    """Recognize only simple prompts with the exact context appended by scoped_question."""
    body = question.rstrip("?.!").removesuffix(f" in {view.window.label}")
    if view.region:
        body = body.removesuffix(f" in the {view.region_label} region")
    return bool(_SIMPLE.fullmatch(body))


def view_needs(question: str, needs: Needs) -> Needs | None:
    """What a dashboard question asks, for the rules to plan when no model plan exists; None
    when it names nothing the dashboard measures. Without this check the rules would answer
    any question with the total of the view."""

    if _DAYS.search(question) and not needs.splits:
        needs = replace(needs, splits=("day",))
    return needs if needs.measures or needs.splits or _SALES.search(question) else None


def limit_plan(
    plan: an.Plan, view: ViewLimit, statuses: tuple[str, ...], regions: tuple[str, ...]
) -> an.Plan:
    """The plan held to the view: its region and currency are always applied, and a plan for
    other days, another region, other order statuses or invoices is refused."""

    def refuse(english: str, arabic: str) -> OutsideView:
        return OutsideView(
            f"{english} This question is limited to the dashboard view: {view.describe()}. "
            "Remove the dashboard context to ask about other sales data.",
            f"{arabic} هذا السؤال مقيد بعرض لوحة المبيعات الحالي. "
            "أزل سياق لوحة المبيعات للسؤال عن بيانات أخرى.",
        )

    if view.region is not None and view.region not in regions:
        raise refuse("That region is not in the data you can access.", "المنطقة غير متاحة.")
    first = view.previous.start if view.previous is not None else view.window.start
    if any(not _inside(p, first, view.window.end) for p in plan.periods) or plan.uncovered:
        raise refuse("The question needs other days.", "يحتاج السؤال إلى فترة أخرى.")
    if plan.source not in ("orders", "lines") or plan.date_basis != "order_date":
        raise refuse("The dashboard does not hold invoices.", "لا تتضمن اللوحة بيانات الفواتير.")
    if set(plan.statuses) != set(statuses):
        raise refuse(
            "The dashboard holds fulfilled orders only.", "تتضمن اللوحة الطلبات المنفذة فقط."
        )
    filters = dict(plan.filters)
    if view.region is not None:
        if filters.get("region", (view.region,)) != (view.region,):
            raise refuse("The question asks about another region.", "يتناول السؤال منطقة أخرى.")
        filters["region"] = (view.region,)
    return an.replace_plan(plan, filters=tuple(filters.items()), currency=view.currency)


def _inside(period: Period, first: date, last: date) -> bool:
    return first <= period.start and period.end <= last
