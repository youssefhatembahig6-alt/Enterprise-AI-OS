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
            f"{en(d.preferred)} is the only costed option within {budget}, so it is preferred"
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


# -- rule statements ---------------------------------------------------------------------------


def missing(key: str, **p: str) -> tuple[str, str]:
    """(English, Arabic) of one item of missing information."""

    n = p.get("name", "")
    table = {
        "budget": (
            "the approved budget or another spending limit",
            "الميزانية المعتمدة أو أي حد آخر للإنفاق",
        ),
        "which_budget": (
            "which approved budget applies (the documents give different figures)",
            "أي ميزانية معتمدة تنطبق (الوثائق تذكر أرقامًا مختلفة)",
        ),
        "option_cost": (f"the cost (or saving) of “{n}”", f"تكلفة {name(n)} (أو ما توفره)"),
        "options": (
            "the options being considered and the cost of each",
            "الخيارات المطروحة وتكلفة كل منها",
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


def your_figure(label: str, shown: str) -> tuple[str, str]:
    return (
        f"“{label}” ({shown}) is your figure, not a verified company record.",
        f"«{label}» ({shown}) رقم قدّمته أنت، وليس سجلًا موثقًا للشركة.",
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
