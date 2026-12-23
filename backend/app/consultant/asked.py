"""What a factual question measures, for which part of the business and in which order.

A brief can state three things from structured records: what customers owe (Odoo), the
company's net sales and orders for a period, and the state of the issues Jira returned.
These rules say when a question asks for something else (what was spent, a budget, one
customer, an order by amount), so that a total that happens to be available is never given
as its answer. They only decline; the calculations themselves are not done here.
"""

from __future__ import annotations

import re

from app.consultant import dates
from app.consultant.words import arabic, bare, cue, leftover, plain

# -- outstanding work is not outstanding money ---------------------------------------------------

_JIRA_WORK = r"issues?|tickets?|tasks?|bugs?|action (?:items?|points?)|problems?|stories|epics?"
_WORK = (
    rf"{_JIRA_WORK}|actions?|approvals?|requests?|questions?|risks?|deliver(?:y|ies|ables?)|"
    r"shipments?|milestones?|projects?|matters?|decisions?|applications?|vacanc(?:y|ies)|"
    r"positions?|orders?|leave|holidays?"
)
_WAITING = r"outstanding|overdue|late|open|unsettled|unresolved|pending|delayed"
_NOT_MONEY = (
    r"(?!(?:\w+ )?(?:invoices?|payments?|amounts?|balances?|receivables?|debts?|bills?|sales)\b)"
)
_AR_JIRA_WORK = "مشكلات|مشاكل|مشكله|مهام|مهمات|مهمه|تذاكر|تذكره|قضايا"
_AR_WORK = f"{_AR_JIRA_WORK}|موافقات|مشاريع|مخاطر|اسئله|شحنات|طلبات|قرارات"
_AR_WAITING = r"(?:ال)?(?:مفتوحه|متاخره|معلقه|قائمه|عالقه|متبقيه)"


def _waiting(work: str, ar_work: str) -> re.Pattern[str]:
    return re.compile(
        rf"\b(?:{_WAITING})\s+{_NOT_MONEY}(?:(?!and\b|or\b)[\w-]+\s+){{0,2}}?(?:{work})\b"
        rf"|\b(?:{work})\b(?:\s+(?:that|which|in|on|jira|we|have|has|are|is|were|remain|still|"
        rf"currently|now|left)){{0,5}}\s+(?:{_WAITING})\b"
        rf"|(?<!\w)[وفبلك]?(?:ال|لل)?(?:{ar_work})\s+(?:(?:التي|اللي|ما|زالت|لا|تزال|في|جيرا)\s+)"
        rf"{{0,4}}{_AR_WAITING}(?!\w)",
        re.I,
    )


_OPEN_WORK = _waiting(_WORK, _AR_WORK)
_OPEN_ISSUES = _waiting(_JIRA_WORK, _AR_JIRA_WORK)
_ISSUES = cue(
    r"issues?|tickets?|tasks|bugs?|sprints?|backlog|action items?", "تذاكر", "مهام", "المهمات"
)


def about_issues(text: str) -> bool:
    return bool(_ISSUES.search(text) or _OPEN_ISSUES.search(text))


def money_words(text: str) -> str:
    """``text`` without the work that is "outstanding" or "overdue": what is left may still
    speak of money owed."""

    return _OPEN_WORK.sub(" ", text)


# -- measures that no structured record here holds -----------------------------------------------

_OTHERS = (
    r"suppliers?|vendors?|creditors?|lenders?|banks?|landlords?|contractors?|staff|employees|"
    r"authorit(?:y|ies)|government"
)
_PAYABLE = re.compile(
    r"\b(?:do|does|did|must|should) (?:we|the company) (?:still |currently |now )?owe\b"
    r"|\bwe (?:still |currently |now )?owe\b|\bpayables?\b|\bloans?\b|\bliabilit(?:y|ies)\b"
    r"|\bborrow(?:ed|ings?)\b|\bour (?:own |total |outstanding )*debts?\b"
    r"|\bdebts? (?:do|does|did) (?:we|the company)\b"
    r"|\b(?:owed?|owing|due|payable|unpaid|outstanding|overdue|open|bills?|invoices?|balances?|"
    rf"debts?|payments?)\b[^.?;]{{0,40}}\b(?:{_OTHERS})\b"
    rf"|\b(?:{_OTHERS})\b[^.?;]{{0,40}}\b(?:owed?|unpaid|outstanding|overdue|invoices?|bills?|"
    r"balances?|payments?)\b"
    rf"|{arabic('ندين', 'موردين', 'موردون', 'دائنين', 'قروض', 'قرض', 'ديوننا', 'التزاماتنا')}"
)
_NOT_THEIRS = r"(?<!customers )(?<!customer )(?<!clients )(?<!client )"
# In this order; the first that fits is what the clause measures, whatever it is about
# ("the budget of the receivables team" is a budget).
_MEASURES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("budget_figure", cue(r"budget\w*", "ميزانيه", "ميزانيات", "ميزانيتنا", "موازنه")),
    ("profit", cue(
        r"profit\w*|margins?|ebitda|earnings|net income|loss(?:es)? (?:do|did|made)",
        "ربح", "ارباح", "ارباحنا", "ربحيه", "هامش", "هوامش",
    )),
    ("spending", cue(
        rf"{_NOT_THEIRS}(?:spend|spent|spending|purchases?)|expenditures?|expenses?|costs?|"
        r"(?:did|do|does|have|has|had|must|should) (?:we|the company) (?:pay|paid)|"
        r"we (?:have |had )?(?:pay|paid)|payroll|salar(?:y|ies)|wages?|overheads?|procurement|"
        r"prices?|fees?",
        "انفقنا", "انفق", "ننفق", "انفاق", "انفقت", "صرفنا", "نصرف", "صرف", "مصروفات", "مصاريف",
        "نفقات", "تكلفه", "تكاليف", "كلفه", "رواتب", "اجور", "دفعنا", "ندفع", "سعر", "اسعار",
        "مشتريات",
    )),
    ("payables", _PAYABLE),
    # A count of people, not a rule about them ("how many vacation days do employees get").
    ("people", re.compile(
        r"\bhead ?count\b|\bworkforce\b|\bstaff(?:ing)? (?:levels?|numbers?|size)\b|"
        r"\b(?:how many|number of|count of)\s+(?:(?!do\b|does\b|did\b|can\b|may\b)[\w-]+\s+){0,3}?"
        r"(?:employees?|staff|people|personnel|workers?|hires|vacanc(?:y|ies))\b"
        r"|(?<!\w)(?:كم|عدد)\s+(?:عدد\s+)?(?:ال)?(?:موظف|موظفا|موظفين|موظفون|موظفينا|عاملين|عماله)(?!\w)"
    )),
    ("cash", cue(
        r"cash(?! (?:collected|received|in from|from|paid))|bank balances?|in the bank|"
        r"liquidity|runway", "نقديه", "نقد", "سيوله", "البنك",
    )),
    ("average", cue(r"averages?|mean|median", "متوسط", "المتوسط")),
)  # fmt: skip
MEASURES = (*(key for key, _ in _MEASURES), "no_figure")


def other_measure(clause: str) -> str | None:
    """What the clause measures when neither sales nor receivables hold it."""

    return next((key for key, pattern in _MEASURES if pattern.search(clause)), None)


# Says which figure is meant, not what it is about.
_WHICH = cue(r"approved|official|planned|allocated|annual|available", "معتمده", "المعتمد", "مخصصه")


_EXPECTED_COST = cue(r"costs?|price", "تكلفه", "تكاليف", "تكلف", "كلفه", "سعر")
_SPENT = cue(r"spen[dt]|spending|paid|pay", "انفقنا", "ننفق", "انفاق", "صرفنا", "دفعنا")


def asks_estimate(question: str) -> bool:
    """Whether it asks what something costs, which a priced plan answers; not what was spent."""

    text = plain(question)
    return bool(_EXPECTED_COST.search(text) and not _SPENT.search(text))


def states_measure(key: str, question: str, passage: str) -> bool:
    """Whether a passage gives that measure with a number, about the same subject: every
    name in the question, and at least half of the other words that say what it is about."""

    text = plain(passage)
    pattern = dict(_MEASURES).get(key)
    if not re.search(r"\d", text) or (pattern and not pattern.search(text)):
        return False
    asked = _WHICH.sub(" ", plain(question))
    about = {bare(w)[:5] for w in subject(pattern.sub(" ", asked) if pattern else asked)}
    there = {bare(w)[:5] for w in _LETTERS.findall(text)}
    names = {bare(w)[:5] for w in _names(question)}
    return names <= there and 2 * len(about & there) >= len(about)


_LETTERS = re.compile(r"[^\W\d_]{2,}")


# -- one question, several requests --------------------------------------------------------------

_BASIS = re.compile(
    r"^(?:given|based on|considering|looking at|from|in light of|in view of|according to|using|"
    r"with|بناء علي|نظرا|حسب|وفقا)\b"
)
_NEXT = re.compile(
    r"[.;?؟!]\s+|(?:\s*[,،])?\s+(?:and|but|then|also)\s+(?:also\s+)?(?=(?:who|whom|which|what|why|how|"
    r"where|when|whether|should|show|list|tell|give|compare|rank|explain|recommend|is|are|did|do|"
    r"does)\b)|[,،]\s*(?=(?:who|whom|which|what|why|how|should|compare|rank)\b)"
    r"|(?:\s*[,،])?\s+و(?=(?:من|ما|ماذا|كم|[اأ]ي|لماذا|ليه|كيف|هل|بمن|اعرض|قارن|رتب)(?!\w))",
    re.I,
)


def clauses(text: str) -> list[str]:
    """The separate requests of a question ("how much is open, and who should we call")."""

    return [part.strip(" ,،.?؟") for part in _NEXT.split(text) if part.strip(" ,،.?؟")]


def first_request(text: str) -> str:
    """The first of them, or all of the text when it opens with what it is based on."""

    parts = clauses(text)
    return text if len(parts) < 2 or _BASIS.match(parts[0]) else parts[0]


# -- the part of the business it asks about ------------------------------------------------------


def _word_set(text: str) -> frozenset[str]:
    return frozenset(text.split())


_COMMON = _word_set(
    """
    the an of to in on for with and or our we us is are be was were been being it its this
    that these those as at by from into than then about do does did done has have had having
    can could may might will would shall should must not yes all any each every some other
    both either there here what which who whom whose how much many when where why whether if
    total totals overall sum amount amounts figure figures number numbers count value values
    worth current currently now today right still remain remains remaining left yet so far
    exactly approximately roughly nearly according explain explained without guess guessing
    speculate speculating speculation came come comes company business firm whole entire combined
    altogether together please kindly show list give tell display present provide get find see
    view know report state say says my me you your they their them he she want need like let
    help calculate work out check name share send mean equal same actual actually verified net
    money percentage percentages percent per cent proportion part parts too also just only
    very really sharply suddenly significantly slightly strongly badly well over during
    throughout within go goes going gone went meet meeting met hit hitting miss missed missing
    target targets goal goals quota quotas high low big small large good bad compare compared
    comparing comparison versus vs difference differences between change changed changes
    changing grow grew grown growing growth rise rose risen rising fall fell fallen falling
    drop dropped dropping decline declined declining increase increased increasing decrease
    decreased decreasing improve improved improving higher lower more less up down trend
    trends flat stable steady stayed staying better worse stronger weaker beat exceed exceeded
    reach reached happen happened
    happening recent recently latest update updates situation status summary summarise
    summarize overview brief briefing recap short quick usd eur egp gbp sar aed kwd qar
    dollars euros period periods time times date dates quarter quarters quarterly half month
    months year years week day كم ما ماذا من في علي عن الي ان لو ام او كيف هل هو هي هذا هذه
    ذلك التي الذي كل بلغ بلغت كان كانت يبلغ تبلغ اجمالي مجموع مبلغ مبالغ قيمه نسبه حصه عدد
    رصيد ارصده لدينا لنا عندنا شركه شركتنا الان حاليا حتي صافي صافيه مقدار حجم اعرض اذكر اعطني
    اخبرني قل لي قارن مقارنه مقابل بين فرق تغير تغيرت تغيرات زاد زادت زياده ازدادت ارتفع
    ارتفعت ارتفاع انخفض انخفضت انخفاض نمت نمو نما تراجع تراجعت لماذا ليه لما سبب اسباب ملخص
    لخص نظره عامه حاله وضع خلال منذ عام سنه شهر ربع نصف يوم اسبوع فتره فترات مع هناك تم ايه اي
    حسب فضلك
    """
)
_SALES_WORDS = _COMMON | _word_set(
    """
    sales sale sold sell selling outsell outsold revenue revenues turnover orders order ordered
    bookings booked made make making generate generated bring brought earn earned achieve
    achieved took
    take performance perform performed performing results result records record recorded
    register data database customers clients customer's products items goods buyers buy bought
    purchase purchased spend spent place placed receive received got won مبيعات مبيعاتنا
    مبيعاتها بعنا باع ايرادات ايراد ايراداتنا طلبات طلبيات عملاء عملائنا العملاء منتجات
    منتجاتنا سجل سجلات بيانات تقارير اداء نتائج حققنا حققت
    """
)
_OWED_WORDS = _COMMON | _word_set(
    """
    unpaid outstanding overdue open owed owe owes owing receivable receivables late payment
    payments pay paid paying past due unsettled collection collections collect collected debt
    debts debtor debtors customer customers client clients account accounts invoice invoices
    invoiced billed balance balances settled received credit note notes refund refunds odoo
    system systems erp books posted sales revenue register records record data settle يدين
    يدينون تدين مدين مدينون مدينين مديونيه مديونيات سداد دفع تاخر تاخير تاخرا متاخر متاخره
    متاخرات مستحق مستحقه مستحقات ديون دين تحصيل مفتوح مفتوحه غير مسدد مسدده مدفوع مدفوعه
    مدفوعات فواتير فاتوره عملاء عميل عملائنا زبائن اودو نظام محصل محصله مبيعات سجل سجلات
    """
)
_GROUPS = (
    r"customers?|clients?|accounts?|products?|items?|skus?|regions?|countr(?:y|ies)|cit(?:y|ies)|"
    r"markets?|branch(?:es)?|channels?|segments?|categor(?:y|ies)|sellers?|reps?|departments?|"
    r"invoices?|teams?"
)
_AR_GROUPS = (
    "عميل|عملاء|منتج|منتجات|منطقه|مناطق|فرع|فروع|دوله|دول|مدينه|مدن|فئه|فئات|قناه|سوق|اسواق"
)
# "by region", "per customer", "how many customers", "customer Larkspur".
_BROKEN_DOWN = re.compile(
    rf"\b(?:by|per|each|every|across|broken down by|split by)\s+(?:the |our )?(?:{_GROUPS})\b"
    rf"|\b(?:how many|number of|count of)\s+(?:\w+\s+){{0,2}}?(?:customers?|clients?|accounts?|"
    r"debtors?|products?|regions?|countr(?:y|ies)|units?|items?)\b"
    rf"|(?<!\w)(?:حسب|لكل|كل)\s+(?:ال)?(?:{_AR_GROUPS})(?!\w)"
    r"|(?<!\w)عدد\s+(?:ال)?(?:عملاء|منتجات|وحدات|مناطق|عميل)(?!\w)"
)
_LIMIT = re.compile(
    r"\b(?:over|above|below|under|more than|less than|at least|at most|up to|older than|"
    r"longer than|exceed\w*|between)\s+"
    r"(?:(?:usd|eur|egp|gbp|sar|aed|kwd|qar)\s?|[$€£])?\d|(?<!\w)(?:فوق|تحت|اكثر من|اقل من)\s+\d"
)
_CAUSE = re.compile(
    r"\b(?:after|following|because|due to|despite|although|when|while|if)\b.*$|\bsince the\b.*$"
)


def _own(names: tuple[str, ...]) -> frozenset[str]:
    return frozenset(w for n in names for w in plain(n).split())


def sales_part(
    clause: str, names: tuple[str, ...] = (), known: frozenset[str] = frozenset()
) -> bool:
    """Whether the clause asks for sales of only a part of the company, or for a measure of
    sales the brief does not state. ``names``: the company's own name, never a part of it.
    ``known``: further words that a checked query has accounted for."""

    text = dates.without(_CAUSE.sub(" ", clause))
    return bool(
        _BROKEN_DOWN.search(text) or _LIMIT.search(text)
        or leftover(text, _SALES_WORDS | _own(names) | known)
    )  # fmt: skip


def order_part(clause: str, names: tuple[str, ...], known: frozenset[str]) -> bool:
    """The same for an order of customers, products or places."""

    text = dates.without(clause)
    return bool(_LIMIT.search(text) or leftover(text, _SALES_WORDS | _own(names) | known))


def owed_part(clause: str, names: tuple[str, ...] = ()) -> bool:
    """Whether the clause asks what one customer owes, or for a period or a limit: the open
    total covers every customer and the last 365 days."""

    return bool(
        _BROKEN_DOWN.search(re.sub(r"\binvoices?\b", " ", clause)) or _LIMIT.search(clause)
        or dates.beyond_today(clause)
        or leftover(dates.without(clause), _OWED_WORDS | _own(names))
    )  # fmt: skip


def limited(text: str) -> bool:
    """Whether it asks only for records beyond a limit ("more than 30 days late")."""

    return bool(_LIMIT.search(dates.without(text)))


def narrowed(text: str) -> bool:
    """Whether it asks for a limit or a breakdown ("by region", "per customer")."""

    return limited(text) or bool(_BROKEN_DOWN.search(re.sub(r"\binvoices?\b", " ", text)))


def _names(question: str, own: tuple[str, ...] = ()) -> set[str]:
    """The capitalised words that are not among the words these questions are asked with."""

    text = question.replace("\u2019", "'")
    found = set(re.findall(r"(?<=[\s(\"'\u201c])[A-Z][A-Za-z&-]+", text))
    if len(re.findall(r"\b[a-z]{2,}", text)) <= len(found):
        return set()  # a title or a shout: capitals say nothing
    known = _SALES_WORDS | _OWED_WORDS | _own(own) | {"i", "jira", "slack", "google", "docs"}
    return leftover(dates.without(" ".join(w.lower() for w in found)), known)


def names_someone(question: str, own: tuple[str, ...] = ()) -> bool:
    """Whether it names a customer, a place or a product."""

    return bool(_names(question, own))


# How a question weighs its subject, and how it speaks of work and decisions.
_WEIGHED = _COMMON | _word_set(
    """
    top main key major biggest largest highest most least best worst important urgent critical
    priority priorities prioritise prioritize attention focus deserve deserves first next going
    اهم اكبر اعلي ابرز اولويه اولويات
    """
)
_ASKED_WITH = _WEIGHED | _word_set(
    """
    decide decided decision decisions discuss discussed discussion discussions agreed mention
    mentioned conversation delayed delay delays late open outstanding pending people someone anyone
    think believe learned concerning regarding related behind
    قرار قرارات قررنا مناقشات نقاشات ناقشنا قيل قال تاخر تاخير
    """
)


def subject(text: str, names: tuple[str, ...] = ()) -> set[str]:
    """The words that say what a question is about, without how it asks and when."""

    return leftover(dates.without(text), _ASKED_WITH | _own(names))


def general(text: str, names: tuple[str, ...] = ()) -> bool:
    """Whether it asks about everything ("the current situation", "what to focus on")."""

    return not leftover(dates.without(text), _WEIGHED | _own(names))


def on_subject(question: str, passage: str) -> bool:
    """Whether a record found without being named speaks of what the question is about: one
    of its names, or without any, one of its other words. The measure itself is not one of
    them: every budget is called a budget. A general question has none."""

    text = plain(question)
    measure = dict(_MEASURES).get(other_measure(text) or "")
    about = _names(question) or subject(measure.sub(" ", text) if measure else text)
    there = {bare(w)[:5] for w in _LETTERS.findall(plain(passage))}
    return not about or bool({bare(w)[:5] for w in about} & there)


# -- the order it asks for -----------------------------------------------------------------------

_BY_AMOUNT = re.compile(
    r"\b(?:largest|biggest|highest|greatest|smallest|lowest)\b"
    r"(?!\s+(?:priorit\w+|delays?|age|(?:number of )?(?:overdue )?days|urgency))"
    r"|\bby (?:the |their |its )?(?:[\w-]+ ){0,2}(?:amounts?|values?|balances?|size)\b"
    r"|\band (?:by )?(?:amount|value|balance|size)\b"
    r"|\bow(?:e|es|ing|ed)\b[^.?;]{0,25}\b(?:most|more|least)\b"
    r"|\bmost\b[^.?;]{0,12}\b(?:money|owed|outstanding|unpaid|indebted|debt)\b"
    r"|\bmost valuable\b|\bhighest[- ]value\b"
    r"|(?<!\w)[وفبل]?(?:ال)?(?:اكبر|اعلي|اصغر|اضخم|ادني|اقل)(?!\w)(?!\s+(?:\w+\s+){0,2}(?:ال)?(?:تاخير|"
    r"تاخرا|اولويه|مده))|حسب\s+(?:ال)?(?:مبلغ|قيمه|رصيد|حجم)|(?<!\w)(?:ال)?(?:مديونيه|مديونيتهم)(?!\w)"
)
_TOP = re.compile(r"\btop\b")
_LATE = cue(
    r"overdue|late|past due|delay\w*", "متاخره", "متاخرات", "متاخر", "تاخير", "تاخرا"
)  # fmt: skip
_BY_DAYS = re.compile(
    r"\blongest\b|\b(?:most|days) overdue\b|\bby (?:the )?(?:number of )?(?:days|delay|age)\b|"
    r"\b(?:largest|biggest|highest|greatest)\s+(?:delay|age|(?:number of )?(?:overdue )?days)"
    r"|(?<!\w)(?:ال)?اطول(?!\w)|(?<!\w)(?:ال)?اكثر\s+تاخ|حسب\s+(?:عدد\s+)?(?:ال)?(?:ايام|تاخير|مده)"
)
# The invoices read from Odoo do not say whose they are.
_CUSTOMERS = cue(
    r"customers?|clients?|accounts?|debtors?|buyers?|payers?", "عملاء", "عميل", "زبائن", "عملائنا"
)
_BY_DATE = re.compile(r"\b(?:oldest|earliest)\b|(?<!\w)(?:ال)?اقدم(?!\w)")
_REVERSED = re.compile(
    r"\bleast (?:overdue|late|delayed|urgent|important)\b|\b(?:newest|most recent(?:ly)?|latest|"
    r"shortest)\b|(?<!\w)(?:ال)?(?:احدث|اقصر)(?!\w)|(?<!\w)(?:ال)?اقل\s+(?:\w+\s+){0,2}(?:ال)?"
    r"(?:تاخير|تاخرا)"
)


def owed_order(question: str) -> tuple[bool, tuple[str, ...]]:
    """(whether an order by days overdue answers it, the orders it asks for that are not
    worked out). A plain "who first" is answered by days overdue; an amount, a customer's
    total or the reverse order is not."""

    text = plain(question)
    late = bool(_LATE.search(text))
    if _REVERSED.search(text):
        return False, ("ranking",)
    if _BY_AMOUNT.search(text) or (_TOP.search(text) and not late):
        return bool(_BY_DAYS.search(text)), ("owed_ranking",)
    if _BY_DATE.search(text) and not late:
        return True, ("owed_age",)
    if _CUSTOMERS.search(text) and not _INVOICES.search(text):
        return True, ("owed_customers",)
    return True, ()


_INVOICES = cue(r"invoices?|bills?", "فواتير", "فاتوره")


# -- the issues it asks for ----------------------------------------------------------------------

_ISSUE_PART = cue(
    r"closed|resolved|completed|finished|done|created|raised|opened|reported|assigned|blocked|"
    r"blockers?|critical|high|by|per|each|average",
    "المغلقه", "مغلقه", "المحلوله", "الحرجه", "لكل", "حسب",
)  # fmt: skip


def issues_part(clause: str) -> bool:
    """Whether it asks for other issues than the open ones Jira returned."""

    return bool(_ISSUE_PART.search(clause)) or dates.beyond_today(clause)


__all__ = [
    "MEASURES",
    "about_issues",
    "asks_estimate",
    "clauses",
    "first_request",
    "general",
    "issues_part",
    "limited",
    "money_words",
    "names_someone",
    "narrowed",
    "on_subject",
    "order_part",
    "other_measure",
    "owed_order",
    "owed_part",
    "sales_part",
    "states_measure",
    "subject",
]
