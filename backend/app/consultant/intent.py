"""What a consultant question asks for: one operation, its secondary requests, the sources
that can answer it and, only for a real choice, the options it names.

The business category (``understand._type``) says what a question is about; the operation
says what to do with it. A total, a ranking or a summary is answered with facts; only a
choice or a scenario is weighed as options, and only one that commits money is checked
against a budget. Everything here is a fixed rule over the employee's own words, in English
and Arabic. The model never sets or changes an operation.

Operations: ``figure`` (a total, balance, share or count), ``ranking`` (top, least, first),
``comparison`` (two sides, or a change), ``policy_check`` (is it allowed), ``choice``
(competing options), ``explanation`` (why), ``scenario`` (one step, or a what-if),
``source_summary`` (what a source says) and ``clarify`` (no usable subject).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, get_args

Operation = Literal[
    "figure",
    "ranking",
    "comparison",
    "policy_check",
    "choice",
    "explanation",
    "scenario",
    "source_summary",
    "clarify",
]
Secondary = Literal["advice", "explanation", "ranking", "comparison", "policy_check"]
OPERATIONS: tuple[str, ...] = get_args(Operation)
# Answered with facts: no options, no budget check, no "commit" wording.
FACT_OPERATIONS = frozenset({"figure", "ranking", "comparison", "explanation", "source_summary"})
# Weighed as options or as one step.
DECISIONS = frozenset({"choice", "scenario"})

# The alef forms, alef maksura, teh marbuta and the typographic apostrophe.
_ONE_SPELLING = str.maketrans(
    {**dict.fromkeys("\u0623\u0625\u0622\u0671", "\u0627"), "\u0649": "\u064a",
     "\u0629": "\u0647", "\u2019": "'"}
)  # fmt: skip
_MARKS = re.compile("[\u064b-\u0652\u0640]")


def plain(text: str) -> str:
    """Lower case, one space, and one spelling of the Arabic letters written several ways."""

    text = _MARKS.sub("", text).translate(_ONE_SPELLING)
    return " ".join(text.lower().split())


def _ar(*words: str) -> str:
    """Arabic words, with the prefixes that are written joined to them (و ف ب ل ك ال)."""

    return r"(?<!\w)[وفبلك]{0,2}(?:ال|لل)?(?:" + "|".join(words) + r")(?!\w)"


def _cue(english: str, *arabic: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{english})\b" + (f"|{_ar(*arabic)}" if arabic else ""), re.I)


# -- words ------------------------------------------------------------------------------------

_WHY = _cue(
    r"why|how come|reasons?|causes?|caused|causing|drivers?|drove|driving|led to|"
    r"what (?:is |was |were )?behind",
    "لماذا", "لما", "ليه", "سبب", "اسباب", "اسبابه", "سببه",
)  # fmt: skip
_WHY_FIRST = re.compile(
    r"^(?:and |so |please |can you |could you )*(?:tell (?:me|us) |explain )?"
    r"(?:why|how come|what (?:is |was |were |are )?(?:the |our )?(?:main |key |real )?"
    r"(?:caused|causes?|causing|drove|drives?|driving|drivers?|reasons?|behind|led to|explains?))\b"
    rf"|^(?:و)?(?:ما |ما هي |ما هو |ايه )?{_ar('لماذا', 'ليه', 'سبب', 'اسباب')}",
    re.I,
)
_WHAT_IF = _cue(
    r"what if|what happens if|what would happen|what (?:do|would) we (?:lose|gain|save) if|"
    r"suppose|scenarios?",
    "ماذا لو", "ماذا يحدث لو", "ماذا يحدث اذا", "سيناريو",
)  # fmt: skip
_POLICY = _cue(
    r"allow(?:ed|s)?|permit(?:ted|s)?|permissible|eligible|entitled|policy|policies|"
    r"compl(?:y|ies|iant|iance)|violat\w*|against (?:the |our )?rules|discount|free months?|"
    r"who (?:must |can |should |has to )?(?:approves?|signs? off)|approv(?:e|al|als)|"
    r"exceptions? to",
    "مسموح", "يسمح", "تسمح", "يجوز", "سياسه", "سياسات", "سياستنا", "سياساتنا", "خصم",
    "مخالف", "مخالفه", "يحق",
)  # fmt: skip
# Asks for a yes or no against a rule whatever the business category.
_PERMITTED = _cue(
    r"allowed|permitted|permissible|eligible|entitled",
    "مسموح", "يسمح", "تسمح", "يجوز", "يحق",
)  # fmt: skip
_DISCOUNT = _cue(r"discounts?|free months?", "خصم")
_STAFF_RULE = re.compile(
    r"^(?:may|can|could|are|is)\s+(?:an?\s+|the\s+|our\s+)?(?:employees?|staff|someone|i|"
    r"managers?|contractors?|interns?|team members?)\b.{0,60}\b(?:remote\w*|from home|leave|"
    r"holidays?|vacation|overtime|carry over|reimburs\w*|expens\w*|claim|travel|unpaid)\b",
    re.I,
)
_ADVICE = _cue(
    r"what (?:should|shall|must|can) (?:we|i|the company|management) (?:do|decide)|"
    r"what to do|what (?:do|would) you (?:recommend|advise|suggest)|recommend\w*|advi[cs]e|"
    r"next steps?|what actions?|(?:should|must) act on|best (?:decision|course)|"
    r"how should (?:we|management) (?:respond|act|proceed)",
    "ماذا يجب", "ماذا ينبغي", "ماذا نفعل", "ما الذي يجب", "توصي", "توصيه", "تنصح",
    "نعمل ايه", "افضل قرار", "الخطوه التاليه",
)  # fmt: skip
_ENTITY = (
    r"customers?|clients?|accounts?|debtors?|buyers?|products?|items?|skus?|regions?|"
    r"countr(?:y|ies)|markets?|invoices?|bills?|suppliers?|vendors?|departments?|orders?|"
    r"deals?|issues?|tickets?|tasks?|projects?|categor(?:y|ies)|services?|segments?|"
    r"sellers?|reps?|branch(?:es)?|cit(?:y|ies)"
)
_ENTITY_AR = (
    "عملاء", "عميل", "زبائن", "زباين", "منتجات", "منتج", "منتجاتنا", "عملائنا", "مناطق",
    "منطقه", "فواتير", "فاتوره", "اسواق", "سوق", "حسابات", "موردين", "اقسام", "طلبات",
    "مهام", "مشاريع", "دول", "مدن", "فئات",
)  # fmt: skip
_SUPERLATIVE_AR = ("اهم", "اكبر", "اعلي", "اقل", "افضل", "اسوا", "اكثر", "اصغر", "ادني", "اضعف")
_RANK = re.compile(
    # "our top three products", "the least successful product"
    rf"\b(?:top|bottom|(?<!at )(?:most|least)|highest|lowest|largest|biggest|smallest|best|worst|"
    rf"strongest|weakest|leading|main|key|oldest|longest|fastest|slowest)[\s-]+"
    rf"(?:[\w'-]+\s+){{0,3}}(?:{_ENTITY})\b"
    # "which accounts deserve attention", "who should we call first"
    rf"|\b(?:who|whom|which|what)\b[^?.;]{{0,80}}?\b(?:first(?!\s+(?:quarter|half|time|week|"
    rf"month|year|of\b))|priorit\w+|attention|focus|(?<!at )(?:most|least)(?!\s+recent)|"
    rf"highest|lowest|largest|biggest|smallest|top|strongest|weakest|worst|longest|"
    rf"best(?!\s+(?:decision|option|choice|course|way|approach|time|to\b)))\b"
    rf"|\brank(?:ed|ing)?\b|\bin order of\b|\bprioriti[sz]e\s+(?:the|our|which)\b"
    rf"|(?<!\w)[وفبل]?(?:{'|'.join(_SUPERLATIVE_AR)})\s+(?:\w+\s+){{0,2}}"
    rf"(?:ال)?(?:{'|'.join(_ENTITY_AR)})(?!\w)"
    rf"|{_ar('رتب', 'ترتيب', 'اولويه', 'اولويات')}"
    rf"|(?<!\w)(?:بمن|من|مين|ما|ماذا|اي)\s[^؟?.]{{0,60}}(?:اولا|نبدا)(?!\w)",
    re.I,
)
_COMPARE = _cue(
    r"compar(?:e|ed|es|ing|ison)|versus|vs|differences? between|differ|differs|grow|grew|"
    r"grown|growing|growth|increas(?:e|ed|es|ing)|decreas(?:e|ed|es|ing)|declin(?:e|ed|es|ing)|"
    r"rise|rose|risen|rising|fall|falls|fell|fallen|falling|drop|dropped|dropping|improv(?:e|ed|ing)|"
    r"chang(?:e|ed|es|ing)|trends?|the same as|equal to|year[- ]on[- ]year|"
    r"quarter[- ]on[- ]quarter|month[- ]on[- ]month|(?:our|the)?\s*(?:\w+\s+){0,3}targets?|"
    r"higher than|lower than|more than last|less than last|ahead of|behind (?:plan|budget)",
    "قارن", "قارني", "مقارنه", "مقابل", "الفرق", "فرق", "زادت", "ازدادت", "ارتفعت", "ارتفاع",
    "انخفضت", "انخفاض", "نمت", "نمو", "تغير", "تغيرت", "تغيرات", "تراجعت", "المستهدف",
    "اهداف", "اهدافنا", "زياده",
)  # fmt: skip
_TARGET = _cue(r"targets?|goals?|quotas?", "المستهدف", "مستهدفات", "اهداف", "اهدافنا")
_FIGURE = _cue(
    r"how much|how many|totals?|balances?|percentages?|per ?cent|proportion|shares?|sum|"
    r"averages?|number of|count|amounts?|worth|"
    r"what (?:is|are|was|were) (?:the|our|its) (?:\w+\s+){0,4}(?:budget|cost|costs|price|revenue|"
    r"sales|value|margin|profit|headcount|limit|cap|spend|expenses?|outstanding)",
    "كم", "اجمالي", "مجموع", "نسبه", "عدد", "رصيد", "ارصده", "قيمه", "متوسط", "مبلغ", "مبالغ",
)  # fmt: skip
_SHARE = _cue(r"percentages?|per ?cent|proportion|shares?", "نسبه", "حصه")
_SETTLED = _cue(
    r"received|collected|settled|paid(?! late)|invoiced|billed|credit(?:ed)? notes?|refund\w*",
    "محصل", "المحصله", "المدفوع", "المدفوعه", "المقبوضات", "استرداد",
)  # fmt: skip
_UNPAID = _cue(
    r"unpaid|outstanding|overdue|open amount|open (?:customer )?invoices?|owed?|owes|owing|"
    r"receivables?|late pay(?:ments?|ers?)|pa(?:y|ys|id|ying) late|past due|not (?:yet )?paid|"
    r"unsettled|collections?|debts?|(?:customers?|clients?|accounts?|invoices?|payments?) "
    r"(?:is|are|were|was) late",
    "متاخره", "متاخرات", "مستحق", "مستحقه", "مستحقات", "ديون", "تحصيل", "المفتوحه",
    "غير (?:ال)?(?:مسدد|مسدده|مدفوع|مدفوعه)",
)  # fmt: skip
_OVERDUE = _cue(
    r"overdue|past due|late (?:invoices?|pay(?:ments?|ers?))|pa(?:y|ys|id|ying) late",
    "متاخره", "متاخرات",
)  # fmt: skip
_COUNT = _cue(r"how many|number of|count", "كم عدد", "عدد")
_ORDERS = _cue(r"(?<!in )orders?(?! (?:of|to)\b)", "طلبات", "طلبيات", "اوامر")
_INVOICE = _cue(r"invoices?|invoiced|billed|payments?|paid", "فواتير", "فاتوره", "مدفوعات")
_SUMMARY = _cue(
    r"summar(?:y|ies|i[sz]e[ds]?|i[sz]ing)|overview|brief (?:on|about|me)|decision brief|"
    r"recap|updates? (?:on|from|about)|what did .{1,40}? (?:say|discuss|mention|decide|agree)|"
    r"what (?:do|does|did) (?:the |our )?.{1,40}? say|what was (?:said|discussed|agreed|decided)|"
    r"discussions?|discuss(?:ed|ing)|open issues?|latest|most recent|recent|tell (?:me|us) about|"
    r"list|show (?:me|us)|what (?:is|are) (?:the |our )?(?:open|current|known|main|key|"
    r"biggest)|status of|what happened|what risks?|which risks?|what do we know",
    "لخص", "لخصي", "ملخص", "ماذا قال", "ماذا قالت", "ماذا قيل", "ماذا نعرف", "اخر", "احدث",
    "مناقشات", "نقاشات", "المفتوحه", "قرارات", "اعرض", "اذكر", "حاله", "ما المخاطر",
    "ما هي المخاطر",
)  # fmt: skip
_CHOOSE = _cue(
    r"which (?:option|one|of (?:these|those|them|the (?:two|three)))|(?:choose|decide|pick|"
    r"select) (?:between|among|which)|(?:better|best) (?:option|choice)|better to|whether to|"
    r"alternatives?|options?|riskier|safer|preferable",
    "نختار", "اختيار", "خيار", "خيارات", "ايهما", "الافضل", "البدائل", "ام",
)  # fmt: skip

# Not a question, but a step the employee describes ("We plan to open a second warehouse").
_INTENDS = _cue(
    r"(?:we|management|the company)\b.{0,30}\b(?:want|plan|consider\w*|think|propos\w*|intend)|"
    r"considering|weighing|thinking of|proposal to|plan to",
    "نفكر", "نخطط", "نريد", "نقترح",
)  # fmt: skip
_NAME = r"[A-Z][\w&.'-]{1,30}(?:\s+[A-Z][\w&.'-]{1,30}){0,2}"
_WE = rf"(?:we|i|us|the (?:company|business|board|team|management)|management|{_NAME})"
# "Should we ...", "Given the risks, should we ...", "Can NileTech ...": a step to decide.
_STEP = re.compile(
    rf"(?:^|[,:;\u2013\u2014]\s*|\bwhether\s+)(?:(?i:and|so|then|now|please|also)\s+)*"
    rf"(?:(?i:should|shall|must|ought)\s+{_WE}|(?i:can|could|do|does)\s+{_WE}\s+(?=(?i:afford|"
    rf"go ahead|proceed|expand|hire|open|invest|continue|launch|postpone|need to|have to))|"
    rf"(?i:is it (?:worth|wise|time|better|a good idea))|(?i:do we (?:need|have) to))\s+"
    rf"(?P<body>[^?؟]{{2,400}})"
)
_STEP_AR = re.compile(
    r"^(?:و|ف)?(?:هل\s+(?:(?:ينبغي|يجب|علينا|المفروض|من الافضل|يمكننا|نستطيع|الافضل)\s+(?:ان\s+)?|"
    r"(?=ن\w{2,}))|احنا المفروض\s+|المفروض\s+)(?P<body>[^?؟]{2,400})"
)
_MONEY_STEP = _cue(
    r"invest\w*|spend\w*|buy|purchas\w*|hir(?:e|ing)|recruit\w*|expan(?:d|sion|ding)\w*|open|"
    r"opening|launch\w*|build|acquir\w*|afford|budget\w*|fund\w*|cost\w*|proceed|go ahead|enter|"
    r"roll ?out|start|initiative|project|headcount|lease|rent|upgrade|office|warehouse|"
    r"campaign|continue",
    "نستثمر", "استثمار", "الاستثمار", "نشتري", "شراء", "نوظف", "توظيف", "تعيين", "نتوسع",
    "توسع", "نفتح", "افتتاح", "نطلق", "اطلاق", "ميزانيه", "مشروع", "تكلفه", "فرع",
)  # fmt: skip

# -- subjects and sources -----------------------------------------------------------------------

_SALES = _cue(
    r"sales|sold|sell|selling|revenues?|turnover|orders?|bookings?|products?|customers?|"
    r"clients?|accounts?|regions?|markets?|net sales",
    "مبيعات", "مبيعاتنا", "ايرادات", "منتجات", "منتج", "منتجاتنا", "عملاء", "عملائنا", "عميل",
    "مناطق", "منطقه", "طلبات", "بعنا",
)  # fmt: skip
_WHEN = _cue(
    r"q[1-4]|h[12]|(?:19|20)\d\d|quarters?|months?|years?|january|february|march|april|june|"
    r"july|august|september|october|november|december",
    "يناير", "فبراير", "مارس", "ابريل", "مايو", "يونيو", "يوليو", "اغسطس", "سبتمبر", "اكتوبر",
    "نوفمبر", "ديسمبر", "شهر", "ربع", "سنه", "عام",
)  # fmt: skip
_BUDGET = _cue(r"budget\w*", "ميزانيه", "الموازنه", "موازنه")
_NAMED: dict[str, re.Pattern[str]] = {
    "odoo": _cue("odoo", "اودو"),
    "jira": _cue("jira", "جيرا"),
    "slack": _cue("slack", "سلاك"),
    "google_docs": _cue(r"google (?:docs?|documents?|drive)", "مستندات جوجل"),
    "web_search": _cue(r"web|internet|online|public(?:ly)? (?:sources?|available)", "الانترنت"),
    "policies": _cue(r"policy|policies", "سياسه", "سياسات", "سياستنا", "سياساتنا"),
    "documents": _cue(
        r"documents?|files?|reports? (?:say|says)|minutes|memos?|contracts?|agreements?",
        "مستندات", "مستند", "وثائق", "وثيقه", "عقد", "عقود", "عقدين",
    ),
    "sales_reports": _cue(
        r"sales (?:register|records?|reports?|data|figures)|(?:based on|from|using) our sales",
        "سجل المبيعات", "بيانات المبيعات", "تقارير المبيعات",
    ),
}  # fmt: skip
CONNECTORS = ("google_docs", "odoo", "jira", "slack", "web_search")
_ISSUES = _cue(r"issues?|tickets?|sprints?|backlog", "تذاكر", "المشكلات المفتوحه")


@dataclass(frozen=True)
class Intent:
    """The rules' reading. ``clear`` is false when the words did not settle it, so the
    optional model may still suggest search topics (and, for a choice, its options)."""

    operation: str
    also: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()  # the sources that can answer, before selection and rights
    named: tuple[str, ...] = ()  # the sources the question names
    gaps: tuple[str, ...] = ()  # what it needs that this brief does not calculate yet
    budgeted: bool = False  # commits money: check a budget and the cost of each option
    clear: bool = True


# -- the question and its options ---------------------------------------------------------------


def main_question(text: str) -> str:
    """The first question asked, without the statements before it; all of the text when it
    has no question mark ("Summarise the open issues")."""

    m = re.search(r"[?؟]", text)
    if m is None:
        return text.strip()
    head = text[: m.start() + 1]
    return re.split(r"(?<=[.!;])\s+(?=\S)", head)[-1].strip()


_OR = re.compile(r"\s+(?:or|ام|أم|او|أو)\s+", re.I)
_NOT_A_CHOICE = re.compile(
    r"\b(?:with or without|more or less|sooner or later|whether or not|either way|and/or|"
    r"or (?:not|no|so|more|less|fewer|else|otherwise|any\w*|risk\w*|lose|face|similar|even))\b"
    r"[^,?؟]*"
    r"|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|\d[\d,.]*)\s+or\s+"
    r"(?=(?:one|two|three|four|five|six|seven|eight|nine|ten|\d[\d,.]*)\b)"
    r"|\s(?:ام|أم|او|أو)\s+لا(?!\w)",
    re.I,
)
# A reason, a condition or a basis: never an option, up to the next comma.
_REASON = re.compile(
    r"(?<!\w)(?:because|since|given|due to|considering|taking into account|based on|assuming|"
    r"in light of|in view of|so that|in order to|according to|now that|as long as|provided|"
    r"لان|لأن|بسبب|نظرا|نظرًا|بناء على|بناءً على|بما ان|بما أن)(?!\w)[^,،?؟]*",
    re.I,
)
# What the employee asks besides the choice: "and why", ", and who first".
_REQUEST = re.compile(
    r"(?:[,،]\s*(?:and\s+|but\s+|then\s+)?|\s+and\s+|\s+و)"
    r"(?:why|who|whom|how|when|what|which|where|explain|tell|give|show|please|list|compare|"
    r"analy[sz]e|recommend|summari[sz]e|advise|لماذا|ليه|من|كيف|متي|متى|ماذا|ما|اشرح|قل|قولي|"
    r"وضح|حلل)(?!\w).*$",
    re.I,
)
_LEAD = re.compile(
    r"^(?:(?:either|to|also|just|simply|rather|instead|should we|shall we|do we|we|then|"
    r"اما|إما|ان|أن)\s+)+",
    re.I,
)
_ARTICLE = re.compile(r"^(?:the|a|an|our)\s+", re.I)
_TIME = (
    r"q[1-4]|h[12]|january|february|march|april|may|june|july|august|september|october|"
    r"november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|(?:19|20)\d\d|"
    r"today|tomorrow|quarters?|months?|weeks?|years?|days?|half|next|this|last|first|second|"
    r"third|fourth|early|late|end|mid|monday|tuesday|wednesday|thursday|friday|saturday|sunday"
)
_FILLER = (
    r"in|on|by|at|of|for|the|a|an|to|from|until|per|each|about|around|only|usd|eur|egp|gbp|sar|"
    r"aed|kwd|qar|dollars?|euros?|pounds?|riyals?|dirhams?|thousand|million|billion|k|m|bn|"
    r"percent|cent|people|persons?|hires?|staff|one|two|three|four|five|six|seven|eight|nine|"
    r"ten|twenty|thirty|fifty|hundred"
)
_ONLY_TIME_OR_AMOUNT = re.compile(rf"^(?:(?:{_TIME}|{_FILLER}|[\d.,%$€£-]+)\s*)+$", re.I)
_AMOUNT_FIRST = re.compile(r"^(?:(?:usd|eur|egp|gbp|sar|aed|kwd|qar)\b|[$€£\d])", re.I)
_ASIDE = re.compile(
    r"^(?:our|which|where|who|whose|with|in|on|at|from|by|as|and|but|also|plus|including|"
    r"especially|particularly|if|when|while|however|though|for)\b",
    re.I,
)
_NEGATION = re.compile(
    r"\b(?:not|don't|do not|never|no|without|against|refuse|reject|decline)\b|^(?:لا|عدم|بدون)\s",
    re.I,
)
_LIST = re.compile(r"[,،](?!\d)\s*")
_WORD = re.compile(r"[^\W\d_]{2,}")
_WEAK = frozenset(
    "the an of to in on for with and or our we us is are be it its this that now as at by "  # noqa: SIM905
    "do does should would could can not don from into than then going go".split()
)


def stems(text: str) -> set[str]:
    """The distinguishing words of a phrase, cut so that forms of one word match."""

    return {w[:5] for w in _WORD.findall(plain(text)) if w not in _WEAK}


def _is_option(part: str) -> bool:
    part = part.strip(" .")
    if not _WORD.search(part) or _ONLY_TIME_OR_AMOUNT.match(part) or _AMOUNT_FIRST.match(part):
        return False
    return bool(stems(part))


def distinct(options: Iterable[str]) -> list[str]:
    """Options that differ in more than a negation or a repetition. When fewer than two are
    left the question offers no choice, and nothing is returned."""

    kept: list[tuple[set[str], str]] = []
    for option in options:
        core = stems(_NEGATION.sub(" ", option))
        if not core or any(core == seen or (core <= seen and _NEGATION.search(option))
                           for seen, _ in kept):  # fmt: skip
            continue
        kept.append((core, option))
    return [o for _, o in kept][:5] if len(kept) >= 2 else []


def _shared_noun(parts: list[str]) -> list[str]:
    """ "the Helios or the Zenith agreement" names two agreements."""

    parts = [_ARTICLE.sub("", p) for p in parts]
    last = parts[-1].split()
    if len(last) != 2:
        return parts
    return [f"{p} {last[1]}" if len(p.split()) == 1 else p for p in parts]


def _split(body: str) -> list[str]:
    """The options of an "A, B or C" phrase, without reasons, requests, dates or amounts."""

    body = _NOT_A_CHOICE.sub(" ", _REASON.sub(" ", body))
    body = _REQUEST.sub("", body).strip(" .,،:;?؟")
    body = re.split(r"[.;]\s", body)[0]
    joins = list(_OR.finditer(body))
    if not joins:
        return []
    tail = _LIST.split(body[joins[-1].end() :])[0]
    parts: list[str] = []
    for chunk in _OR.split(body[: joins[-1].start()]):
        for n, piece in enumerate(_LIST.split(chunk)):
            # "expand in Cairo, our largest market, or wait": an aside is not an option.
            if n and _ASIDE.match(piece.strip()):
                continue
            parts.append(piece)
    parts = [" ".join(_LEAD.sub("", p.strip(" ,،:")).split()) for p in [*parts, tail]]
    return [p[:120] for p in parts if _is_option(p)]


_OPTION_FORMS = (
    # "Which is riskier for us: the Helios or the Zenith agreement?"
    re.compile(r"^(?:which|what|who)\b[^:,?]*[:,\u2013\u2014]\s*(?P<body>[^?؟]+)", re.I),
    # "Is the Helios or the Zenith agreement riskier?"
    re.compile(
        r"^(?:is|are|would|does|do)\s+(?P<body>[^?؟]+?\sor\s[^?؟]+?)\s+(?:the\s+)?(?:better|"
        r"worse|best|preferable|more\s+\w+|less\s+\w+|(?!offer|order|other|under|after|never)"
        r"\w{3,}(?:ier|er))(?=\s*(?:[?؟]|$|for\b|to\b|than\b|now\b|overall\b))",
        re.I,
    ),
    re.compile(
        r"\b(?:better|wiser|best|preferable|whether|decide)\s+(?:for us\s+)?(?:to|if we|"
        r"we should)\s+(?P<body>[^?؟]+)",
        re.I,
    ),
)
_BETWEEN = re.compile(
    r"\b(?:choos\w+|choice|decid\w+|pick|select|prefer\w*)\b[^?]{0,40}?\bbetween\s+"
    r"(?P<a>[^?,]+?)\s+and\s+(?P<b>[^?,.]+)",
    re.I,
)


def read_options(text: str) -> list[str]:
    """The competing options the question itself names, or none. A reason, a trailing
    request, an amount, a date or an assumption is not an option."""

    main = main_question(text)
    if m := _BETWEEN.search(main):
        found = [" ".join(_REQUEST.sub("", _REASON.sub(" ", m.group(g))).split()) for g in "ab"]
        return distinct(_shared_noun(found)) if all(_is_option(p) for p in found) else []
    if m := _STEP.search(main):
        if parts := _split(m.group("body")):
            return distinct(parts)
        return []
    if m := _STEP_AR.search(main):
        return distinct(_split(m.group("body")))
    for form in _OPTION_FORMS:
        if (m := form.search(main)) and (parts := _split(m.group("body"))) and len(parts) >= 2:
            return distinct(_shared_noun(parts))
    return []


def grounded_options(proposed: Iterable[str], question: str) -> tuple[list[str], int]:
    """The model's suggested options that pass the same gate as the rules': every
    distinguishing word is the employee's own, none is only a date, an amount or a
    negation, and at least two differ. Returns them and how many were refused."""

    asked = stems(question)
    items = [" ".join(p.split()) for p in proposed]
    passed = [
        p
        for p in items
        if 2 < len(p) <= 120 and not re.search(r"\d", p) and _is_option(p) and stems(p) <= asked
    ]
    kept = distinct(passed)
    return kept, len(items) - len(kept)


# -- reading ------------------------------------------------------------------------------------


def _subjects(text: str) -> set[str]:
    out = set()
    if _UNPAID.search(text):
        out.add("receivables")
    if _INVOICE.search(text) or _SETTLED.search(text):
        out.add("invoices")
    if _SALES.search(text):
        out.add("sales")
    if _ISSUES.search(text):
        out.add("issues")
    return out


def _operation(
    main: str, text: str, kind: str, options: int, step: bool
) -> tuple[str, bool]:  # (operation, whether the words settled it)
    summary_first = re.match(
        r"^(?:please |can you |could you )*(?:summari[sz]e|recap|list|show|give (?:me |us |"
        r"management )?an? (?:\w+ ){0,3}(?:summary|overview|brief))\b"
        r"|^what (?:do|does|did) .{1,60}? say\b|^(?:لخص|اعرض|اذكر)",
        main,
        re.I,
    )
    if options >= 2:
        return "choice", True
    if summary_first:
        return "source_summary", True
    if _WHY_FIRST.search(main):
        return "explanation", True
    if _WHAT_IF.search(main):
        return "scenario", True
    if (
        (kind == "policy" and _POLICY.search(text))
        or _PERMITTED.search(main)
        or _STAFF_RULE.search(main)
    ):
        return "policy_check", True
    # "Should we stop selling the least successful product?" first needs the product; a step
    # that commits money stays a decision, whatever it also asks to be ranked.
    if step and (_MONEY_STEP.search(text) or not _RANK.search(text)):
        return "scenario", True
    if _RANK.search(text if step else main):
        return "ranking", True
    if _COMPARE.search(main):
        return "comparison", True
    if _FIGURE.search(main):
        return "figure", True
    if _SUMMARY.search(main):
        return "source_summary", True
    if _CHOOSE.search(main):
        return "choice", False
    if _WHY.search(main):
        return "explanation", True
    # Nothing in the first question settled it: a cue in the rest of the text may.
    for pattern, operation in (
        (_RANK, "ranking"),
        (_COMPARE, "comparison"),
        (_FIGURE, "figure"),
        (_SUMMARY, "source_summary"),
    ):
        if pattern.search(text):
            return operation, True
    if _ADVICE.search(text) or _INTENDS.search(text):
        return "scenario", False
    return "source_summary", False


def _owed_gaps(operation: str, text: str, subjects: set[str]) -> list[str]:
    """What an answer from the open invoices alone leaves out."""

    if operation == "figure" and _SHARE.search(text):
        return ["share"]
    settled = _SETTLED.search(text) and "receivables" not in subjects
    if operation in ("figure", "comparison") and settled:
        return ["settled"]
    if operation == "figure" and _OVERDUE.search(text) and not _COUNT.search(text):
        return ["overdue_amount"]
    return []


def _evidence(
    operation: str, text: str, kind: str, subjects: set[str], named: tuple[str, ...]
) -> tuple[list[str], list[str]]:
    """(the sources that can answer, what would need a calculation this brief lacks)."""

    gaps: list[str] = []
    if operation in DECISIONS:
        # A decision weighs all the evidence the employee selected.
        wanted = ["documents", *CONNECTORS]
        if kind == "policy" or "policies" in named or _POLICY.search(text):
            wanted.append("policies")
        if kind == "historical":
            wanted.append("sales_reports")
        return wanted, gaps
    if operation == "policy_check":
        live = [n for n in named if n in CONNECTORS]
        return ["policies", "documents", *live], gaps
    wanted = [n for n in named if n != "sales_reports"]
    owed = "receivables" in subjects or "invoices" in subjects
    in_other_source = any(n in ("jira", "slack", "google_docs", "documents") for n in named)
    if owed and not in_other_source:
        if "odoo" not in named:
            wanted.append("odoo")
        if "odoo" not in named or "sales_reports" in named:
            wanted.append("sales_reports")
            gaps.append("register_receivables")
        gaps += _owed_gaps(operation, text, subjects)
    elif operation in FACT_OPERATIONS and "odoo" in named and _ORDERS.search(text):
        gaps.append("odoo_orders")
    elif ("sales" in subjects or "sales_reports" in named) and not in_other_source:
        if "odoo" not in named or "sales_reports" in named:
            wanted.append("sales_reports")
            if operation == "ranking":
                gaps.append("grouped_sales")
            elif operation == "figure" and _SHARE.search(text):
                gaps.append("share")
    elif "issues" in subjects and not named:
        wanted.append("jira")
    elif not named and _WHEN.search(text) and operation == "comparison":
        wanted.append("sales_reports")  # two periods and nothing else: the dated records
    if "policies" in named:
        wanted.append("documents")  # a policy is a document
    if _TARGET.search(text) and operation == "comparison":
        wanted.append("documents")
        gaps.append("target")
    if not wanted:
        # No source is named and no structured record fits: the documents, and what the
        # employee selected.
        wanted = ["documents", *CONNECTORS]
        if kind == "policy":
            wanted.append("policies")
    if operation == "explanation" and "documents" not in wanted:
        wanted.append("documents")  # a cause is only ever read, never inferred
    if "web_search" not in wanted:
        wanted.append("web_search")  # only ever read with a query the employee approved
    return wanted, gaps


def read_intent(
    question: str, kind: str, options: list[str], *, given: int = 0, priced: bool = False
) -> Intent:
    """``kind``: the business category. ``options``: those the question names. ``given``:
    how many options the employee typed separately. ``priced``: a figure of money, or a
    percentage change, was supplied for this question."""

    main, text = main_question(question), " ".join(question.split())
    low_main, low = plain(main), plain(text)
    step = bool(_STEP.search(main) or _STEP_AR.search(low_main))
    operation, clear = _operation(low_main, low, kind, max(len(options), given), step)
    if operation in FACT_OPERATIONS and (given or (priced and step)):
        operation = "scenario"
    named = tuple(k for k, p in _NAMED.items() if p.search(low))
    subjects = _subjects(low)
    words = subject_words(question)
    known = bool(subjects or named or _DISCOUNT.search(low))
    if not given and not priced:
        # "help", "Should we do it?" (nothing named) and "Riyadh office" (nothing asked).
        nothing_named = words < 2 and not (clear and known)
        nothing_asked = words < 3 and not known and not clear and operation == "source_summary"
        if nothing_named or nothing_asked:
            return Intent("clarify", named=named)
    wanted, gaps = _evidence(operation, low, kind, subjects, named)
    also: list[str] = []
    if operation not in DECISIONS and (step or _ADVICE.search(low)):
        also.append("advice")
    if operation != "explanation" and _WHY.search(low):
        also.append("explanation")
    if operation not in ("ranking", "source_summary") and _RANK.search(low):
        also.append("ranking")
    if operation in ("figure", "explanation") and _COMPARE.search(low):
        also.append("comparison")
    if operation != "policy_check" and "policies" in named:
        also.append("policy_check")
    return Intent(
        operation=operation,
        also=tuple(also),
        evidence=tuple(dict.fromkeys(wanted)),
        named=named,
        gaps=tuple(dict.fromkeys(gaps)),
        budgeted=operation in DECISIONS
        and (priced or kind == "financial" or bool(_MONEY_STEP.search(low))),
        clear=clear,
    )


def asks_budget(question: str) -> bool:
    return bool(_BUDGET.search(plain(question)))


def asks_overdue(question: str) -> bool:
    return bool(_OVERDUE.search(plain(question)))


_DATES = _cue(
    r"q[1-4]|h[12]|(?:19|20)\d\d|(?:first|second|third|fourth|last) (?:quarter|half) of|"
    r"january|february|march|april|june|july|august|september|october|november|december",
    "يناير", "فبراير", "مارس", "ابريل", "مايو", "يونيو", "يوليو", "اغسطس", "سبتمبر", "اكتوبر",
    "نوفمبر", "ديسمبر", "الربع الاول", "الربع الثاني", "الربع الثالث", "الربع الرابع",
)  # fmt: skip


def names_dates(question: str) -> bool:
    """Whether the question names a calendar month, quarter, half or year."""

    return bool(_DATES.search(plain(question)))


def subject_words(text: str) -> int:
    """How many words of the question name something, in either script."""

    return len({w for w in _WORD.findall(plain(text)) if w not in _WEAK and w not in _ASK_WORDS})


_ASK_WORDS = frozenset(
    "help please hello hi thanks what how why when who which tell me give show explain "  # noqa: SIM905
    "analyse analyze best decision company business هل ما من في علي عن الي ان لو ام او كيف ماذا "
    "لماذا مساعده ساعدني مرحبا".split()
)


__all__ = [
    "CONNECTORS",
    "DECISIONS",
    "FACT_OPERATIONS",
    "OPERATIONS",
    "Intent",
    "Operation",
    "Secondary",
    "asks_budget",
    "asks_overdue",
    "distinct",
    "grounded_options",
    "main_question",
    "names_dates",
    "plain",
    "read_intent",
    "read_options",
    "stems",
    "subject_words",
]
