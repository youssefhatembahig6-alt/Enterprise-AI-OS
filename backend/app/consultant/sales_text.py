"""The brief's sentences about verified sales, written by code in English and Arabic.

Each is made from typed values that the report workflow read and checked. No sentence gives a
cause, a profit or a forecast: the sales records hold none of them.
"""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from datetime import date

from app.consultant import render
from app.consultant.calendar_rules import Unreal
from app.consultant.render import Pair
from app.reporting.contracts import Period

# -- customers, products, places and periods in order ---------------------------------------------

# dimension: (one, several, one in Arabic, several in Arabic)
NOUNS: dict[str, tuple[str, str, str, str]] = {
    "customer": ("customer", "named customers", "عميل", "العملاء المسمّين"),
    "product": ("product", "products sold", "منتج", "المنتجات المباعة"),
    "region": ("region", "regions", "منطقة", "المناطق"),
    "country": ("country", "countries", "دولة", "الدول"),
    "tier": ("product tier", "product tiers", "فئة منتجات", "فئات المنتجات"),
    "month": ("month", "full months", "شهر", "الأشهر الكاملة"),
    "quarter": ("quarter", "full quarters", "ربع", "الأرباع الكاملة"),
    "year": ("year", "full years", "عام", "الأعوام الكاملة"),
}
_MEASURED: dict[str, Pair] = {
    "net_sales": ("verified net sales", "صافي المبيعات الموثّق"),
    "orders": ("verified number of orders", "عدد الطلبات الموثّق"),
    "units": ("verified units sold", "عدد الوحدات المباعة الموثّق"),
}
# (rank, name, amount, share of the total or "")
Row = tuple[int, str, Pair, str]


def when(period: Period, whole: bool, part: Pair | None = None) -> Pair:
    """The days that an order covers and, when it is not of the whole company, whose sales."""

    of, of_ar = (f", {part[0]} only", f"، {part[1]} فقط") if part else ("", "")
    if whole:
        return (
            f"over all available data ({period.label}){of}",
            f"على كل البيانات المتاحة ({render.iso(period.label)}){of_ar}",
        )
    word = "in" if period.kind in ("month", "quarter") or period.label.isdigit() else "for"
    return f"{word} {period.label}{of}", f"في {render.iso(period.label)}{of_ar}"


def _of_total(row: Row, first: bool, total: Pair) -> Pair:
    _, _, shown, share = row
    if not share:
        return shown
    of, of_ar = total if first else ("", "")
    return f"{shown[0]}, {share}{of}", f"{render.iso(shown[1])}، {render.iso(share)}{of_ar}"


def whole_of(part: Pair | None) -> Pair:
    """What a share is a share of."""

    if part is None:
        return " of the total", " من الإجمالي"
    return f" of the total for {part[0]}", f" من إجمالي {part[1]}"


def in_order(
    dimension: str,
    key: str,
    rows: list[Row],
    order: str | None,
    when: Pair,
    total: Pair,
    more: int = 0,
    first: bool = False,
) -> Pair:
    """Every name with its place, amount and share; equal amounts share a place. ``first``:
    these are the first ones of a longer order."""

    _, nouns, _, nouns_ar = NOUNS[dimension]
    measure, measure_ar = _MEASURED[key]
    way, way_ar = {
        "desc": (", highest first", "، من الأعلى إلى الأقل"),
        "asc": (", lowest first", "، من الأقل إلى الأعلى"),
    }.get(order or "", ("", ""))
    places = [r[0] for r in rows]
    en, ar = [], []
    for n, row in enumerate(rows):
        tied = order is not None and places.count(row[0]) > 1
        shown, shown_ar = _of_total(row, n == 0, total)
        at = f"{row[0]}. " if order else ""
        en.append(f"{at}{row[1]} ({shown}{', tied' if tied else ''})")
        ar.append(f"{at}{render.iso(row[1])} ({shown_ar}{'، تعادل' if tied else ''})")
    rest, rest_ar = (f", and {more} more", f"، و{more} غيرها") if more else ("", "")
    if first and order and len(rows) > 1:
        most, most_ar = ("highest", "أعلى") if order == "desc" else ("lowest", "أقل")
        n = len(rows) + more
        return (
            f"The {n} {nouns} with the {most} {measure}, {when[0]}: {'; '.join(en)}{rest}.",
            f"{most_ar} {n} من {nouns_ar} في {measure_ar}، {when[1]}: {'؛ '.join(ar)}{rest_ar}.",
        )
    return (
        f"{nouns[:1].upper()}{nouns[1:]} by {measure}{way}, {when[0]}: {'; '.join(en)}{rest}.",
        f"{nouns_ar} حسب {measure_ar}{way_ar}، {when[1]}: {'؛ '.join(ar)}{rest_ar}.",
    )


def first_of(
    dimension: str, key: str, rows: list[Row], order: str, when: Pair, total: Pair
) -> Pair:
    """The one asked for, or those that share the first place, and the ones next to it."""

    _, nouns, _, nouns_ar = NOUNS[dimension]
    measure, measure_ar = _MEASURED[key]
    most, most_ar = ("highest", "الأعلى") if order == "desc" else ("lowest", "الأقل")
    first = [r for r in rows if r[0] == 1]
    names, names_ar = (
        render.listed([r[1] for r in first], "en"),
        render.listed([r[1] for r in first], "ar"),
    )
    shown, shown_ar = _of_total(first[0], True, total)
    if len(first) > 1:
        en = (
            f"{names} tie for the {most} {measure} of the {nouns} {when[0]}: {first[0][2][0]} each."
        )
        ar = (
            f"{names_ar} متعادلة في كونها {most_ar} في {measure_ar} بين {nouns_ar} {when[1]}: "
            f"{render.iso(first[0][2][1])} لكل منها."
        )
    else:
        en = f"{names} has the {most} {measure} of the {nouns} {when[0]}: {shown}."
        ar = f"{names_ar}: {most_ar} في {measure_ar} بين {nouns_ar} {when[1]}، بقيمة {shown_ar}."
    if after := [r for r in rows if r[0] != 1][:4]:
        en += f" Next: {render._join([f'{r[1]} ({r[2][0]})' for r in after], 'en')}."
        rest_ar = [f"{render.iso(r[1])} ({render.iso(r[2][1])})" for r in after]
        ar += f" يليه: {render._join(rest_ar, 'ar')}."
    return en, ar


def share_of(name_: str, key: str, shown: Pair, share: str, total: Pair, when: Pair) -> Pair:
    measure, measure_ar = _MEASURED[key]
    return (
        f"{name_}: {share} of {measure} {when[0]} ({shown[0]} of {total[0]}).",
        f"{render.iso(name_)}: {render.iso(share)} من {measure_ar} {when[1]} "
        f"({render.iso(shown[1])} من {render.iso(total[1])}).",
    )


def changed_most(dimension: str, names: list[str], sign: int, way: int) -> Pair:
    """``way``: 1 when the largest rise is asked for, -1 for the largest fall."""

    _, nouns, _, nouns_ar = NOUNS[dimension]
    who, who_ar = render.listed(names, "en"), render.listed(names, "ar")
    if sign == way:
        verb, verb_ar = ("grew", "نموًا") if way > 0 else ("fell", "انخفاضًا")
        return (
            f"{who} {verb} most of the {nouns}, by amount.",
            f"{who_ar}: الأكثر {verb_ar} بالقيمة بين {nouns_ar}.",
        )
    none, none_ar = ("grew", "لم ينمُ") if way > 0 else ("fell", "لم ينخفض")
    near, near_ar = {
        0: ("did not change", "لم يتغير"),
        1: ("grew least", "الأقل نموًا"),
        -1: ("fell least", "الأقل انخفاضًا"),
    }[sign]
    return (
        f"None of the {nouns} {none}; {who} {near}.",
        f"{none_ar} أي من {nouns_ar}؛ {who_ar}: {near_ar}.",
    )


def moved(
    name: str, key: str, first: Pair, second: Pair, change: Pair, percent: str, sign: int,
    periods: Pair,
) -> Pair:  # fmt: skip
    """One name's change between ``periods``; ``percent`` is empty from a zero base."""

    measure, measure_ar = _MEASURED[key]
    way, way_ar = {1: ("up", "بزيادة"), -1: ("down", "بانخفاض"), 0: ("no change", "دون تغيّر")}[sign]
    by = f" {change[0]}{f' ({percent})' if percent else ''}" if sign else ""
    by_ar = (
        f" {render.iso(change[1])}{f' ({render.iso(percent)})' if percent else ''}" if sign else ""
    )
    return (
        f"{name}: {measure} from {first[0]} in {periods[0]} to {second[0]} in {periods[1]}, "
        f"{way}{by}.",
        f"{render.iso(name)}: {measure_ar} من {render.iso(first[1])} في "
        f"{render.iso(periods[0])} إلى "
        f"{render.iso(second[1])} في {render.iso(periods[1])}، {way_ar}{by_ar}.",
    )


def only_one_period(names: list[str]) -> Pair:
    return (
        f"{render.listed(names, 'en')} had sales in only one of the two periods, so no change is "
        "given for it.",
        f"{render.listed(names, 'ar')}: لها مبيعات في فترة واحدة فقط من الفترتين، لذلك لا يُذكر "
        "لها تغيّر.",
    )


def partly_covered(last: date, after: Period) -> Pair:
    return (
        f"The sales data ends on {_day(last)}, so nothing after that day "
        f"({after.label}) is included.",
        f"تنتهي بيانات المبيعات في {render.iso(_day(last))}، لذلك لا يشمل الرقم ما بعد هذا اليوم "
        f"({render.iso(after.label)}).",
    )


def _day(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def register_owed(shown: str, invoices: int, overdue: bool, as_of: date) -> Pair:
    kind, kind_ar = ("overdue", "المتأخرة") if overdue else ("outstanding", "غير المسددة")
    s = "" if invoices == 1 else "s"
    return (
        f"The company's own sales records show {shown} {kind} on {invoices:,} "
        f"invoice{s} of fulfilled orders, as of {_day(as_of)}.",
        f"تُظهر سجلات مبيعات الشركة أن قيمة الفواتير {kind_ar} هي {render.iso(shown)} على "
        f"{invoices:,} من فواتير الطلبات المنفذة، في {render.iso(_day(as_of))}.",
    )


def register_debtors(rows: list[Row], total: str, overdue: bool, as_of: date) -> Pair:
    """``total``: what all customers owe together, more than the few that are listed."""

    kind, kind_ar = ("overdue", "المتأخر") if overdue else ("outstanding", "غير المسدد")
    places = [r[0] for r in rows]
    tied = [places.count(n) > 1 for n in places]
    en = "; ".join(
        f"{n}. {who} ({shown[0]}{', tied' if tie else ''})"
        for (n, who, shown, _), tie in zip(rows, tied, strict=True)
    )
    ar = "؛ ".join(
        f"{n}. {render.iso(who)} ({render.iso(shown[1])}{'، تعادل' if tie else ''})"
        for (n, who, shown, _), tie in zip(rows, tied, strict=True)
    )
    return (
        f"Customers by the amount {kind} in the company's own sales records, highest first, as of "
        f"{_day(as_of)}: {en}. All customers together: {total}.",
        f"العملاء حسب المبلغ {kind_ar} في سجلات مبيعات الشركة، من الأعلى إلى الأقل، في "
        f"{render.iso(_day(as_of))}: {ar}. إجمالي جميع العملاء: {render.iso(total)}.",
    )


REGISTER_IS_NOT_ODOO: Pair = (
    "These records and Odoo are separate: their amounts are not added together or checked against "
    "each other.",
    "هذه السجلات وOdoo مصدران منفصلان: لم تُجمع مبالغهما ولم تُطابق.",
)


ODOO_NOT_RANKED: Pair = (
    "The invoices read from Odoo are not ranked by the amount owed, and they do not name the "
    "customer.",
    "لم تُرتَّب الفواتير المقروءة من Odoo حسب المبلغ المستحق، ولا تذكر اسم العميل.",
)


def past_sales_only(dimension: str) -> Pair:
    one, _, one_ar, _ = NOUNS[dimension]
    return (
        f"The order shows past sales only: it says nothing about the profit of a {one} or its "
        "future demand.",
        f"يعكس هذا الترتيب المبيعات السابقة فقط: لا يدل على ربحية أي {one_ar} ولا على الطلب "
        "المستقبلي.",
    )


def profit_and_demand(dimension: str) -> Pair:
    one, _, one_ar, _ = NOUNS[dimension]
    return (
        f"the profit of each {one} and its expected future demand (the sales data holds neither)",
        f"ربحية كل {one_ar} والطلب المتوقع مستقبلًا (لا تتضمنهما بيانات المبيعات)",
    )


def review_first(dimension: str, single: bool) -> Pair:
    """The advice that past sales support: where a review starts, not where money goes."""

    if dimension == "customer" and not single:
        return (
            "Review these accounts first, for their historical contribution.",
            "راجع هذه الحسابات أولًا لمساهمتها التاريخية.",
        )
    return (
        "Start a review at the top of this order, for its historical contribution.",
        "ابدأ المراجعة من أول هذا الترتيب لمساهمته التاريخية.",
    )


NOT_A_LOSS: Pair = (
    "Low sales alone do not show a loss, so they do not support stopping or cutting anything.",
    "انخفاض المبيعات وحده لا يعني الخسارة، لذلك لا يكفي لإيقاف أو تقليص أي شيء.",
)
CHECK_COSTS: Pair = (
    "Check the cost, the margin and the reason for the low sales before stopping or cutting "
    "anything.",
    "تحقّق من التكلفة والهامش وسبب انخفاض المبيعات قبل إيقاف أو تقليص أي شيء.",
)
CONFIRM_MARGIN: Pair = (
    "Confirm the margin and the current demand before committing time or money.",
    "تأكد من الهامش والطلب الحالي قبل تخصيص وقت أو مال.",
)
CHECK_CONTRIBUTORS: Pair = (
    "Check which customers, products or regions contributed to the change before any new spending.",
    "تحقّق من العملاء أو المنتجات أو المناطق التي ساهمت في التغيّر قبل أي إنفاق جديد.",
)


# -- how the dates of a sales question were read --------------------------------------------------


def all_data(period: str) -> Pair:
    return (
        f"The question names no dates, so all available sales data is used: {period}.",
        f"لا يذكر السؤال تواريخ، لذلك استُخدمت كل بيانات المبيعات المتاحة: {render.iso(period)}.",
    )


def latest_year(periods: list[str]) -> Pair:
    return (
        f"The question gives no year, so the latest one that the sales data covers in full is "
        f"used: {render.listed(periods, 'en')}.",
        "لا يذكر السؤال السنة، لذلك استُخدمت أحدث سنة تغطيها بيانات المبيعات بالكامل: "
        f"{render.listed(periods, 'ar')}.",
    )


def counted_back(periods: list[str], last: date) -> Pair:
    return (
        f"The dates are counted back from the last day of the sales data, {_day(last)}: "
        f"{render.listed(periods, 'en')}.",
        f"حُسبت التواريخ رجوعًا من آخر يوم في بيانات المبيعات، {render.iso(_day(last))}: "
        f"{render.listed(periods, 'ar')}.",
    )


def period_before(before: str, asked: str) -> Pair:
    return (
        f"{asked} is set beside {before}, because a change needs two periods and the question "
        "names one.",
        f"وُضع {render.iso(asked)} بجانب {render.iso(before)}، لأن التغيّر يحتاج إلى فترتين "
        "والسؤال يذكر واحدة.",
    )


def nothing_ahead(period: str, last: date) -> Pair:
    return (
        f"The sales data ends on {_day(last)}, so it holds nothing for {period}; what follows is "
        "history, not a forecast.",
        f"تنتهي بيانات المبيعات في {render.iso(_day(last))}، لذلك لا تتضمن شيئًا عن "
        f"{render.iso(period)}؛ ما يلي سجل سابق وليس توقعًا.",
    )


def demand_ahead(period: str) -> Pair:
    return (
        f"expected demand and costs for {period}",
        f"الطلب والتكاليف المتوقعة في {render.iso(period)}",
    )


def not_covered(period: str, covered: str, several: bool = False) -> tuple[Pair, Pair]:
    """(the sentence, the missing item) of a period that the data does not hold in full."""

    return (
        (
            f"No complete verified sales are available for {period}, and no other period was used "
            f"in {'their' if several else 'its'} place.",
            f"لا تتوفر مبيعات موثقة كاملة عن {render.iso(period)}، ولم تُستخدم أي فترة أخرى "
            "بدلًا منها.",
        ),
        (
            f"verified sales for {period} (the sales data covers {covered})",
            f"مبيعات موثقة عن {render.iso(period)} (تغطي بيانات المبيعات {render.iso(covered)})",
        ),
    )


_WHY = {
    "quarter": ("a year has four quarters", "للسنة أربعة أرباع"),
    "half": ("a year has two halves", "للسنة نصفان"),
    "month": ("a year has twelve months", "للسنة اثنا عشر شهرًا"),
}


def _why_unreal(date_: Unreal) -> Pair:
    if date_.unit != "day":
        return _WHY[date_.unit]
    if not date_.month:
        return _WHY["month"]
    name = calendar.month_name[date_.month]
    if date_.month == 2 and date_.year:
        name = f"{name} {date_.year}"
    days = calendar.monthrange(date_.year or 2000, date_.month)[1]
    return f"{name} has {days} days", f"عدد أيام {render.iso(name)} هو {days}"


def not_a_date(found: Sequence[Unreal]) -> tuple[Pair, Pair]:
    """(the sentence, the missing item) of dates that no calendar holds."""

    names = [d.name for d in found]
    why = [_why_unreal(d) for d in found]
    en = "; ".join(dict.fromkeys(e for e, _ in why))
    ar = "؛ ".join(dict.fromkeys(a for _, a in why))
    listed, listed_ar = render.listed(names, "en"), render.listed(names, "ar")
    one = len(names) == 1
    return (
        (
            f"{listed} {'does' if one else 'do'} not exist ({en}), so no sales were read and no "
            f"other period was used in {'its' if one else 'their'} place. Which "
            f"{'date or period' if one else 'dates or periods'} did you mean?",
            f"{listed_ar}: لا وجود لذلك في التقويم ({ar})، لذلك لم تُقرأ أي مبيعات ولم تُستخدم أي "
            "فترة أخرى بدلًا من ذلك. ما التاريخ أو الفترة المقصودة؟",
        ),
        (
            f"the real date or period meant by {listed}",
            f"التاريخ أو الفترة الصحيحة المقصودة بـ {listed_ar}",
        ),
    )


NO_SALES: tuple[Pair, Pair] = (
    (
        "No verified sales figures are available to you for this question, so none is stated.",
        "لا تتوفر لك أرقام مبيعات موثقة لهذا السؤال، لذلك لا يُذكر أي رقم.",
    ),
    (
        "verified sales figures that you can open for this question",
        "أرقام مبيعات موثقة يمكنك الاطلاع عليها لهذا السؤال",
    ),
)
NOT_READ: tuple[Pair, Pair] = (
    (
        "The verified sales figures for this question could not be read and checked just now, so "
        "none is stated.",
        "تعذّرت الآن قراءة أرقام المبيعات الموثقة لهذا السؤال والتحقق منها، لذلك لا يُذكر أي رقم.",
    ),
    (
        "verified sales figures for this question (asking again may give them)",
        "أرقام مبيعات موثقة لهذا السؤال (قد تظهر عند إعادة السؤال)",
    ),
)
NOTHING_SOLD: tuple[Pair, Pair] = (
    (
        "The verified sales records hold no matching orders for this, so no figure is stated.",
        "لا تتضمن سجلات المبيعات الموثقة طلبات مطابقة لهذا، لذلك لا يُذكر أي رقم.",
    ),
    ("matching orders in the verified sales records", "طلبات مطابقة في سجلات المبيعات الموثقة"),
)
LINES_MISSING: Pair = (
    "Some orders of this period have no complete product lines, so they are not in the product "
    "figures and the order may change.",
    "بعض طلبات هذه الفترة لا تتضمن تفاصيل منتجات كاملة، لذلك لا تدخل في أرقام المنتجات وقد يتغير "
    "الترتيب.",
)
PLACE_MISSING: Pair = (
    "Some orders of this period record no region, so the figure for one region may be incomplete.",
    "بعض طلبات هذه الفترة لا تسجّل المنطقة، لذلك قد لا يكون رقم منطقة واحدة مكتملًا.",
)


def against_target(actual: Pair, target: Pair, gap: str, reached: str, way: int) -> Pair:
    """``actual`` and ``target``: (period, amount). ``way``: 1 reached, -1 missed, 0 when the
    data does not cover the whole period, so nothing is said about the end of it."""

    en = (
        f"Verified net sales were {actual[1]} in {actual[0]}, {reached} of the approved "
        f"target of {target[1]} for {target[0]}"
    )
    ar = (
        f"بلغ صافي المبيعات الموثّق {render.iso(actual[1])} في {render.iso(actual[0])}، أي "
        f"{render.iso(reached)} من المستهدف المعتمد {render.iso(target[1])} عن "
        f"{render.iso(target[0])}"
    )
    if way == 0:
        return (
            f"{en}. The sales data does not cover all of {target[0]}, so this does not say "
            "whether the target will be met.",
            f"{ar}. لا تغطي بيانات المبيعات كامل {render.iso(target[0])}، لذلك لا يدل هذا على "
            "ما إذا كان المستهدف سيتحقق.",
        )
    if way > 0:
        return (
            f"{en}: the target was met, {gap} above it.",
            f"{ar}: تحقق المستهدف بزيادة {render.iso(gap)}.",
        )
    return (
        f"{en}: the target was missed by {gap}.",
        f"{ar}: لم يتحقق المستهدف بفارق {render.iso(gap)}.",
    )


_TARGET_APART: dict[str | None, Pair] = {
    "rate": (
        "but its document gives it for another length of time or as a rate, and it was not "
        "multiplied or divided",
        "لكن مستنده يذكره لمدة زمنية أخرى أو كمعدل، ولم يُضرب أو يُقسَّم",
    ),
    "part": (
        "but its document may limit it to a part of the company or of the period",
        "لكن مستنده قد يقصره على جزء من الشركة أو من الفترة",
    ),
    "status": (
        "but a document says that it was withdrawn or changed, or that it is not final",
        "لكن أحد المستندات يذكر أنه سُحب أو تغيّر أو أنه ليس نهائيًا",
    ),
    "measure": (
        "but its document describes a measure other than net sales before tax",
        "لكن مستنده يصف مقياسًا آخر غير صافي المبيعات قبل الضريبة",
    ),
    "unclear": (
        "but its document says something about it that may change what it covers",
        "لكن مستنده يذكر عنه ما قد يغيّر ما يغطيه",
    ),
    "unread": (
        "but its document could not be read whole to check what the target covers",
        "لكن تعذّرت قراءة مستنده كاملًا للتحقق مما يغطيه المستهدف",
    ),
    "range": (
        "but its line gives a range, a limit, a tolerance or more than one amount rather than "
        "one amount",
        "لكن سطره يذكر نطاقًا أو حدًا أو هامشًا أو أكثر من مبلغ بدل مبلغ واحد",
    ),
    None: (
        "but the documents give more than one amount for it",
        "لكن المستندات تذكر له أكثر من مبلغ",
    ),
}


def target_apart(why: str | None, period: str) -> Pair:
    """Why a target that was found is not set beside the sales. ``why``: one of
    ``target_scope.Why``, or None when two targets disagree."""

    en, ar = _TARGET_APART[why]
    return (
        f"A sales target for {period} was found, {en}, so actual sales are not compared with a "
        "target.",
        f"عُثر على مستهدف مبيعات عن {render.iso(period)}، {ar}، لذلك لا تُقارن المبيعات الفعلية "
        "بمستهدف.",
    )


CURRENCIES_APART: Pair = (
    "Sales in different currencies are stated separately and never added together.",
    "تُذكر المبيعات بعملات مختلفة كل على حدة ولا تُجمع معًا.",
)
