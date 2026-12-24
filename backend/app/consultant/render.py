"""Decision-critical sentences, written by code in English and Arabic.

Everything that carries the decision (the recommendation headline, which options fit or
exceed the budget and by how much, savings, policy outcomes, what is missing, conflicts and
scenarios) is rendered here from typed values, never by the model and never by
translating model text. The same typed decision therefore reads the same in both
languages: the same status, option, amounts and direction.

Names the employee gave (options, assumption labels) appear in Arabic sentences between
guillemets, ``«Full expansion»``. After the model has translated those names (and nothing
else of these sentences), ``with_names`` swaps them in; if it could not, the English name
stays. Amounts use the same formatting in both languages (``USD 150,000``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING

from app.consultant.calc import Calculation, show

if TYPE_CHECKING:
    from app.consultant.decide import Decision

BUDGET_LABELS = {
    "official": ("the approved budget", "الميزانية المعتمدة"),
    "changed": ("the changed budget", "الميزانية بعد التغيير"),
    "assumption": ("your budget figure", "رقم الميزانية الذي قدّمته"),
    "hypothetical": ("your revised budget", "الميزانية المعدّلة التي افترضتها"),
    "proposed": ("the proposed budget (not approved)", "الميزانية المقترحة (غير المعتمدة)"),
}
_FIXED_AR = dict(BUDGET_LABELS.values())
_NAME = re.compile(r"«([^«»]{1,160})»")


def name(text: str) -> str:
    """An employee-supplied name inside an Arabic sentence."""

    return _FIXED_AR.get(text) or f"«{text}»"


def en(option: str) -> str:
    """An option's name inside an English sentence: quoted, first letter capital."""

    return f"“{option[:1].upper()}{option[1:]}”"


def with_names(arabic: str, names: Mapping[str, str]) -> str:
    """Replace «English name» by its checked Arabic translation, when there is one."""

    return _NAME.sub(lambda m: f"«{names.get(m.group(1), m.group(1))}»", arabic)


def names_in(arabic: str) -> list[str]:
    return [m.group(1) for m in _NAME.finditer(arabic)]


# -- calculations ---------------------------------------------------------------------------


def calc_ar(c: Calculation) -> str:
    """The Arabic label of a calculation, from its kind and inputs (never from its English
    label). Unknown kinds keep the English label, which is shown with the figure."""

    if c.label_ar:
        return c.label_ar
    shown = c.shown()
    ins = c.inputs
    if c.kind == "budget_variance" and len(ins) == 2:
        return f"{name(ins[0].label)} يتجاوز {name(ins[1].label)} بمقدار {shown}"
    if c.kind == "remaining_budget" and len(ins) == 2:
        if c.result == 0:
            return f"{name(ins[0].label)} يستهلك {name(ins[1].label)} بالكامل"
        return f"{name(ins[0].label)} يترك {shown} من {name(ins[1].label)}"
    if c.kind == "savings" and len(ins) == 2:
        return f"{name(ins[0].label)} أقل تكلفة بمقدار {shown} مقارنةً بـ{name(ins[1].label)}"
    if c.kind == "what_if" and ins:
        return f"{name(ins[0].label)} بعد التغيير: {shown}"
    if c.kind == "free_months" and len(ins) == 2:
        free, term = ins
        return (
            f"{free.value.normalize():f} شهر مجاني على عقد مدته {term.value.normalize():f} "
            f"شهرًا يعادل خصمًا بنسبة {shown}"
        )
    if c.kind == "margin":
        return f"هامش الربح: {shown}"
    if c.kind == "break_even":
        return f"نقطة التعادل: {shown} وحدة"
    return c.label


# -- the headline -----------------------------------------------------------------------------


def _join(parts: list[str], lang: str) -> str:
    if lang == "ar":
        return " و".join(parts) if len(parts) <= 2 else "، ".join(parts[:-1]) + " و" + parts[-1]
    if len(parts) <= 2:
        return " and ".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def headline(d: Decision, lang: str) -> str:
    """The recommendation, from the typed decision only."""

    ar = lang == "ar"
    if d.leads:  # a factual answer or an unresolved policy: never "do not commit"
        return " ".join(lead[1 if ar else 0] for lead in d.leads)
    budget = (
        (BUDGET_LABELS[d.budget_kind][1] if ar else BUDGET_LABELS[d.budget_kind][0])
        if d.budget_kind
        else ""
    )
    if d.budget_kind == "assumption":
        budget += " (وليس سجلًا موثقًا)" if ar else " (not a verified record)"
    unknown = list(d.unknown)
    if d.action == "select" and d.preferred:
        if ar:
            text = (
                f"«{d.preferred}» هو الخيار الوحيد المقدَّرة تكلفته الذي يقع ضمن {budget}، "
                "لذلك هو الخيار المفضل"
                + ("، بشرط ما يلي أدناه." if d.status != "recommend" else ".")
            )
            if unknown:
                text += (
                    f" لم يتم التحقق من {_join([f'«{u}»' for u in unknown], lang)} "
                    "مقابل الميزانية لعدم توفر تكلفة قابلة للمقارنة."
                )
            return text
        text = (
            f"{en(d.preferred)}{f' («{d.own}» in your words)' if d.own else ''} is the only costed "
            f"option within {budget}, so it is preferred"
            + (", subject to the conditions below." if d.status != "recommend" else ".")
        )
        if unknown:
            what = _join([en(u) for u in unknown], lang)
            text += f" {what} could not be checked against the budget (no comparable cost)."
        return text
    if d.action == "compare":
        fits = [n for n, _ in d.fits]
        if ar:
            every = "كلاهما" if len(fits) == 2 else "كلها"
            return (
                f"{_join([f'«{n}»' for n in fits], lang)} {every} ضمن {budget}، ولا تبيّن الأدلة "
                "أيها أنسب. قارن بينها وفق النقاط أدناه قبل الاختيار."
            )
        every = "both" if len(fits) == 2 else "all"
        return (
            f"{_join([en(n) for n in fits], lang)} {every} fit {budget}; the evidence does not "
            "show which is better. Compare them on the points below before choosing."
        )
    if d.action == "replan":
        if ar:
            over = "؛ ".join(f"«{n}» يتجاوزها بمقدار {v}" for n, v in d.over)
            text = (
                f"لا يقع أي من الخيارات المقدَّرة تكلفتها ضمن {budget}: {over}. لا تلتزم بأي منها؛ "
                "أعد القرار إلى صاحب صلاحية الميزانية أو أعد تخطيط الخيارات."
            )
            if d.pause:
                text += (
                    f" تجميد الالتزامات الجديدة حتى تتضح تكلفة «{d.pause}» خطوة مؤقتة، "
                    "وليس خيارًا ثبت أنه أفضل."
                )
            return text
        over = "; ".join(f"{en(n)} is over by {v}" for n, v in d.over)
        text = (
            f"None of the costed options fits {budget}: {over}. Do not commit to any of them; "
            "take the decision back to the budget owner or re-plan the options."
        )
        if d.pause:
            text += (
                f" Holding new commitments while the cost of {en(d.pause)} is established is an "
                "interim step, not a choice shown to be better."
            )
        return text
    if d.action == "unbudgeted":
        if d.budget_conflict:
            return (
                "تذكر الأدلة ميزانيات معتمدة مختلفة، لذلك لا يمكن مقارنة الخيارات بحد واحد. "
                "لا تختر بينها حتى تتأكد الميزانية التي تنطبق."
                if ar
                else "The evidence gives different approved budgets, so the costed options "
                "cannot be checked against one limit. Do not choose between them until the "
                "budget that applies is confirmed."
            )
        return (
            "لم يتم العثور على ميزانية معتمدة لمقارنة الخيارات بها. لا تختر بينها حتى يتأكد "
            "حد الإنفاق."
            if ar
            else "No approved budget was found to check the costed options against. Do not "
            "choose between them until the spending limit is confirmed."
        )
    if d.action == "seek_approval":
        return (
            f"تسمح السياسة بذلك فقط بموافقة: {d.policy_who}. الموافقة لا تعني أن الصفقة مربحة، "
            "لذا قرّر بعد معرفة تكلفتها وهامشها."
            if ar
            else f"The policy allows this only with the approval of {d.policy_who}; approval "
            "does not show the deal is profitable, so decide once its cost and margin are known."
        )
    if d.action == "not_permitted":
        return (
            f"لا تسمح السياسة بذلك: {d.policy_who}."
            if ar
            else f"The policy does not permit this: {d.policy_who}."
        )
    if d.action == "investigate":
        return (
            "تُظهر الأرقام الموثقة ما الذي تغيّر وليس سببه. ابحث في الأسباب قبل التصرف بناءً على "
            "هذا الاتجاه."
            if ar
            else "The verified figures show what changed, not why. Investigate the drivers "
            "before acting on the trend."
        )
    if d.action == "gather":
        return (
            "لا تلتزم بعد: الأدلة اللازمة للحكم على هذا القرار ناقصة. وفّر المعلومات الناقصة "
            "المذكورة أدناه."
            if ar
            else "Do not commit yet: the evidence needed to judge this decision is missing. "
            "Provide the missing information listed below."
        )
    return (
        "تدعم الأدلة الحقائق أدناه لكنها لا تكفي للاختيار بين الخيارات؛ قرّر عندما تتوفر "
        "المعلومات الناقصة."
        if ar
        else "The evidence found supports the facts below but not a choice between options; "
        "decide once the missing information is available."
    )


# -- factual answers ---------------------------------------------------------------------------

Pair = tuple[str, str]  # (English, Arabic) of one sentence
SOURCES = {
    "documents": ("the company documents", "مستندات الشركة"),
    "policies": ("the policies", "السياسات"),
    "sales_reports": ("the verified sales reports", "تقارير المبيعات الموثقة"),
    "google_docs": ("your Google Docs", "مستندات Google"),
    "odoo": ("Odoo", "Odoo"),
    "jira": ("Jira", "Jira"),
    "slack": ("Slack", "Slack"),
    "web_search": ("the web search", "البحث على الويب"),
}


def _count_ar(n: int, one: str, two: str, few: str, many: str) -> str:
    if n == 1:
        return one
    if n == 2:
        return two
    return f"{n} {few}" if 3 <= n % 100 <= 10 else f"{n} {many}"


def _days_ar(n: int) -> str:
    return _count_ar(n, "يوم واحد", "يومان", "أيام", "يومًا")


def open_amounts(parts: list[tuple[str, int]], days: int) -> Pair:
    """Open invoice amounts, one per currency and never added together."""

    en = _join([f"{shown} on {n} invoice{'s' if n != 1 else ''}" for shown, n in parts], "en")
    ar = _join(
        [
            f"{shown} على {_count_ar(n, 'فاتورة واحدة', 'فاتورتين', 'فواتير', 'فاتورة')}"
            for shown, n in parts
        ],
        "ar",
    )
    apart = " The currencies are not added together." if len(parts) > 1 else ""
    apart_ar = " لا تُجمع العملات معًا." if len(parts) > 1 else ""
    return (
        f"Still open in Odoo: {en} (posted customer invoices dated in the last {days} days)."
        + apart,
        f"المبالغ المفتوحة في Odoo: {ar} (فواتير العملاء المرحّلة خلال آخر {days} يومًا)." + apart_ar,
    )


def nothing_open(days: int) -> Pair:
    return (
        f"Odoo shows no open amount on posted customer invoices dated in the last {days} days.",
        f"لا يُظهر Odoo أي مبلغ مفتوح على فواتير العملاء المرحّلة خلال آخر {days} يومًا.",
    )


def by_days_overdue(ranked: list[tuple[str, int]], overdue: int) -> Pair:
    en = _join([f"{n} ({d} day{'s' if d != 1 else ''})" for n, d in ranked], "en")
    ar = _join([f"{n} ({_days_ar(d)})" for n, d in ranked], "ar")
    more = overdue > len(ranked)
    return (
        f"Ranked by days overdue, longest first: {en}."
        + (f" {overdue} invoices are overdue in all." if more else ""),
        f"الترتيب حسب أيام التأخير، الأطول أولًا: {ar}."
        + (f" إجمالي الفواتير المتأخرة {overdue}." if more else ""),
    )


def overdue_count(n: int) -> Pair:
    one = n == 1
    return (
        f"{n} customer invoice{'' if one else 's'} in Odoo {'is' if one else 'are'} past the due "
        "date.",
        f"عدد فواتير العملاء المتأخرة عن موعد استحقاقها في Odoo: {n}.",
    )


NOTHING_OVERDUE: Pair = (
    "None of the customer invoices read from Odoo is past its due date.",
    "لا توجد فاتورة عملاء مقروءة من Odoo تجاوزت تاريخ استحقاقها.",
)
ODOO_PART: Pair = (
    "Odoo returned only part of the records, so no total or order is stated.",
    "أعاد Odoo جزءًا فقط من السجلات، لذلك لا يُذكر إجمالي أو ترتيب.",
)
WHAT_NOT_WHY: Pair = (
    "The verified figures show what changed, not why. Investigate the drivers before acting on "
    "the trend.",
    "تُظهر الأرقام الموثقة ما الذي تغيّر وليس سببه. ابحث في الأسباب قبل التصرف بناءً على هذا الاتجاه.",
)
CAUSE_ONLY_IF_STATED: Pair = (
    "What the sources record is quoted below. Treat something as the cause only where a source "
    "states it.",
    "ما تسجّله المصادر مقتبس أدناه. لا تعتبر أمرًا ما سببًا إلا إذا ذكر ذلك أحد المصادر.",
)
QUOTED_BELOW: Pair = (
    "What was found on this is quoted below, word for word; nothing was added up or ranked.",
    "ما وُجد بهذا الشأن مقتبس أدناه حرفيًا؛ لم يُجمع أو يُرتَّب شيء.",
)
NOTHING_FOUND: Pair = (
    "Nothing in the sources read answers this question.",
    "لا يوجد في المصادر التي قُرئت ما يجيب عن هذا السؤال.",
)


def _values(values: list[tuple[str, str]], whole: bool) -> Pair:
    if whole and len(values) == 1:
        ((period, shown),) = values
        return (
            f"{shown} over all available data ({period})",
            f"{shown} على كل البيانات المتاحة ({iso(period)})",
        )
    return (
        _join([f"{shown} in {period}" for period, shown in values], "en"),
        _join([f"{shown} في {period}" for period, shown in values], "ar"),
    )


def iso(text: str) -> str:
    """A name or a figure in Latin letters, kept in its own direction in an Arabic sentence."""

    return f"\u2068{text}\u2069"


def listed(names: list[str], lang: str) -> str:
    return _join([iso(n) for n in names] if lang == "ar" else names, lang)


def net_sales(values: list[tuple[str, str]], part: Pair | None = None, whole: bool = False) -> Pair:
    """``part``: whose sales they are, when not the whole company's."""

    en, ar = _values(values, whole)
    of, of_ar = (f", {part[0]}", f"، {part[1]}") if part else ("", "")
    return (f"Verified net sales{of}: {en}.", f"صافي المبيعات الموثّق{of_ar}: {ar}.")


def orders(values: list[tuple[str, str]], part: Pair | None = None, whole: bool = False) -> Pair:
    en, ar = _values(values, whole)
    of, of_ar = (f", {part[0]}", f"، {part[1]}") if part else ("", "")
    return (f"Verified orders{of}: {en}.", f"عدد الطلبات الموثّق{of_ar}: {ar}.")


# -- the cost of one step ------------------------------------------------------------------------


def _step(label: str) -> tuple[str, str]:
    """A cost by its name; one without a name is the step itself."""

    return (en(label), f"«{label}»") if label else ("This step", "هذه الخطوة")


def over_alone(label: str, budget_kind: str, amount: str, whole: bool) -> Pair:
    """A cost of a single step that is over the budget by itself."""

    limit, limit_ar = BUDGET_LABELS[budget_kind]
    name, name_ar = _step(label)
    return (
        f"{name}{'' if whole else ' alone'} is over {limit} by {amount}. Do not commit to this "
        "step as costed; take it back to the budget owner or re-plan it.",
        f"تكلفة {name_ar}{'' if whole else ' وحدها'} تتجاوز {limit_ar} بمقدار {amount}. لا تلتزم "
        "بهذه الخطوة بتكلفتها الحالية؛ أعدها إلى صاحب صلاحية الميزانية أو أعد تخطيطها.",
    )


def fits_alone(label: str, budget_kind: str, amount: str) -> Pair:
    limit, limit_ar = BUDGET_LABELS[budget_kind]
    name, name_ar = _step(label)
    return (
        f"{name} is within {limit}, with {amount} left. That shows the step is affordable, not "
        "that it is worth doing; weigh the points below.",
        f"تكلفة {name_ar} تقع ضمن {limit_ar}، ويتبقى {amount}. يوضح ذلك أن الخطوة ممكنة ماليًا، "
        "وليس أنها مجدية؛ ادرس النقاط أدناه.",
    )


def parts_of_one(labels: list[str], given: int) -> Pair:
    """Costs given for one step: not options, and not a total. ``labels``: the names of
    those that have one; ``given``: how many there are."""

    if len(labels) < given or not labels:
        return (
            "The amounts given are not shown to be the whole cost of this step, and they were not "
            "added together, so the total cost was not checked against a budget.",
            "لا يتبين أن المبالغ المذكورة هي التكلفة الكاملة لهذه الخطوة، ولم تُجمع معًا، لذلك لم "
            "تُقارن التكلفة الإجمالية بأي ميزانية.",
        )
    names, names_ar = _join([en(n) for n in labels], "en"), _join([f"«{n}»" for n in labels], "ar")
    if given == 1:
        return (
            f"{names} is only one cost of this step, not an option. The total cost is not known, "
            "so it was not checked against a budget.",
            f"{names_ar} تكلفة واحدة فقط من تكاليف هذه الخطوة وليست خيارًا. التكلفة الإجمالية غير "
            "معروفة، لذلك لم تُقارن بأي ميزانية.",
        )
    return (
        f"{names} are costs of this one step, not options. They were not added together, so the "
        "total cost was not checked against a budget.",
        f"{names_ar} تكاليف لهذه الخطوة نفسها وليست خيارات. لم تُجمع معًا، لذلك لم تُقارن التكلفة "
        "الإجمالية بأي ميزانية.",
    )


# -- options whose cost is not known to be complete ----------------------------------------------


def option_fits(option: str, budget_kind: str) -> Pair:
    limit, limit_ar = BUDGET_LABELS[budget_kind]
    return (f"{en(option)} fits {limit}.", f"«{option}» يقع ضمن {limit_ar}.")


def option_over(option: str, budget_kind: str, amount: str) -> Pair:
    limit, limit_ar = BUDGET_LABELS[budget_kind]
    return (
        f"{en(option)} is over {limit} by {amount}.",
        f"«{option}» يتجاوز {limit_ar} بمقدار {amount}.",
    )


def cost_not_complete(options: list[str]) -> Pair:
    names, names_ar = (
        _join([en(o) for o in options], "en"),
        _join([f"«{o}»" for o in options], "ar"),
    )
    one = len(options) == 1
    return (
        f"The complete cost of {names} is not known, so {'it was' if one else 'they were'} not "
        "checked against the budget and no option is preferred. Get the complete cost of each "
        "option before choosing.",
        f"التكلفة الكاملة لـ{names_ar} غير معروفة، لذلك لم تُقارن بالميزانية ولم يُفضَّل أي خيار. "
        "احصل على التكلفة الكاملة لكل خيار قبل الاختيار.",
    )


def as_well(labels: list[str]) -> Pair:
    """What the employee says has to be paid besides, and is not shown to be in any price."""

    names, names_ar = (
        _join([en(n) for n in labels], "en"),
        _join([f"«{n}»" for n in labels], "ar"),
    )
    return (
        f"You say that {names} {'has' if len(labels) == 1 else 'have'} to be paid as well. The "
        "prices given are not shown to include that, and nothing was added up.",
        f"ذكرتَ أنه يجب دفع {names_ar} أيضًا. لا يتبين أن الأسعار المذكورة تشمل ذلك، ولم يُجمع أي "
        "شيء.",
    )


def not_complete(parts: list[str], loose: list[str], *, over: bool) -> Pair:
    """Why an option's cost is not taken as its whole cost. ``parts``: the costs given for
    it; ``loose``: costs that may or may not belong to it."""

    if parts:
        names, names_ar = (
            _join([en(n) for n in parts], "en"),
            _join([f"«{n}»" for n in parts], "ar"),
        )
        why = f"{names} {'is' if len(parts) == 1 else 'are'} not shown to be its complete cost"
        why_ar = f"لا يتبين أن {names_ar} هي تكلفته الكاملة"
    elif loose:
        names, names_ar = (
            _join([en(n) for n in loose], "en"),
            _join([f"«{n}»" for n in loose], "ar"),
        )
        why = (
            f"It is not clear whether {names} {'is' if len(loose) == 1 else 'are'} part of its cost"
        )
        why_ar = f"ليس واضحًا ما إذا كانت {names_ar} جزءًا من تكلفته"
    else:
        why = "It is not clear whether the other amounts given are part of its cost"
        why_ar = "ليس واضحًا ما إذا كانت المبالغ الأخرى المذكورة جزءًا من تكلفته"
    if over:
        return (f"{why}; the rest can only add to it.", f"{why_ar}؛ وأي تكلفة أخرى تزيده فقط.")
    return (
        f"{why}, so it was not checked against the budget. Nothing was added up.",
        f"{why_ar}، لذلك لم تتم مقارنته بالميزانية. لم يُجمع أي شيء.",
    )


# -- figures that contradict each other, and costs that are not options ---------------------------


def _figure(label: str, amount: str) -> Pair:
    """A figure by its name, or alone when it was given none."""

    if not label:
        return amount, amount
    ar = "التكلفة الإجمالية" if label.lower() == "total cost" else f"«{label}»"
    return f"{en(label)} ({amount})", f"{ar} ({amount})"


Shown = tuple[str, str]  # (the name of a figure or "", the amount)


def clash(kind: str, whole: Shown, others: list[Shown]) -> Pair:
    """Why the figures given for one cost cannot all be right. ``kind``: other figures for
    all of it, a part that is more than it, parts that do not all fit in it, a cost that is more
    than it and may be a part ("unsure"), or one that may be another figure for all of it
    ("differ")."""

    total, total_ar = _figure(*whole)
    shown = [_figure(*o) for o in others]
    names, names_ar = _join([s for s, _ in shown], "en"), _join([s for _, s in shown], "ar")
    if kind == "figures":
        return (
            f"Different figures are given for the same complete cost: {total} and {names}.",
            f"ذُكرت أرقام مختلفة للتكلفة الكاملة نفسها: {total_ar} و{names_ar}.",
        )
    if kind == "part":
        return (
            f"{names} {'is' if len(others) == 1 else 'are each'} more than {total}, which should "
            "cover the whole cost.",
            f"{names_ar} أكبر من {total_ar} التي يُفترض أن تغطي التكلفة كلها.",
        )
    if kind == "unsure":
        it, are = ("it is", "is") if len(others) == 1 else ("they are", "are each")
        return (
            f"{names} {are} more than {total}: if {it} for the same cost, the figures contradict "
            "each other.",
            f"{names_ar} أكبر من {total_ar}: إذا كانت تخص التكلفة نفسها فالأرقام تتعارض مع بعضها.",
        )
    if kind == "differ":
        one = len(others) == 1
        return (
            f"{names} {'is' if one else 'are'} not the same amount as {total}: if "
            f"{'it is' if one else 'they are'} for the same cost, the figures contradict each "
            "other.",
            f"{names_ar} لا تساوي {total_ar}: إذا كانت تخص التكلفة نفسها فالأرقام تتعارض مع بعضها.",
        )
    return (
        f"{names} cannot all be part of {total}.",
        f"لا يمكن أن تكون {names_ar} كلها جزءًا من {total_ar}.",
    )


def disputed(option: str | None, *, sure: bool = True) -> Pair:
    """What contradictory figures leave open for an option, or for a single step. ``sure``:
    they are known to be about the same cost."""

    if option is None and not sure:
        return (
            "So the cost of this step is not established and it is not shown to fit a budget. Say "
            "what each figure is for.",
            "لذلك لم تثبت تكلفة هذه الخطوة ولا يتبين أنها تقع ضمن أي ميزانية. وضّح ما يخصه كل رقم.",
        )
    if option is None:
        return (
            "These figures contradict each other, so the cost of this step is not established and "
            "it is not shown to fit a budget. Confirm which figure is right.",
            "هذه الأرقام تتعارض مع بعضها، لذلك لم تثبت تكلفة هذه الخطوة ولا يتبين أنها تقع ضمن أي "
            "ميزانية. تأكد من الرقم الصحيح.",
        )
    if not sure:
        return (
            f"So the cost of {en(option)} is not established and no option is preferred. Say what "
            "each figure is for before choosing.",
            f"لذلك لم تثبت تكلفة «{option}» ولم يُفضَّل أي خيار. وضّح ما يخصه كل رقم قبل الاختيار.",
        )
    return (
        f"These figures contradict each other, so the cost of {en(option)} is not established and "
        "no option is preferred. Confirm which figure is right before choosing.",
        f"هذه الأرقام تتعارض مع بعضها، لذلك لم تثبت تكلفة «{option}» ولم يُفضَّل أي خيار. تأكد من "
        "الرقم الصحيح قبل الاختيار.",
    )


def over_lowest(budget_kind: str, amount: str) -> Pair:
    limit, limit_ar = BUDGET_LABELS[budget_kind]
    return (
        f"Even on the lowest figure given, this step is over {limit} by {amount}. Do not commit "
        "to it as costed; take it back to the budget owner or re-plan it.",
        f"حتى بأقل رقم مذكور، تتجاوز هذه الخطوة {limit_ar} بمقدار {amount}. لا تلتزم بها بتكلفتها "
        "الحالية؛ أعدها إلى صاحب صلاحية الميزانية أو أعد تخطيطها.",
    )


def part_over(label: str, budget_kind: str, amount: str) -> Pair:
    limit, limit_ar = BUDGET_LABELS[budget_kind]
    return (
        f"{en(label)} alone is over {limit} by {amount}.",
        f"تكلفة «{label}» وحدها تتجاوز {limit_ar} بمقدار {amount}.",
    )


def changed_part(part: str) -> Pair:
    return (
        f"Its total was given before the change to {en(part)}, so its complete cost after the "
        "change is not known.",
        f"ذُكرت تكلفته الإجمالية قبل التغيير في «{part}»، لذلك تكلفته الكاملة بعد التغيير غير "
        "معروفة.",
    )


def not_options(labels: list[str]) -> Pair:
    """Costs given for a choice whose options are not named: nothing is compared."""

    if len(labels) < 2:
        return (
            "It is not clear what the options to choose between are, so nothing was compared and "
            "nothing is preferred. Name the options and give the complete cost of each.",
            "ليس واضحًا ما الخيارات المطلوب الاختيار بينها، لذلك لم تُجرَ أي مقارنة ولم يُفضَّل شيء. "
            "اذكر الخيارات والتكلفة الكاملة لكل منها.",
        )
    names, names_ar = _join([en(n) for n in labels], "en"), _join([f"«{n}»" for n in labels], "ar")
    return (
        f"It is not clear that {names} are the options to choose between: they can all be costs "
        "of the same one. They were not compared or added together, and none is preferred. Say "
        "whether they are alternatives, of which you need only one, or costs of one decision.",
        f"ليس واضحًا أن {names_ar} هي الخيارات المطلوب الاختيار بينها: قد تكون كلها تكاليف لخيار "
        "واحد. لم تُقارن ولم تُجمع معًا، ولم يُفضَّل أي منها. وضّح هل هي بدائل تحتاج إلى واحد منها "
        "فقط، أم تكاليف لقرار واحد.",
    )


def only_one_or_all(names: list[str]) -> Pair:
    """Options that the employee names and says something of that may mean that taking one of them
    does not leave the others out: how many are needed is asked, and nothing is compared."""

    shown, shown_ar = _join([en(n) for n in names], "en"), _join([f"«{n}»" for n in names], "ar")
    return (
        f"What you say of {shown} leaves open whether you need only one of them. They were not "
        "compared or added together, and none is preferred. Say whether only one of them is "
        "needed, or whether you need or have already committed to more than one.",
        f"ما ذكرتَه عن {shown_ar} لا يوضح هل تحتاج إلى واحد منها فقط. لم تُقارن ولم تُجمع معًا، "
        "ولم يُفضَّل أي منها. وضّح هل المطلوب واحد منها فقط، أم أنك تحتاج إلى أكثر من واحد أو "
        "ملتزم به بالفعل.",
    )


def already_owed(names: list[str], owed: list[str]) -> Pair:
    """Something may already be signed, owed or paid for, for the options in ``owed`` or for none
    that is named: taking another one may not end it, so what it still costs is asked."""

    shown, shown_ar = _join([en(n) for n in names], "en"), _join([f"«{n}»" for n in names], "ar")
    on = f" about {_join([en(n) for n in owed], 'en')}" if owed else ""
    on_ar = f" عن {_join([f'«{n}»' for n in owed], 'ar')}" if owed else ""
    return (
        f"What you say{on} may be an existing commitment, and choosing another option may not end "
        "it: it is not clear whether it can be cancelled, or what would still have to be paid. "
        f"{shown} were not compared or added together, and none is preferred. Say whether it can "
        "be cancelled, and what would still be owed.",
        f"ما ذكرتَه{on_ar} قد يكون التزامًا قائمًا لا ينتهي باختيار خيار آخر: ليس واضحًا هل يمكن "
        f"إلغاؤه أو ما الذي سيبقى مستحق الدفع. لم تُقارن {shown_ar} ولم تُجمع معًا، ولم يُفضَّل أي "
        "منها. وضّح هل يمكن إلغاؤه، وما الذي سيبقى مستحقًا.",
    )


def needed_together(labels: list[str]) -> Pair:
    """Costs that the employee says are all needed, or are parts of one plan."""

    names, names_ar = _join([en(n) for n in labels], "en"), _join([f"«{n}»" for n in labels], "ar")
    return (
        f"You say that {names} are needed together, or are parts or versions of one plan, so they "
        "are not alternatives: they were not compared or added together, and none is preferred. "
        "Name the options to choose between and give the complete cost of each.",
        f"ذكرتَ أن {names_ar} مطلوبة معًا، أو أنها أجزاء أو نسخ من خطة واحدة، لذلك فهي ليست "
        "بدائل: لم تُقارن ولم تُجمع معًا، ولم يُفضَّل أي منها. اذكر الخيارات المطلوب الاختيار بينها "
        "والتكلفة الكاملة لكل منها.",
    )


def owner_unsure(amounts: list[str]) -> Pair:
    """Amounts that the employee's own words and their English reading give to different options.
    Only the amounts are said: the names beside them are what is in doubt."""

    shown, shown_ar = _join(amounts, "en"), _join(amounts, "ar")
    return (
        f"It is not certain which option {shown} {'is' if len(amounts) == 1 else 'are'} for: your "
        "words and their English reading do not match. Nothing was compared and no option is "
        "preferred. Give each option with its complete cost.",
        f"ليس مؤكدًا أي خيار يخصه {shown_ar}: كلماتك وقراءتها بالإنجليزية غير متطابقتين. لم تُجرَ أي "
        "مقارنة ولم يُفضَّل أي خيار. اذكر كل خيار مع تكلفته الكاملة.",
    )


def read_as_options(labels: list[str]) -> Pair:
    """What was assumed when only the names of the costs show that they compete."""

    names, names_ar = _join([en(n) for n in labels], "en"), _join([f"«{n}»" for n in labels], "ar")
    return (
        f"{names} were read as alternatives because each is named as one. If they are needed "
        "together, this comparison does not hold.",
        f"قُرئت {names_ar} على أنها بدائل لأن اسم كل منها يدل على ذلك. إذا كانت مطلوبة معًا فلا تصح "
        "هذه المقارنة.",
    )


def not_about_this(labels: list[str], *, sure: bool) -> Pair:
    """Costs that name something else than what is asked about. ``sure``: they certainly do."""

    names, names_ar = _join([en(n) for n in labels], "en"), _join([f"«{n}»" for n in labels], "ar")
    are, was = ("is", "it was") if len(labels) == 1 else ("are", "they were")
    if sure:
        return (
            f"{names} {are} for something other than what you asked about, so {was} not used.",
            f"{names_ar} تخص شيئًا غير ما سألت عنه، لذلك لم تُستخدم.",
        )
    return (
        f"It is not clear that {names} {are} for what you asked about, so {was} not used.",
        f"ليس واضحًا أن {names_ar} تخص ما سألت عنه، لذلك لم تُستخدم.",
    )


def step_not_priced() -> Pair:
    return (
        "The cost of this step is not known, so it was not checked against a budget.",
        "تكلفة هذه الخطوة غير معروفة، لذلك لم تُقارن بأي ميزانية.",
    )


def document_differs(option: str, yours: str, label: str, theirs: str) -> Pair:
    return (
        f"You gave {yours} for {en(option)}; the connected document gives {theirs} ({en(label)}). "
        "Your figure is used.",
        f"ذكرتَ {yours} لـ«{option}»، بينما تذكر الوثيقة المتصلة {theirs} («{label}»). استُخدم رقمك.",
    )


def no_limit(conflict: bool) -> Pair:
    if conflict:
        return (
            "The evidence gives different approved budgets; confirm which one applies before "
            "committing.",
            "تذكر الأدلة ميزانيات معتمدة مختلفة؛ تأكد من الميزانية التي تنطبق قبل الالتزام.",
        )
    return (
        "No approved budget was found; do not commit until the spending limit is confirmed.",
        "لم يُعثر على ميزانية معتمدة؛ لا تلتزم حتى يتأكد حد الإنفاق.",
    )


def net_sales_change(
    first: Pair, second: Pair, difference: str, change: str, way: str, part: Pair | None = None
) -> Pair:
    """``first`` and ``second``: (period, amount shown). ``way``: up, down or flat. ``change``:
    the percentage, or nothing when the first amount is zero and none is defined."""

    pct, pct_ar = (f" ({change})", f" ({iso(change)})") if change else ("", "")
    en = {
        "up": f"rose by {difference}{pct}",
        "down": f"fell by {difference}{pct}",
        "flat": "did not change",
    }[way]
    ar = {
        "up": f"ارتفع بمقدار {iso(difference)}{pct_ar}",
        "down": f"انخفض بمقدار {iso(difference)}{pct_ar}",
        "flat": "لم يتغير",
    }[way]
    of, of_ar = (f", {part[0]},", f"، {part[1]}،") if part else ("", "")
    base, base_ar = "", ""
    if way != "flat" and not change:
        base = " No percentage is given: the first amount is zero."
        base_ar = " لا تُذكر نسبة: المبلغ الأول صفر."
    return (
        f"Net sales{of} {en}, from {first[1]} in {first[0]} to {second[1]} in {second[0]}.{base}",
        f"صافي المبيعات{of_ar} {ar}، من {first[1]} في {first[0]} إلى {second[1]} في {second[0]}."
        f"{base_ar}",
    )


def jira_state(open_: int, late: int, partial: bool, narrowed: bool = False) -> Pair:
    """``narrowed``: only the issues that mention the subject of the question are counted."""

    seen, seen_ar = ("At least ", "على الأقل ") if partial else ("", "")
    s = "" if open_ == 1 else "s"
    verb = "is" if late == 1 else "are"
    if narrowed:
        return (
            f"Jira: {seen}{open_} open issue{s} {'mentions' if open_ == 1 else 'mention'} what you "
            f"asked about; {late} {verb} past the due date.",
            f"Jira: {seen_ar}{_count_ar(open_, 'مهمة مفتوحة واحدة', 'مهمتان مفتوحتان', 'مهام مفتوحة', 'مهمة مفتوحة')}"  # noqa: E501
            f" تذكر ما سألت عنه؛ المتأخر منها عن موعد الاستحقاق: {late}.",
        )
    return (
        f"Jira: {seen}{open_} open issue{s} in the projects you can see; {late} {verb} past "
        "the due date.",
        f"Jira: {seen_ar}{_count_ar(open_, 'مهمة مفتوحة واحدة', 'مهمتان مفتوحتان', 'مهام مفتوحة', 'مهمة مفتوحة')}"  # noqa: E501
        f" في المشاريع التي يمكنك رؤيتها؛ المتأخر منها عن موعد الاستحقاق: {late}.",
    )


def slack_read(n: int, narrowed: bool = False) -> Pair:
    if narrowed:
        return (
            f"Slack: {n} message{'s' if n != 1 else ''} from the last 7 days "
            f"{'mention' if n != 1 else 'mentions'} what you asked about; see the evidence. They "
            "are conversation, not decisions or approvals.",
            f"Slack: {_count_ar(n, 'رسالة واحدة', 'رسالتان', 'رسائل', 'رسالة')} من آخر 7 أيام تذكر "
            "ما سألت عنه، وهي مدرجة ضمن الأدلة. هذه محادثات وليست قرارات أو موافقات.",
        )
    return (
        f"Slack: {n} message{'s' if n != 1 else ''} from the last 7 days "
        f"{'were' if n != 1 else 'was'} read and {'are' if n != 1 else 'is'} listed in the "
        "evidence. They are conversation, not decisions or approvals.",
        f"Slack: قُرئت {_count_ar(n, 'رسالة واحدة', 'رسالتان', 'رسائل', 'رسالة')} من آخر 7 أيام "
        "وهي مدرجة ضمن الأدلة. هذه محادثات وليست قرارات أو موافقات.",
    )


def docs_read(n: int) -> Pair:
    return (
        f"Google Docs: {n} passage{'s' if n != 1 else ''} read, listed in the evidence.",
        f"Google Docs: قُرئ {_count_ar(n, 'مقطع واحد', 'مقطعان', 'مقاطع', 'مقطعًا')}، "
        "وهي مدرجة ضمن الأدلة.",
    )


def unavailable(source: str) -> Pair:
    """Never says why (off, denied, disconnected or busy): that is access-sensitive."""

    en_, ar_ = SOURCES[source]
    return (
        f"{en_[:1].upper()}{en_[1:]} could not be read for this question, so nothing from "
        "there is reported.",
        f"تعذّرت قراءة {ar_} لهذا السؤال، لذلك لا يُذكر شيء من هناك.",
    )


def not_selected(source: str) -> Pair:
    en_, ar_ = SOURCES[source]
    return (
        f"The question names {en_}, which is not among the sources selected for it, so it was "
        "not read.",
        f"يذكر السؤال {ar_}، وهو غير مختار ضمن مصادر هذا السؤال، لذلك لم يُقرأ.",
    )


def no_match(source: str) -> Pair:
    en_, ar_ = SOURCES[source]
    return (f"No match for this was found in {en_}.", f"لم يُعثر على ما يطابق هذا في {ar_}.")


GAPS: dict[str, tuple[Pair, Pair]] = {
    # key: (the sentence, the missing item)
    "grouped_sales": (
        (
            "This brief cannot rank customers, products or regions by sales in the way this was "
            "asked, so no order is given.",
            "لا يستطيع هذا الموجز ترتيب العملاء أو المنتجات أو المناطق حسب المبيعات بالطريقة "
            "المطلوبة، لذلك لا يُذكر ترتيب.",
        ),
        (
            "a verified sales ranking of one thing (customers, products, regions, countries or "
            "months) over named dates",
            "ترتيب موثّق للمبيعات لشيء واحد (العملاء أو المنتجات أو المناطق أو الدول أو الأشهر) "
            "عن تواريخ محددة",
        ),
    ),
    "register_receivables": (
        (
            "No verified figure for the amounts outstanding in the company's own sales records is "
            "available to you for this question.",
            "لا يتوفر لك رقم موثّق للمبالغ غير المسددة في سجلات مبيعات الشركة لهذا السؤال.",
        ),
        (
            "the amounts outstanding in the company's own sales records",
            "المبالغ غير المسددة في سجلات مبيعات الشركة",
        ),
    ),
    "share": (
        (
            "The percentage you asked for is not calculated in decision briefs yet.",
            "النسبة التي طلبتها لا تُحسب في موجز القرار بعد.",
        ),
        (
            "the percentage asked for (not calculated in decision briefs yet)",
            "النسبة المطلوبة (لا تُحسب في موجز القرار بعد)",
        ),
    ),
    "settled": (
        (
            "The invoiced and settled totals are not calculated in decision briefs yet; an open "
            "amount is neither revenue nor money received.",
            "إجمالي المبالغ المفوترة والمسددة لا يُحسب في موجز القرار بعد؛ المبلغ المفتوح ليس "
            "إيرادًا ولا نقدًا محصّلًا.",
        ),
        (
            "the invoiced and settled totals (not calculated in decision briefs yet)",
            "إجمالي المبالغ المفوترة والمسددة (لا يُحسب في موجز القرار بعد)",
        ),
    ),
    "overdue_amount": (
        (
            "The overdue part on its own is not added up in decision briefs yet; the open amount "
            "includes invoices that are not due.",
            "لا يُجمع الجزء المتأخر وحده في موجز القرار بعد؛ المبلغ المفتوح يشمل فواتير لم يحن "
            "موعد استحقاقها.",
        ),
        (
            "the overdue amount on its own (not calculated in decision briefs yet)",
            "المبلغ المتأخر وحده (لا يُحسب في موجز القرار بعد)",
        ),
    ),
    "odoo_orders": (
        (
            "Sales orders in Odoo are not counted, added up or ranked in decision briefs yet.",
            "أوامر البيع في Odoo لا تُعد ولا تُجمع ولا تُرتَّب في موجز القرار بعد.",
        ),
        (
            "a verified figure for the Odoo sales orders (not calculated in decision briefs yet)",
            "رقم موثّق لأوامر البيع في Odoo (لا يُحسب في موجز القرار بعد)",
        ),
    ),
    "odoo_other": (
        (
            "From Odoo, only the open customer invoices are added up in decision briefs, so the "
            "figure you asked for is not given.",
            "من Odoo، لا تُجمع في موجز القرار إلا فواتير العملاء المفتوحة، لذلك لا يُذكر الرقم الذي "
            "طلبته.",
        ),
        (
            "the figure you asked for from Odoo (not calculated in decision briefs yet)",
            "الرقم المطلوب من Odoo (لا يُحسب في موجز القرار بعد)",
        ),
    ),
    "owed_ranking": (
        (
            "Invoices and customers are not ranked by the amount owed in decision briefs yet, so "
            "no order by amount is given.",
            "لا تُرتَّب الفواتير أو العملاء حسب المبلغ المستحق في موجز القرار بعد، لذلك لا يُذكر "
            "ترتيب حسب المبلغ.",
        ),
        (
            "an order of the open invoices or customers by the amount owed (not calculated in "
            "decision briefs yet)",
            "ترتيب الفواتير المفتوحة أو العملاء حسب المبلغ المستحق (لا يُحسب في موجز القرار بعد)",
        ),
    ),
    "owed_age": (
        (
            "This counts the days past the due date; the order by invoice date is not worked out "
            "in decision briefs yet.",
            "يحسب هذا الأيام بعد تاريخ الاستحقاق؛ الترتيب حسب تاريخ الفاتورة لا يُحسب في موجز "
            "القرار بعد.",
        ),
        (
            "the order of the invoices by invoice date (not calculated in decision briefs yet)",
            "ترتيب الفواتير حسب تاريخ إصدارها (لا يُحسب في موجز القرار بعد)",
        ),
    ),
    "owed_customers": (
        (
            "The invoices read from Odoo do not name the customer, so this is an order of "
            "invoices, not of customers.",
            "لا تذكر الفواتير المقروءة من Odoo اسم العميل، لذلك فهذا ترتيب للفواتير وليس للعملاء.",
        ),
        (
            "an order of the customers (the invoices read from Odoo do not name them)",
            "ترتيب العملاء (لا تذكر الفواتير المقروءة من Odoo أسماءهم)",
        ),
    ),
    "owed_scope": (
        (
            "The open amounts read from Odoo cover every customer together, so the part you asked "
            "for (one customer, a period or a limit) is not given.",
            "المبالغ المفتوحة المقروءة من Odoo تشمل جميع العملاء معًا، لذلك لا يُذكر الجزء الذي "
            "سألت عنه (عميل واحد أو فترة أو حد معين).",
        ),
        (
            "the open amount for the customer, period or limit asked about (not calculated in "
            "decision briefs yet)",
            "المبلغ المفتوح للعميل أو الفترة أو الحد المطلوب (لا يُحسب في موجز القرار بعد)",
        ),
    ),
    "two_periods": (
        (
            "A change needs two periods to compare and the question does not name them, so no "
            "order of growth is given.",
            "يحتاج التغيّر إلى فترتين للمقارنة ولا يذكرهما السؤال، لذلك لا يُذكر ترتيب للنمو.",
        ),
        (
            "the two periods to compare (for example two quarters, each with its year)",
            "الفترتان المطلوب مقارنتهما (مثل ربعين مع سنة كل منهما)",
        ),
    ),
    "sales_scope": (
        (
            "The question limits the sales in a way that the verified sales records cannot "
            "confirm, so the part or the measure you asked for is not given, and the company's "
            "whole net sales are not used in its place.",
            "يحدد السؤال المبيعات بطريقة لا تستطيع سجلات المبيعات الموثقة تأكيدها، لذلك لا يُذكر "
            "الجزء أو المقياس الذي سألت عنه، ولم يُستخدم إجمالي صافي مبيعات الشركة بدلًا منه.",
        ),
        (
            "verified sales for the part or the measure asked about (the records hold customers, "
            "products, regions and countries by name)",
            "مبيعات موثقة للجزء أو المقياس المطلوب (تتضمن السجلات العملاء والمنتجات والمناطق "
            "والدول بأسمائها)",
        ),
    ),
    "issues_scope": (
        (
            "Only the open issues that Jira returned are counted in decision briefs, so the count "
            "you asked for is not given.",
            "لا تُعد في موجز القرار إلا المشكلات المفتوحة التي أعادها Jira، لذلك لا يُذكر العدد "
            "الذي طلبته.",
        ),
        (
            "the count of the Jira issues asked about (not calculated in decision briefs yet)",
            "عدد مشكلات Jira المطلوبة (لا يُحسب في موجز القرار بعد)",
        ),
    ),
    "ranking": (
        (
            "The order you asked for is not worked out in decision briefs yet, so nothing is "
            "ranked.",
            "الترتيب الذي طلبته لا يُحسب في موجز القرار بعد، لذلك لم يُرتَّب شيء.",
        ),
        (
            "a verified order by what you asked for (not calculated in decision briefs yet)",
            "ترتيب موثّق حسب ما طلبته (لا يُحسب في موجز القرار بعد)",
        ),
    ),
    "target": (
        (
            "No approved sales target for the same period and currency was found in what you can "
            "open, so actual sales are not compared with a target.",
            "لم يُعثر فيما يمكنك الاطلاع عليه على مستهدف مبيعات معتمد لنفس الفترة والعملة، لذلك لا "
            "تُقارن المبيعات الفعلية بمستهدف.",
        ),
        (
            "an approved sales target for the period and the comparable actual sales",
            "مستهدف مبيعات معتمد للفترة والمبيعات الفعلية المقابلة له",
        ),
    ),
    "periods": (
        (
            "The sales for the dates you named could not be read as asked, and no other period "
            "was used in their place.",
            "تعذّرت قراءة مبيعات التواريخ التي ذكرتها كما طُلبت، ولم تُستخدم أي فترة أخرى بدلًا منها.",
        ),
        (
            "verified sales for exactly the dates asked (each month or quarter with its year)",
            "مبيعات موثقة للتواريخ المطلوبة تحديدًا (كل شهر أو ربع مع سنته)",
        ),
    ),
}


# What no sales or Odoo record here holds (``asked.MEASURES``).
_MEASURES: dict[str, Pair] = {
    "budget_figure": ("the budget you asked about", "الميزانية التي سألت عنها"),
    "profit": ("the profit or margin you asked about", "الربح أو الهامش الذي سألت عنه"),
    "spending": (
        "the amount spent, or the cost, that you asked about",
        "المبلغ المنفق أو التكلفة التي سألت عنها",
    ),
    "payables": (
        "what the company owes to others (suppliers, lenders or staff)",
        "ما على الشركة لغيرها (الموردين أو المقرضين أو الموظفين)",
    ),
    "people": ("the number of people you asked about", "عدد الأشخاص الذي سألت عنه"),
    "cash": ("the cash or bank balance you asked about", "الرصيد النقدي أو البنكي الذي سألت عنه"),
    "average": ("the average you asked for", "المتوسط الذي طلبته"),
    "no_figure": ("the figure you asked for", "الرقم الذي طلبته"),
}
GAPS.update(
    {
        key: (
            (
                f"No verified figure was found for {en}. Other records are not used in its place.",
                f"لم يُعثر على رقم موثّق بشأن {ar}، ولم تُستخدم سجلات أخرى بدلًا منه.",
            ),
            (f"a verified record of {en}", f"سجل موثّق بشأن {ar}"),
        )
        for key, (en, ar) in _MEASURES.items()
    }
)


def stated(measure: str) -> Pair:
    """A measure that a passage found does give, beside figures from other records."""

    en_, ar_ = _MEASURES[measure]
    return (
        f"{en_[:1].upper()}{en_[1:]} is quoted below, word for word.",
        f"{ar_}: مقتبس أدناه حرفيًا.",
    )


def start_with(record: str, days: int) -> Pair:
    return (
        f"Start with invoice {record}, the longest overdue ({days} day{'s' if days != 1 else ''}); "
        "confirm the open amount and the contact in Odoo first.",
        f"ابدأ بالفاتورة {record}، الأطول تأخيرًا ({_days_ar(days)})؛ تأكد أولًا من المبلغ المفتوح "
        "وجهة الاتصال في Odoo.",
    )


def policy_lead(found: bool) -> Pair:
    """A policy question with no fixed yes or no: unresolved, and who settles it."""

    if found:
        return (
            "Unresolved: the policy text found is quoted below, but no fixed rule reads a yes or "
            "no from it. Confirm how it applies with the policy owner.",
            "غير محسوم: نص السياسة الذي وُجد مقتبس أدناه، لكن لا توجد قاعدة ثابتة تستخرج منه "
            "إجابة بنعم أو لا. تأكد من كيفية تطبيقه مع مالك السياسة.",
        )
    return (
        "Unresolved: no applicable policy was found in the sources read, so this is neither "
        "allowed nor refused here. Ask the policy owner.",
        "غير محسوم: لم يُعثر على سياسة تنطبق في المصادر التي قُرئت، لذلك لا يُعد ذلك مسموحًا ولا "
        "مرفوضًا هنا. اسأل مالك السياسة.",
    )


# -- rule statements ---------------------------------------------------------------------------


def missing(key: str, **p: str) -> tuple[str, str]:
    """(English, Arabic) of one item of missing information."""

    n = p.get("name", "")
    of, of_ar = (f"“{n}”", name(n)) if n else ("this decision", "هذا القرار")
    table = {
        "cost_unsure": (
            f"confirmation of the cost of {of}, and what each of these figures is for: "
            f"{p.get('figures', '')}",
            f"تأكيد تكلفة {of_ar} وما يخصه كل رقم من هذه الأرقام: {p.get('figures', '')}",
        ),
        "cost_conflict": (
            f"confirmation of the cost of {of} (figures that contradict each other were given: "
            f"{p.get('figures', '')})",
            f"تأكيد تكلفة {of_ar} (ذُكرت أرقام متعارضة: {p.get('figures', '')})",
        ),
        "purpose": (
            f"what each of these figures is for: {p.get('figures', '')}; and the cost of what you "
            "asked about",
            f"ما يخصه كل رقم من هذه الأرقام: {p.get('figures', '')}، وتكلفة ما سألت عنه",
        ),
        "owner": (
            f"which option each of these figures is for: {p.get('figures', '')}",
            f"الخيار الذي يخصه كل رقم من هذه الأرقام: {p.get('figures', '')}",
        ),
        "budget": (
            "the approved budget or another spending limit",
            "الميزانية المعتمدة أو أي حد آخر للإنفاق",
        ),
        "which_budget": (
            "which approved budget applies (the documents give different figures)",
            "أي ميزانية معتمدة تنطبق (الوثائق تذكر أرقامًا مختلفة)",
        ),
        "option_cost": (f"the cost (or saving) of “{n}”", f"تكلفة {name(n)} (أو ما توفره)"),
        "as_well": (
            f"confirmation that the prices given already include {p.get('figures', '')}, or the "
            "complete cost with everything that has to be paid",
            f"تأكيد أن الأسعار المذكورة تشمل {p.get('figures', '')}، أو التكلفة الكاملة مع كل ما "
            "يجب دفعه",
        ),
        "whole_cost": (
            f"the complete cost of “{n}” (the amounts given are not shown to cover all of it)",
            f"التكلفة الكاملة لـ{name(n)} (لا يتبين أن المبالغ المذكورة تغطيها كلها)",
        ),
        "options": (
            "the options being considered and the cost of each",
            "الخيارات المطروحة وتكلفة كل منها",
        ),
        "only_one": (
            "whether only one of the options being considered is needed, or more than one",
            "هل المطلوب واحد فقط من الخيارات المطروحة أم أكثر من واحد",
        ),
        "commitment": (
            "whether the existing commitment can be cancelled, and what would still be owed",
            "هل يمكن إلغاء الالتزام القائم، وما الذي سيبقى مستحقًا",
        ),
        "step_cost": (
            "the expected cost of this decision",
            "التكلفة المتوقعة لهذا القرار",
        ),
        "total_cost": (
            "the total cost of this decision (the amounts given were not added together)",
            "التكلفة الإجمالية لهذا القرار (لم تُجمع المبالغ المذكورة معًا)",
        ),
        "option_evidence": (f"evidence about “{n}”", f"أدلة بشأن {name(n)}"),
        "evidence": ("evidence about this question", "أدلة بشأن هذا السؤال"),
        "policy_reading": (
            "how the policy found applies to this request",
            "كيفية تطبيق السياسة التي وُجدت على هذا الطلب",
        ),
        "policy": (
            "the company policy that applies to this decision",
            "سياسة الشركة التي تنطبق على هذا القرار",
        ),
        "tier": ("a policy tier that covers this discount", "شريحة في السياسة تغطي هذا الخصم"),
        "margin": (
            "the deal's cost and margin, to judge whether the discount is profitable",
            "تكلفة الصفقة وهامشها، للحكم على ما إذا كان الخصم مربحًا",
        ),
        "sales": (
            "verified sales figures for the periods you named",
            "أرقام مبيعات موثقة للفترات التي ذكرتها",
        ),
        "expected revenue": ("expected revenue", "الإيرادات المتوقعة"),
        "total costs": ("total costs", "إجمالي التكاليف"),
        "market demand": ("market demand", "الطلب في السوق"),
        "available budget": ("available budget", "الميزانية المتاحة"),
        "benefit": (
            "the expected revenue or benefit of each option",
            "الإيرادات أو الفائدة المتوقعة من كل خيار",
        ),
        "causes": (
            "the causes of the change (the sales data records what happened, not why)",
            "أسباب التغيّر (بيانات المبيعات تسجّل ما حدث وليس سببه)",
        ),
        "change_target": (
            f"which costs the {n}% change applies to",
            f"التكاليف التي ينطبق عليها التغيير بنسبة {n}%",
        ),
        "current performance measures": ("current performance measures", "مؤشرات الأداء الحالية"),
        "known risks or issues": ("known risks or issues", "المخاطر أو المشكلات المعروفة"),
    }
    return table[key]


def over_counter(option: str, budget_kind: str, amount: str) -> tuple[str, str]:
    label, ar = BUDGET_LABELS[budget_kind]
    return (
        f"{en(option)} fits {label} only if that limit rises by {amount}.",
        f"لا يقع «{option}» ضمن {ar} إلا إذا زاد هذا الحد بمقدار {amount}.",
    )


def headroom(option: str, budget_kind: str, amount: str) -> tuple[str, str]:
    label, ar = BUDGET_LABELS[budget_kind]
    return (
        f"The cost of {en(option)} rises by more than {amount} (the headroom left in {label}).",
        f"ارتفاع تكلفة «{option}» بأكثر من {amount} (المتبقي من {ar}).",
    )


def your_figure(label: str, shown: str, about: str = "asked") -> tuple[str, str]:
    """``about``: whose cost it is (``subjects``), as only those asked about are used."""

    more, more_ar = {
        "asked": ("", ""),
        "other": (
            " It is for something other than what you asked about, so it was not used.",
            " وهو يخص شيئًا غير ما سألت عنه، لذلك لم يُستخدم.",
        ),
        "needed": (
            " You say that it has to be paid as well, so it was not compared with anything or "
            "added to anything.",
            " وذكرتَ أنه يجب دفعه أيضًا، لذلك لم يُقارن بشيء ولم يُضف إلى شيء.",
        ),
        "inside": (
            " You say that it is included in the price given, so it was not added to it.",
            " وذكرتَ أنه مشمول في السعر المذكور، لذلك لم يُضف إليه.",
        ),
        "unsure": (
            " Which option it is for is not certain, so it was not used.",
            " وليس مؤكدًا أي خيار يخصه، لذلك لم يُستخدم.",
        ),
    }.get(
        about,
        (
            " It is not clear that it is for what you asked about, so it was not used.",
            " وليس واضحًا أنه يخص ما سألت عنه، لذلك لم يُستخدم.",
        ),
    )
    return (
        f"“{label}” ({shown}) is your figure, not a verified company record.{more}",
        f"«{label}» ({shown}) رقم قدّمته أنت، وليس سجلًا موثقًا للشركة.{more_ar}",
    )


def scenario(budget: str, c: Calculation, source: str = "yours") -> tuple[str, str]:
    if source == "proposed":
        return (
            f"If the budget were {budget} (a figure in the evidence that is not approved, so "
            f"not the company's budget): {c.label}.",
            f"لو كانت الميزانية {budget} (رقم وارد في الأدلة غير معتمد، فليس ميزانية الشركة): "
            f"{calc_ar(c)}.",
        )
    return (
        f"If the budget were {budget} (your figure, not the approved budget): {c.label}.",
        f"لو كانت الميزانية {budget} (رقمك، وليس الميزانية المعتمدة): {calc_ar(c)}.",
    )


NOT_BINDING = {
    "proposed": ("proposed, not approved", "مقترح وغير معتمد"),
    "pending": ("awaiting approval", "بانتظار الاعتماد"),
    "draft": ("a draft", "مسودة"),
    "rejected": ("rejected", "مرفوض"),
    "cancelled": ("cancelled", "ملغى"),
    "revoked": ("revoked or withdrawn", "أُلغي اعتماده أو سُحب"),
    "superseded": ("superseded", "حلّ محله غيره"),
    "unknown": ("not shown to be approved", "لم يثبت أنه معتمد"),
    "future_approval": (
        "approved only from {date}, after today",
        "معتمد اعتبارًا من {date} فقط، بعد اليوم",
    ),
    "expired": ("expired on {date}", "انتهت صلاحيته في {date}"),
}


def not_binding(state: str, title: str, when: str = "", what: str = "budget") -> tuple[str, str]:
    """Why a budget figure (or a policy) in a document does not bind the company."""

    en, ar = NOT_BINDING.get(state, NOT_BINDING["unknown"])
    en, ar = en.format(date=when), ar.format(date=when)
    if what == "policy":
        return (
            f"The policy “{title}” is {en}; its rules are not applied.",
            f"السياسة «{title}» {ar}؛ لا تُطبَّق قواعدها.",
        )
    scenario_only = state in ("proposed", "pending", "draft", "future_approval")
    tail_en = (
        "it is shown only as a scenario, not as the company's budget"
        if scenario_only
        else "it gives no spending authority and is shown as evidence only"
    )
    tail_ar = (
        "يظهر كسيناريو فقط، وليس ميزانية الشركة"
        if scenario_only
        else "لا يمنح صلاحية إنفاق ويظهر كدليل فقط"
    )
    return (
        f"The budget figure in “{title}” is {en}; {tail_en}.",
        f"رقم الميزانية في «{title}» {ar}؛ {tail_ar}.",
    )


def policy_tier(percent: str, tier: str, who: str, multi_year: bool) -> tuple[str, str]:
    en = f"A {percent} discount falls in the policy tier “{tier}”: {who}."
    ar = f"خصم بنسبة {percent} يقع ضمن شريحة السياسة “{tier}”: {who}."
    if multi_year:
        en += (
            " The multi-year exception was applied as written in the policy; confirm its "
            "reading with the policy owner."
        )
        ar += (
            " طُبّق استثناء العقود متعددة السنوات كما ورد في السياسة؛ تأكد من تفسيره مع مالك السياسة."
        )
    return en, ar


def record_approval(who: str) -> tuple[str, str]:
    return (
        f"Record the required approval ({who}) before any quote is sent.",
        f"سجّل الموافقة المطلوبة ({who}) قبل إرسال أي عرض سعر.",
    )


def not_permitted(who: str) -> tuple[str, str]:
    return (f"The policy does not permit it: {who}.", f"لا تسمح السياسة بذلك: {who}.")


def obtain(missing_en: str, missing_ar: str) -> tuple[str, str]:
    return (f"Obtain {missing_en}.", f"احصل على {missing_ar}.")


MISSING_CHANGES = (
    "The missing information changes the cost or benefit picture.",
    "قد تغيّر المعلومات الناقصة صورة التكلفة أو الفائدة.",
)

CONFLICTS = {
    "value_unresolved": (
        "Different {currency} budget figures appear in the evidence and it does not show "
        "which applies; no option is preferred until it is confirmed.",
        "تظهر أرقام ميزانية مختلفة بعملة {currency} في الأدلة ولا تبيّن أيها ينطبق؛ لا يُفضَّل "
        "أي خيار حتى يتأكد ذلك.",
    ),
    "value_resolved": (
        "Different {currency} budget figures appear in the evidence; the {why} ({chosen}) is "
        "used and the others are shown as evidence.",
        "تظهر أرقام ميزانية مختلفة بعملة {currency} في الأدلة؛ استُخدم الرقم {why_ar} "
        "({chosen}) وتظهر الأرقام الأخرى كأدلة.",
    ),
    "currency": (
        "The evidence and your figures use different currencies ({codes}); they are not "
        "combined, because no verified conversion rule exists.",
        "تستخدم الأدلة وأرقامك عملات مختلفة ({codes})؛ لم تُجمع لأنه لا توجد قاعدة تحويل موثقة.",
    ),
    "status": (
        "Some evidence describes an approved decision and some a proposal or draft; only the "
        "approved decision is treated as committed.",
        "بعض الأدلة يصف قرارًا معتمدًا وبعضها مقترحًا أو مسودة؛ يُعامل القرار المعتمد وحده على "
        "أنه ملزم.",
    ),
    "tax": (
        "Amounts are stated on different tax bases; they are not compared directly.",
        "المبالغ مذكورة على أسس ضريبية مختلفة؛ لا تُقارن مباشرة.",
    ),
    "stale": (
        "Some evidence is more than two years old.",
        "بعض الأدلة أقدم من عامين.",
    ),
    "policy_version": (
        "More than one version of the policy was found; the version effective {date} is used.",
        "وُجد أكثر من إصدار للسياسة؛ استُخدم الإصدار الساري منذ {date}.",
    ),
    "policy_unresolved": (
        "Different versions of the policy give different approval tiers and the evidence "
        "does not show which applies.",
        "تذكر إصدارات مختلفة من السياسة شرائح موافقة مختلفة ولا تبيّن الأدلة أيها ينطبق.",
    ),
    "not_yet": (
        "Some evidence takes effect after today; it is shown but is not in force yet.",
        "بعض الأدلة يسري بعد اليوم؛ تظهر لكنها غير نافذة بعد.",
    ),
    "target": (
        "Some figures are targets or plans, not achieved results.",
        "بعض الأرقام أهداف أو خطط وليست نتائج متحققة.",
    ),
}


def conflict(key: str, **p: str) -> tuple[str, str]:
    en, ar = CONFLICTS[key]
    return en.format(**p), ar.format(**p)


__all__ = [
    "BUDGET_LABELS",
    "GAPS",
    "MISSING_CHANGES",
    "calc_ar",
    "conflict",
    "headline",
    "headroom",
    "missing",
    "name",
    "names_in",
    "not_binding",
    "not_permitted",
    "obtain",
    "over_counter",
    "policy_tier",
    "record_approval",
    "scenario",
    "show",
    "with_names",
    "your_figure",
]
