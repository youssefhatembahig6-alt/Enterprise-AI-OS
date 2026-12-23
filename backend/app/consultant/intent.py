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
from dataclasses import dataclass, field
from typing import Literal, get_args

from app.consultant import asked, dates
from app.consultant.words import arabic as _ar
from app.consultant.words import cue as _cue
from app.consultant.words import plain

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

# -- words ------------------------------------------------------------------------------------

_WHY = _cue(
    r"why|how come|reasons?|causes?|caused|causing|drivers?|drove|driving|led to|"
    r"what (?:is |was |were )?behind",
    "لماذا", "لما", "ليه", "سبب", "اسباب", "اسبابه", "سببه",
)  # fmt: skip
_WHY_FIRST = re.compile(
    r"^(?:and |so |please |can you |could you )*(?:tell (?:me|us) |explain )?"
    r"(?:why|how come|what (?:is |was |were |are )?(?:the |our )?(?:main |key |real )?"
    r"(?:caused|causes?|causing|drove|drives?|driving|drivers?|reasons?|behind|led to|explains?)"
    # "Explain the September increase": what moved, not "explain the price increase policy".
    r"|explain (?:the |our |this |that )?(?:[\w-]+ ){0,4}(?:increase|decrease|rise|fall|drop|"
    r"decline|growth|jump|dip|change)(?! (?:in )?(?:\w+ )?(?:polic|rule|process|procedure)))\b"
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
    r"sellers?|reps?|branch(?:es)?|cit(?:y|ies)|balances?|expenses?|teams?|employees?"
)
_ENTITY_AR = (
    "عملاء", "عميل", "زبائن", "زباين", "منتجات", "منتج", "منتجاتنا", "عملائنا", "مناطق",
    "منطقه", "فواتير", "فاتوره", "اسواق", "سوق", "حسابات", "موردين", "اقسام", "طلبات",
    "مهام", "مشاريع", "دول", "مدن", "فئات", "ارصده", "مبالغ",
)  # fmt: skip
_SUPERLATIVE_AR = ("اهم", "اكبر", "اعلي", "اقل", "افضل", "اسوا", "اكثر", "اصغر", "ادني", "اضعف",
                   "اطول", "اقدم")  # fmt: skip
_RANK = re.compile(
    # "our top three products", "the least successful product"
    rf"\b(?:top|bottom|(?<!at )(?:most|least)|highest|lowest|largest|biggest|smallest|best|worst|"
    rf"strongest|weakest|leading|main|key|oldest|newest|earliest|longest|fastest|slowest)[\s-]+"
    rf"(?:[\w'-]+\s+){{0,3}}(?:{_ENTITY})\b"
    # "which accounts deserve attention", "who should we call first"
    rf"|\b(?:who|whom|which|what)\b[^?.;]{{0,80}}?\b(?:first(?!\s+(?:quarter|half|time|week|"
    rf"month|year|of\b))|priorit\w+|attention|focus|(?<!at )(?:most|least)(?!\s+recent)|"
    rf"highest|lowest|largest|biggest|smallest|top|strongest|weakest|worst|longest|oldest|newest|"
    rf"best(?!\s+(?:decision|option|choice|course|way|approach|time|to\b)))\b"
    r"|\b(?:grew|grow|grows|grown|growing|improved|improving|rose|declined|fell|sold|selling)\s+"
    r"(?:the\s+)?(?:fastest|slowest|quickest)\b"
    rf"|\b(?:{_ENTITY})\s+(?:that|which|who)\b[^?.;]{{0,40}}?\b(?:(?<!at )(?:most|least)|"
    rf"best|worst|fastest|slowest|highest|lowest|largest|biggest)\b"
    rf"|\b(?:largest|biggest|highest|smallest|lowest|oldest|newest|longest|most \w+) first\b"
    rf"|(?<!\w)(?:ال)?(?:{'|'.join(_SUPERLATIVE_AR)}) (?:اولا|فالاصغر|فالاقل)(?!\w)"
    rf"|\bsort(?:ed|ing)?\b|\border(?:ed)? (?:(?:the|our|these|all) )?(?:[\w-]+ ){{1,3}}by\b"
    rf"|\b(?:worst|slowest|best) payers?\b"
    rf"|\brank(?:ed|ing)?\b|\bin order of\b|\bprioriti[sz]e\s+(?:the|our|which)\b"
    rf"|(?<!\w)[وفبل]?(?:{'|'.join(_SUPERLATIVE_AR)})\s+(?:\w+\s+){{0,2}}"
    rf"(?:ال)?(?:{'|'.join(_ENTITY_AR)})(?!\w)"
    rf"|(?<!\w)(?:ال)?(?:{'|'.join(_ENTITY_AR)})\s+(?:\w+\s+){{0,2}}(?:ال)?(?:{'|'.join(_SUPERLATIVE_AR)})(?!\w|\s+من(?!\w))"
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
    r"higher than|lower than|more than last|less than last|ahead of|behind (?:plan|budget)|"
    r"(?:go|goes|going|gone|went) (?:up|down)|up or down|outsell|outsold|outselling|"
    r"(?:been|stay(?:ed|ing)?|remain(?:ed|ing)?|held|holding) (?:flat|stable|steady)",
    "قارن", "قارني", "مقارنه", "مقابل", "الفرق", "فرق", "زادت", "ازدادت", "ارتفعت", "ارتفاع",
    "انخفضت", "انخفاض", "نمت", "نمو", "تغير", "تغيرت", "تغيرات", "تراجعت", "المستهدف",
    "اهداف", "اهدافنا", "زياده",
)  # fmt: skip
_TARGET = _cue(r"targets?|goals?|quotas?", "المستهدف", "مستهدفات", "اهداف", "اهدافنا")
_FIGURE = _cue(
    r"how much|how many|totals?|balances?|percentages?|per ?cent|proportion|shares?|sum|"
    r"averages?|number of|count|amounts?|worth|"
    r"what (?:is|are|was|were) (?:the |our |its )?(?:[\w'-]+\s+){0,4}(?:budget|cost|costs|price|"
    r"revenue|sales|value|margin|profit|headcount|limit|cap|spend|expenses?|outstanding|payroll|"
    r"cash(?: (?:position|balance|flow))?|liquidity|runway)"
    r"(?!\s+(?:risks?|issues?|problems?|plans?|polic\w+|teams?|strateg\w+|process\w*|training|"
    r"challenges?)\b)|how (?:big|large|high) (?:is|are|was|were)|"
    r"what (?:did|does|do|has|have|will|would) (?:[\w'-]+\s+){1,8}cost|"
    r"how (?:did|do|does|were|was|are|is|have|has) (?:[\w'-]+\s+){0,5}(?:sales|revenues?|turnover)",
    "كم", "اجمالي", "مجموع", "نسبه", "عدد", "رصيد", "ارصده", "قيمه", "متوسط", "مبلغ", "مبالغ",
    "ميزانيه", "ميزانيات", "هامش", "تكلفه", "تكاليف", "ارباح", "رصيدنا", "سيولتنا",
)  # fmt: skip
_SHARE = _cue(r"percentages?|per ?cent|proportion|shares?", "نسبه", "حصه")
_SETTLED = _cue(
    r"received|collected|settled|paid(?! late)|invoiced|billed|credit(?:ed)? notes?|refund\w*",
    "محصل", "المحصله", "المدفوع", "المدفوعه", "المقبوضات", "استرداد",
)  # fmt: skip
_UNPAID = _cue(
    r"unpaid|outstanding|overdue|open (?:\w+ )?(?:amounts?|balances?|invoices?)|"
    r"(?:is|are|was|were|remains?|still) (?:still |currently )?open (?:in|on|from) odoo|"
    r"how much (?:[\w-]+ ){0,4}open|owed?|owes|owing|"
    r"receivables?|late pay(?:ments?|ers?)|pa(?:y|ys|id|ying) late|past due|not (?:yet )?paid|"
    r"unsettled|collections?|debts?|(?:customers?|clients?|accounts?|invoices?|payments?) "
    r"(?:is|are|were|was) late|debtors?|(?:worst|slowest|bad|poor|slow) payers?|"
    r"(?:invoices?|payments?|amounts?|money|balances?) (?:is |are |now |still )?due(?! to\b)|"
    r"(?:is|are|was|were|be) (?:still |now )?due from",
    "متاخره", "متاخرات", "مستحق", "مستحقه", "مستحقات", "ديون", "تحصيل", "المفتوحه", "المفتوح",
    "مديونيه", "مديونيات", "مدينين", "مدينون", "مدين", "يدين", "يدينون", "تدين",
    "(?:مبلغ|رصيد|سداد|دفع) (?:ال)?متاخر", "(?:تاخرا|تاخير|تاخر) (?:في )?(?:ال)?(?:سداد|دفع)",
    "غير (?:ال)?(?:مسدد|مسدده|مدفوع|مدفوعه)",
)  # fmt: skip
_OVERDUE = _cue(
    r"overdue|past due|late (?:invoices?|pay(?:ments?|ers?))|pa(?:y|ys|id|ying) late",
    "متاخره", "متاخرات", "(?:مبلغ|رصيد|سداد|دفع) (?:ال)?متاخر",
)  # fmt: skip
_COUNT = _cue(r"how many|number of|count", "كم عدد", "عدد")
# "Did customer orders increase": their number, unless a value of them is named.
_ORDERS_ALONE = _cue(r"(?<!in )orders(?! (?:of|to)\b)", "طلبات", "طلبيات")
_ORDER_VALUE = _cue(
    r"sales|sold|sell|revenues?|turnover|values?|worth|amounts?|money|bookings?|usd|eur|dollars?",
    "مبيعات", "ايرادات", "قيمه", "مبلغ",
)  # fmt: skip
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
    r"alternatives?|options?|riskier|safer|preferable|"
    r"(?:should|shall|do|would|must) (?:we|i|the company|management) (?:choose|pick|select|prefer|"
    r"go (?:with|for))",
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
    rf"(?:(?i:should|shall|must|ought)\s+{_WE}|(?i:can|could|do|does)\s+{_WE}(?=\s+(?i:afford|"
    rf"go ahead|proceed|expand|hire|open|invest|continue|launch|postpone|need to|have to))|"
    rf"(?i:is it (?:worth|wise|time|better|a good idea))|(?i:do we (?:need|have) to))\s+"
    rf"(?P<body>[^?؟]{{2,400}})"
)
# "Will we open the office with USD 1,950,000?" asks for a decision, and is how "do we open"
# often comes back from Arabic. Without a cost it asks what is planned.
_COSTED_STEP = re.compile(
    rf"^(?:(?i:and|so|then|now)\s+)*(?:(?i:will|would)\s+{_WE}|"
    rf"(?i:are|is)\s+{_WE}\s+(?i:going\s+)?(?i:to))\s+"
    r"(?![^?؟]*\b(?i:on time|in time|on schedule|late)\b)"
    r"(?P<body>(?i:go ahead|proceed|expand|hire|recruit|open|invest|continue|launch|postpone|delay|"
    r"build|buy|purchase|acquire|lease|rent|install|upgrade|establish|set up|start|enter)\b"
    r"[^?؟]{2,400})"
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
    r"sales|sold|sell|selling|outsell|outsold|revenues?|turnover|orders?|bookings?|products?|"
    r"customers?|clients?|accounts?|regions?|markets?|net sales",
    "مبيعات", "مبيعاتنا", "ايرادات", "منتجات", "منتج", "منتجاتنا", "عملاء", "عملائنا", "عميل",
    "مناطق", "منطقه", "طلبات", "بعنا",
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
# Sales themselves, not only the customers or products they are about.
_SALES_FIGURE = _cue(
    r"sales|sold|revenues?|turnover", "مبيعات", "مبيعاتنا", "ايرادات", "ايراداتنا", "بعنا"
)


# "How much did Palm Trading buy": what a customer buys is a sale; what we buy is not.
_BOUGHT = re.compile(
    r"\b(?:did|does|has|have) (?!(?:we|our|us|i)\b)(?:[\w&.,'()-]+ ){1,6}?(?:buy|bought)\b"
    r"|\b(?:buys?|bought|buying) from us\b"
)
# Sales records, not only a word for whom or what they are about ("the product launch").
_SALES_RECORD = _cue(
    r"sales|sold|sells?|selling|revenues?|turnover|orders?|bookings?|buy(?:s|ing)?|bought",
    "مبيعات", "مبيعاتنا", "ايرادات", "ايراداتنا", "طلبات", "بعنا",
)  # fmt: skip
# What a document lays down, not what a record adds up.
_WRITTEN = _cue(
    r"polic(?:y|ies)|terms|rules?|procedures?|guidelines?|conditions|clauses?|process",
    "سياسه", "سياسات", "سياستنا", "سياساتنا", "شروط", "قواعد", "اجراءات", "بنود",
)  # fmt: skip
_PERFORMED = re.compile(
    r"\bhow (?:did|do|are|have|has|is|was|were) (?:we|the (?:company|business)|business|things) "
    r"(?:do|doing|done|perform\w*|go|going|far(?:e|ed|ing))\b"
    r"|(?<!\w)كيف كان (?:ال)?(?:اداء|اداؤنا|ادائنا)|(?<!\w)كيف (?:ادينا|كان اداؤنا)"
)

_BEST_PERIOD = re.compile(
    r"\b(?:best|worst|strongest|weakest|highest|lowest) (?:day|week|month|quarter|half|year)s?\b"
    r"|\b(?:day|week|month|quarter|half|year) (?:was|is|has been) (?:our |the )?"
    r"(?:best|worst|strongest|weakest|highest|lowest)\b(?=\W*$| (?:for|in|by|since)\b)"
    r"|(?<!\w)(?:افضل|اسوا|اعلي|ادني|اقوي|اضعف|اقل|اكثر) (?:يوم|اسبوع|شهر|ربع|نصف|عام|سنه)(?!\w)"
)

# Any of the business records or their work items.
_RECORDS = re.compile(
    "|".join(p.pattern for p in (_UNPAID, _INVOICE, _SETTLED, _SALES))
    + r"|\b(?:issues?|tickets?|tasks)\b|تذاكر|مهام|مشكلات",
    re.I,
)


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


def chooses(text: str) -> bool:
    """Whether a choice is asked for ("which plan should we choose?")."""
    return bool(_CHOOSE.search(text))


def intends(text: str) -> bool:
    """Whether a step is described that the employee means to take ("we plan to ...")."""
    return bool(_INTENDS.search(text))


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


def _step(main: str, costed: bool) -> re.Match[str] | None:
    """The step that ``main``, the first question, asks about."""

    return _STEP.search(main) or (_COSTED_STEP.search(main) if costed else None)


def read_options(text: str, costed: bool = False) -> list[str]:
    """The competing options the question itself names, or none. A reason, a trailing
    request, an amount, a date or an assumption is not an option. ``costed``: the employee
    gave a cost, in the text or beside it."""

    main = main_question(text)
    if m := _BETWEEN.search(main):
        found = [" ".join(_REQUEST.sub("", _REASON.sub(" ", m.group(g))).split()) for g in "ab"]
        return distinct(_shared_noun(found)) if all(_is_option(p) for p in found) else []
    if m := _step(main, costed):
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


# How a request is introduced, never what it asks for: "please show me", "can you list".
_INTRO = re.compile(
    r"^(?:(?:(?:please|kindly|hi|hello|ok(?:ay)?|so|and|now|also|then)[, ]+)"
    r"|(?:(?:can|could|would|will) you (?:please |kindly |also )?)"
    r"|(?:(?:i|we)(?: would|'d)? (?:want|need|like|wish)(?: you)?(?: to)? )"
    r"|(?:let(?:'s| us| me) )|(?:help (?:me|us)(?: to)? )"
    r"|(?:(?:show|give|tell|list|display|present|provide|get|find|fetch|see|view|know|identify|"
    r"name|state|share|send|calculate|compute|work out|check|report)(?: (?:me|us|management|them|"
    r"the (?:board|team|management|directors)))?(?: (?:with|about))? )"
    r"|(?:(?:من فضلك|لو سمحت|رجاء|ارجو|ممكن|هل يمكنك|هل يمكن|اريد|نريد|عايز|عاوز)[، ]+(?:ان )?)"
    r"|(?:(?:اعرض|اذكر|اعطني|اعطنا|اخبرني|اخبرنا|قل|هات|اظهر|قدم|بين|وضح)(?: (?:لي|لنا))? ))+"
)
_SUMMARISE = re.compile(
    r"^(?:summari[sz]e|recap|sum up|outline|describe|brief (?:me|us|the)|"
    r"(?:an? |the )?(?:[\w-]+ ){0,3}(?:summary|overview|brief(?:ing)?|recap|digest))\b"
    r"|^(?:لخص|لخصي|تلخيص|(?:ال)?ملخص|موجز|نبذه)(?!\w)"
)
_SAYS = re.compile(r"^what (?:do|does|did) .{1,60}? say\b")
_COUNTED = _cue(r"how much|how many", "كم")
# An order among records ("the top five customers"), not only what matters ("the main risks").
_SOFT_ORDER = re.compile(r"^(?:main|key|leading|most (?:important|relevant))\b")
# Asks what the policy says, not whether one request passes it.
_POLICY_TEXT = re.compile(
    r"^(?:what (?:is|are) )?(?:the |our )?(?:[\w-]+ ){0,4}(?:polic(?:y|ies)|rules?|tiers?|limits?|"
    r"thresholds?)\b|^(?:what (?:is|are) )?(?:the |our )?(?:maximum|max|highest|largest|most) |"
    r"^(?:what|which) discounts?\b(?!.*\bshould\b)|"
    r"^who (?:\w+ ){0,3}(?:approves?|signs?)\b.*discount"
    r"|^how (?:much|large|big|high) (?:of )?(?:a )?discount|^explain\b|"
    r"^(?:ما |ما هي |ما هو |اشرح )?(?:ال)?(?:سياسه|سياسات|سياستنا|قواعد|حدود)(?!\w)|"
    r"^(?:ما|ما هو) (?:اقصي|اعلي|اكبر) "
)
_ANY_PERCENT = re.compile(r"\d\s?(?:%|٪|per ?cent)|free months?|(?:شهر|اشهر) مجان")


def _by_cue(text: str) -> str | None:
    for pattern, operation in (
        (_RANK, "ranking"),
        (_COMPARE, "comparison"),
        (_FIGURE, "figure"),
        (_SUMMARY, "source_summary"),
    ):
        if pattern.search(text):
            return operation
    return None


def _summarised(body: str) -> str:
    """A summary, unless what it is asked to sum up is an order of records or an amount."""

    if any(n in ("jira", "slack", "google_docs", "documents", "policies") for n in _named(body)):
        return "source_summary"
    order = _RANK.search(body)
    if order and not _SOFT_ORDER.match(order.group(0)) and _RECORDS.search(body):
        return "ranking"
    return "figure" if _COUNTED.search(body) else "source_summary"


def _operation(
    main: str, text: str, kind: str, options: int, step: bool
) -> tuple[str, bool]:  # (operation, whether the words settled it)
    if options >= 2:
        return "choice", True
    body = _INTRO.sub("", main)
    if _SAYS.match(body):
        return "source_summary", True
    if _SUMMARISE.match(body):
        return _summarised(body), True
    if _WHY_FIRST.search(body):
        return "explanation", True
    if _WHAT_IF.search(main):
        return "scenario", True
    if (
        (kind == "policy" or _NAMED["policies"].search(body))
        and not step
        and _POLICY_TEXT.search(body)
        and not _ANY_PERCENT.search(text)
        and not _PERMITTED.search(body)
    ):
        return "source_summary", True
    if (
        (kind == "policy" and _POLICY.search(text))
        or _PERMITTED.search(main)
        or _STAFF_RULE.search(body)
    ):
        return "policy_check", True
    # "Should we stop selling the least successful product?" first needs the product; a step
    # that commits money stays a decision, whatever it also asks to be ranked.
    if step and (_MONEY_STEP.search(text) or not _RANK.search(text)):
        return "scenario", True
    if step:
        return "ranking", True
    # The first request decides; what is asked after it is secondary.
    for part in dict.fromkeys((asked.first_request(main), main)):
        if operation := _by_cue(part):
            if operation == "source_summary" and _CHOOSE.search(main):
                break
            return operation, True
    if _CHOOSE.search(main):
        return "choice", False
    if _WHY.search(main):
        return "explanation", True
    # Nothing in the first question settled it: a cue in the rest of the text may.
    if operation := _by_cue(text):
        return operation, True
    if _ADVICE.search(text) or _INTENDS.search(text):
        return "scenario", False
    return "source_summary", False


def _named(text: str) -> tuple[str, ...]:
    return tuple(k for k, p in _NAMED.items() if p.search(text))


@dataclass
class _Subjects:
    """What the requests of a question are about, each read on its own. A request for a
    measure no record here holds ("the budget of the receivables team") is only that."""

    owed: list[str] = field(default_factory=list)  # the requests about customers' invoices
    unpaid: bool = False  # ... about what is still open, not about what was settled
    sales: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    others: list[str] = field(default_factory=list)  # the measures (``asked.MEASURES``)


def _subjects(text: str, operation: str = "figure") -> _Subjects:
    numeric = operation in ("figure", "comparison", "ranking")
    out = _Subjects()
    for part in asked.clauses(text):
        if not numeric and _WRITTEN.search(part):
            continue
        measure = asked.other_measure(part)
        if measure:
            out.others.append(measure)
            continue
        money = asked.money_words(part)
        unpaid = bool(_UNPAID.search(money))
        out.unpaid = out.unpaid or unpaid
        if unpaid or _INVOICE.search(money) or _SETTLED.search(money):
            out.owed.append(money)
        elif (_SALES if numeric else _SALES_RECORD).search(money) or _BOUGHT.search(money):
            out.sales.append(part)
        if asked.about_issues(part):
            out.issues.append(part)
    return out


def _owed_gaps(
    operation: str, text: str, about: _Subjects, question: str, own: tuple[str, ...]
) -> list[str]:
    """What an answer from the open invoices alone leaves out."""

    gaps: list[str] = []
    ranked = operation == "ranking" or bool(_RANK.search(text))
    if operation in ("figure", "comparison"):
        plainly = [p for p in about.owed if not _RANK.search(p)]
        if any(asked.owed_part(p, own) for p in plainly):
            return ["owed_scope"]
    elif asked.names_someone(question, own) or any(
        asked.narrowed(p) or dates.beyond_today(p) if operation == "source_summary"
        else asked.limited(p)
        for p in about.owed
    ):  # fmt: skip
        return ["owed_scope"]
    if operation == "figure" and _SHARE.search(text):
        gaps.append("share")
    elif operation in ("figure", "comparison") and _SETTLED.search(text) and not about.unpaid:
        gaps.append("settled")
    elif operation in ("figure", "comparison") and not about.unpaid:
        return ["odoo_other"]  # every invoice, not only the open ones
    elif operation in ("figure", "comparison") and asks_overdue(text) and not _COUNT.search(text):
        gaps.append("overdue_amount")
    if ranked:
        gaps += asked.owed_order(question)[1]
    return gaps


def _sales_gaps(
    operation: str, text: str, parts: list[str], question: str, own: tuple[str, ...]
) -> list[str]:
    """What the company's net sales and orders of a period leave out."""

    gaps: list[str] = []
    if operation == "ranking" or _RANK.search(text):
        gaps.append("grouped_sales")
    if operation == "ranking":
        return gaps
    if operation == "figure" and _SHARE.search(text):
        gaps.append("share")
    if operation == "source_summary":
        partly = asked.names_someone(question, own) or any(asked.narrowed(p) for p in parts)
    else:
        partly = any(
            asked.sales_part(p, own) for p in parts if not _RANK.search(p) and not _ADVICE.search(p)
        )
    return [*gaps, "sales_scope"] if partly else gaps


def _from_records(
    operation: str,
    question: str,
    about: _Subjects,
    named: tuple[str, ...],
    own: tuple[str, ...],
    elsewhere: bool,
) -> tuple[list[str], list[str]]:
    """The invoices, sales and issues that hold what is asked, and what they leave out.
    ``elsewhere``: the question names a source that holds none of them."""

    text = plain(question)
    gaps: list[str] = []
    wanted = [n for n in named if n != "sales_reports"]
    if about.others and not about.owed:
        wanted = [n for n in wanted if n != "odoo"]
    if about.owed and not elsewhere:
        if "odoo" not in named:
            wanted.append("odoo")
        if "odoo" not in named or "sales_reports" in named:
            wanted.append("sales_reports")
            gaps.append("register_receivables")
        gaps += _owed_gaps(operation, text, about, question, own)
    # "Which customers owe the most" is not about sales, whatever customers buy.
    if about.sales or (not about.owed and not about.others and "sales_reports" in named):
        alone = not about.owed or any(_SALES_FIGURE.search(p) for p in about.sales)
        if elsewhere or not alone:
            pass
        elif "odoo" not in named or "sales_reports" in named or about.owed:
            wanted.append("sales_reports")
            gaps += _sales_gaps(operation, text, about.sales, question, own)
        elif _ORDERS.search(text):
            gaps.append("odoo_orders")
        elif operation in ("figure", "comparison", "ranking"):
            gaps.append("odoo_other")
    if about.issues and ("jira" in named or not named):
        wanted.append("jira")
        if operation == "ranking" and not about.owed:
            gaps.append("ranking")
        elif operation == "figure" and any(asked.issues_part(p) for p in about.issues):
            gaps.append("issues_scope")
    return wanted, gaps


def _evidence(
    operation: str,
    question: str,
    kind: str,
    named: tuple[str, ...],
    own: tuple[str, ...],
) -> tuple[list[str], list[str]]:
    """(the sources that can answer, what would need a calculation this brief lacks). A
    source is not relevant because it was selected: an amount is only taken from a record
    that holds the measure asked for."""

    text = plain(question)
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
    about = _subjects(text, operation)
    numeric = operation in ("figure", "comparison", "ranking")
    elsewhere = any(n in ("jira", "slack", "google_docs", "documents") for n in named)
    wanted, gaps = _from_records(operation, question, about, named, own, elsewhere)
    if not named and not wanted and not about.others:
        # A period and nothing else ("how did we do last quarter"): the dated records.
        best = _BEST_PERIOD.search(text)
        moved = operation == "explanation" and _COMPARE.search(text)
        dated = dates.named(question) and (
            operation == "comparison" or moved or _PERFORMED.search(text)
        )
        rest = _BEST_PERIOD.sub(" ", _PERFORMED.sub(" ", text))
        if (best or dated) and asked.general(rest, own):
            wanted.append("sales_reports")
            gaps += ["grouped_sales"] if best else []
    if numeric:
        gaps += about.others
    if "policies" in named:
        wanted.append("documents")  # a policy is a document
    if _TARGET.search(text) and operation == "comparison":
        wanted.append("documents")
        gaps.append("target")
    if numeric and wanted == ["odoo"] and not about.owed and not gaps:
        gaps.append("ranking" if operation == "ranking" else "odoo_other")
    if _DISCOUNT.search(text):
        kind = "policy"
    if not wanted or (about.others and not elsewhere):
        wanted += _unrecorded(operation, kind, about, asked.general(text, own))
        if numeric and not gaps:
            gaps.append("ranking" if operation == "ranking" else "no_figure")
    if operation == "explanation" and "documents" not in wanted:
        wanted.append("documents")  # a cause is only ever read, never inferred
    if "web_search" not in wanted:
        wanted.append("web_search")  # only ever read with a query the employee approved
    return wanted, gaps


def _unrecorded(operation: str, kind: str, about: _Subjects, general: bool) -> list[str]:
    """Where to look when no structured record holds what is asked: written sources."""

    if kind == "policy":
        return ["policies", "documents"]
    if operation in ("figure", "comparison") or (operation == "ranking" and about.others):
        return ["documents", "google_docs"]
    if operation in ("source_summary", "ranking") and general and not about.others:
        return ["documents", *CONNECTORS]  # "Summarize the current situation"
    return ["documents", "google_docs", "jira", "slack"]


def read_intent(
    question: str,
    kind: str,
    options: list[str],
    *,
    given: int = 0,
    priced: bool = False,
    costed: bool = False,
    own: tuple[str, ...] = (),
) -> Intent:
    """``kind``: the business category. ``options``: those the question names. ``given``:
    how many options the employee typed separately. ``priced``: a figure of money, or a
    percentage change, was supplied for this question. ``costed``: one of them is a cost.
    ``own``: the company's name, which never names a part of it."""

    main, text = main_question(question), " ".join(question.split())
    low_main, low = plain(main), plain(text)
    step = bool(_step(main, costed) or _STEP_AR.search(low_main))
    operation, clear = _operation(low_main, low, kind, max(len(options), given), step)
    if operation in FACT_OPERATIONS and (given or (priced and step)):
        operation = "scenario"
    named = _named(low)
    words = subject_words(question)
    known = bool(_RECORDS.search(low) or named or _DISCOUNT.search(low) or asked.other_measure(low))
    if not given and not priced:
        # "help", "Should we do it?" (nothing named) and "Riyadh office" (nothing asked).
        # "Sales in Q1 2030" and "Compare Q1 2026 with Q1 2025" name the figure by its dates.
        dated = dates.named(question)
        named_it = (known and (clear or dated)) or (operation == "comparison" and dated)
        nothing_named = words < 2 and not named_it
        nothing_asked = words < 3 and not known and not clear and operation == "source_summary"
        if nothing_named or nothing_asked:
            return Intent("clarify", named=named)
    wanted, gaps = _evidence(operation, question, kind, named, own)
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
    """Whether it asks for overdue invoices; an overdue task is not one."""

    return bool(_OVERDUE.search(asked.money_words(plain(question))))


def asks_issues(question: str) -> bool:
    """Whether it asks for open issues or tasks themselves."""

    return asked.about_issues(plain(question))


def asks_sales(question: str) -> bool:
    """Whether one of its requests is for sales, not for what is unpaid."""

    return any(_SALES_FIGURE.search(p) for p in _subjects(plain(question)).sales)


_GIVEN = re.compile(
    r"\b(?:given|after|based on|considering|because|since|now that|following|if)\b|"
    r"(?<!\w)(?:بعد|بناء على|بناءً على|نظرا|لان|لأن)(?!\w)",
    re.I,
)


def about_figures(question: str) -> str:
    """The question without what it asks to do next, or the step it weighs: "next quarter"
    in "what should we do next quarter" is no date of the sales it compares."""

    kept = []
    for part in asked.clauses(question):
        low = plain(part)
        if _ADVICE.search(low):
            continue
        if _STEP.search(part) or _STEP_AR.search(low):
            given = _GIVEN.search(part)
            if given is None:
                continue
            part = part[given.end() :]  # noqa: PLW2901 - the figures the step rests on
        kept.append(part)
    return ". ".join(kept)


def asks_order(clause: str) -> bool:
    """Whether the request is for an order ("the top five customers", "our best month")."""

    return bool(_RANK.search(text := plain(clause)) or _BEST_PERIOD.search(text))


def best_period(text: str) -> str:
    """ "best month" in "What was our best month?", else nothing. ``text`` is ``plain``."""

    found = _BEST_PERIOD.search(text)
    return found.group(0) if found else ""


def about_sales(clause: str, operation: str) -> bool:
    """Whether one request of the question (``plain``) is about what was sold."""

    return bool(_subjects(clause, operation).sales)


def asks_orders(question: str) -> bool:
    """Whether the count of orders is asked for."""

    text = plain(question)
    if _ORDERS.search(text) and _COUNT.search(text):
        return True
    return bool(_ORDERS_ALONE.search(text) and not _ORDER_VALUE.search(text))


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
    "about_figures",
    "about_sales",
    "asks_budget",
    "asks_issues",
    "asks_order",
    "asks_orders",
    "asks_overdue",
    "asks_sales",
    "best_period",
    "distinct",
    "grounded_options",
    "main_question",
    "plain",
    "read_intent",
    "read_options",
    "stems",
    "subject_words",
]
