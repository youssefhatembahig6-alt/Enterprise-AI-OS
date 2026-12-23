"""Which of the costs an employee gives name alternatives to choose between.

A question that asks which plan to choose does not turn its figures into plans: "walls" and
"roof" can both be costs of the same one. So the name of a cost becomes an option only when the
employee's own words show that it competes with another, and a name that nothing is known about
stays a cost, whatever it is. What shows it:

* the words join the names as alternatives ("Delta or Orion", "our options are ...", "which of
  these");
* each name says it is one of the things to choose: an option or a plan, what the question asks
  for ("which roof": "steel roof", "tile roof"), or an offer when a supplier is chosen;
* the names are versions of the one thing asked about ("full plan" and "phased plan").

What the employee says about them comes first. Costs that are needed together, or are parts or
revisions of one plan, never compete, whatever they are called (``together``). Costs that are not
joined as alternatives compete only while nothing else is said about them, or when it is said that
one may be taken (``said``)."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal, NamedTuple

from app.consultant import amounts
from app.consultant.intent import main_question
from app.consultant.words import ARABIC, bare, cue, plain

# Two versions of one thing: "Full plan" and "Phased plan".
VERSION = cue(
    r"full|phased|staged|gradual|partial|complete|reduced|limited|"
    r"small(?:er)?|medium|large[r]?|basic|standard|premium|minimal|lite|pilot",
    "كامل", "كامله", "مرحلي", "مرحليه", "تدريجي", "تدريجيه", "جزئي", "جزئيه", "صغير", "كبير",
    "صغيره", "كبيره",
)  # fmt: skip
# Which figure for one thing it is: "original" and "current", "low" and "high" estimates of a
# cost are not two costs, and not two things to choose between.
_BOUND = (
    r"low(?:er|est)?|high(?:er|est)?|best|worst|case|likely|optimistic|pessimistic|maximum|max|"
    r"estimates?|estimation|figures?|"
    r"(?:first|second|third|initial)(?= (?:\w+ )*(?:estimates?|figures?|quotes?|quotations?)\b)"
)
_BOUND_AR = ("ادني", "اعلي", "اقصي", "تقدير", "تقديري", "تقديريه", "رقم", "حاله", "اسوا", "افضل")
BOUND = cue(_BOUND, *_BOUND_AR)
ESTIMATE = cue(
    r"original|current|planned|actual|previous|prior|earlier|revised|updated|latest|corrected|"
    rf"correction|final|{_BOUND}",
    "اصلي", "اصليه", "حالي", "حاليه", "مخطط", "مخططه", "فعلي", "فعليه", "سابق", "سابقه", "معدل",
    "معدله", "محدث", "محدثه", "نهائي", "نهائيه", *_BOUND_AR,
)  # fmt: skip
# One side of what a cost may be, or a figure that no longer holds: never the cost by itself.
ONE_SIDED = cue(
    r"low(?:er|est)?|high(?:er|est)?|best|worst|optimistic|pessimistic|maximum|max|previous|prior|"
    r"earlier|initial",
    "ادني", "اعلي", "اقصي", "سابق", "سابقه", "اسوا", "افضل",
)  # fmt: skip
# What holds a whole choice: "Phased plan", "Option A", "the second offer".
CONTAINER = cue(
    r"plans?|options?|alternatives?|scenarios?|proposals?|offers?|quotes?|quotations?|bids?|"
    r"approach|choice|versions?|programmes?|programs?|projects?|initiative|expansion|"
    r"roll-?out|launch|new|one",
    "خطه", "خيار", "بديل", "عرض", "مقترح", "نسخه", "توسع", "جديد", "جديده",
)  # fmt: skip
_ENTIRE = cue(r"full|complete", "كامل", "كامله")
# The same, said of a plan or an offer: "old plan" and "new plan", but not "old depot".
EARLIER = cue(r"old|new|initial|draft|amended|adjusted|modified|former", "قديم", "قديمه", "جديد",
               "جديده", "اولي", "اوليه", "مبدئي", "مبدئيه")  # fmt: skip
_NOUNS = {
    # Taking one leaves the others, whatever they are called.
    "option": r"options?|alternatives?|scenarios?|choices?|خيار(?:ات)?|بديل|بدائل|سيناريو",
    "plan": r"plans?|versions?|approach(?:es)?|خطه|خطط|نسخه",
    "place": r"sites?|locations?|موقع|مواقع",
    "offer": r"offers?|quotes?|quotations?|bids?|tenders?|proposals?|عرض|عروض|عطاء|مقترح",
}
_GIVER = re.compile(
    r"suppliers?|vendors?|providers?|contractors?|bidders?|compan(?:y|ies)|firms?|agenc(?:y|ies)|"
    r"partners?|sellers?|manufacturers?|dealers?|مورد|موردين|مقاول|شركه|مزود|شريك|بائع"
)
_PRICE_WORD = cue(
    r"the|our|total|overall|estimated|expected|costs?|prices?|amounts?|expenses?|of|is|at|"
    r"an?(?= \w\w)",
    "تكلفه", "سعر", "اجمالي", "اجماليه", "قيمه",
)  # fmt: skip
_MARK = re.compile(r"[a-z\u0621-\u064a]|\d{1,2}|one|two|three|i{2,3}|iv")  # "Plan A", "Offer 2"
_FROM = frozenset({"from", "by", "with", "without", "من", "بدون"})
_LINKS = _FROM | {"for", "in", "on", "to", "and", "or"}
_BUYS = cue(r"buy|purchase|order|acquire", "نشتري", "شراء")
_GIVEN = cue(r"offers?|bids?|tenders?", "عرض", "عطاء")


def _split(label: str) -> tuple[str, list[str]]:
    """(what a name says the thing is, what tells it apart): "steel roof" is a roof, "roof
    steel" is steel, "quote for walls" is neither of two quotes for one thing."""

    words = _PRICE_WORD.sub(" ", plain(label)).split()
    if len(words) < 2:
        return "", []
    if ARABIC.search(words[0]) or _MARK.fullmatch(words[1]) or words[1] in _FROM:
        return bare(words[0]), words[1:]
    return ("", []) if _LINKS & set(words) else (words[-1], words[:-1])


_ASKED = re.compile(
    r"\bwhich (?:one )?(?:of (?:these|those|them|the)(?: following| two| three| four)? )?"
    r"(?P<np>[^?؟,:;]*?)(?= (?:should|shall|do|does|did|is|are|would|will|can|could|must|for|of|"
    r"in|to|suits?|fits?|makes?|gives?)\b|[?؟,:;]|$)"
    r"|(?<!\w)(?:اي|ايه) (?:من (?:هذه |هذين |هؤلاء )?)?(?P<ar>\w+)"
)
_POINTS = re.compile(
    r"\bwhich (?:one )?of (?:these|those|them|the (?:following|two|three|four))"
    r"(?= (?:should|shall|do|does|is|are|would|will|can|could|must)\b|\s*[?؟,:]|$)"
    r"|\bbetween (?:these|them|the (?:two|following))(?=\s*(?:[?؟.,:]|$))"
    r"|(?<!\w)(?:ايهما|ايهم|ايها|اي (?:منهما|منها|منهم)|اي مما يلي|اي من (?:التالي|الاتي))(?!\w)"
)
_LISTS = re.compile(
    r"\b(?:options|alternatives|choices|candidates|finalists|bidders)(?: (?:are|include))?\s*:?\s+"
    r"(?:either |the |an? )?$|(?<!\w)(?:ال)?(?:خيارات|بدائل)(?: (?:هي|هما))?\s*:?\s+$"
)
_GLUE = r"(?:(?:the|an?|for|at|with|by|to|in|on|take|choose|buy|either|¤)\s+)*"
_OR = re.compile(rf"[\s,;:()¤]*\s(?:or|vs\.?|versus|او|ام)\s+{_GLUE}")
_THEN = re.compile(rf"[\s:()¤]*[,،]\s*{_GLUE}")
_AND = re.compile(rf"[\s:()¤]*\s(?:and\s+|و\s*){_GLUE}")


_DENYING = re.compile(
    r"\b(?:not|never|cannot|neither|nor|without)\b|n't\b|(?<!\w)(?:لا|لن|دون|بدون)(?!\w)"
)
_NO_NOUN = re.compile(r"(?:should|shall|do|does|did|is|are|would|will|can|could|must|of)\b")


def asked_for(question: str) -> str:
    """What a "which ..." question asks to choose ("Aswan depot plan"), or nothing."""

    m = _ASKED.search(plain(main_question(question)))
    found = (m["np"] or m["ar"] or "") if m else ""
    # "Which should we fund first, ...": no noun says what they are.
    return "" if found in ("one", "ones") or _NO_NOUN.match(found) else found.strip()


def _joined(question: str, labels: list[str]) -> list[str]:
    """The names that the text joins as alternatives: "Delta or Orion", "between Delta and
    Orion", "our options are Delta and Orion"."""

    text = plain(amounts.MONEY.sub(" ¤ ", amounts.one_form(question)))
    spots: list[tuple[int, int, str]] = []
    for label in sorted(labels, key=len, reverse=True):
        for m in re.finditer(rf"(?<!\w){re.escape(plain(label))}(?!\w)", text):
            if not any(a < m.end() and m.start() < b for a, b, _ in spots):
                spots.append((m.start(), m.end(), label))
    spots.sort()
    run: list[str] = []
    competes = listed = False
    for n, (start, end, label) in enumerate(spots):
        if not run:
            before = text[:start]
            listed = bool(_LISTS.search(before) or re.search(r"\b(?:between|either)\s+$", before))
        run.append(label)
        gap = text[end : spots[n + 1][0]] if n + 1 < len(spots) else "."
        either = bool(_OR.fullmatch(gap)) or (listed and bool(_AND.fullmatch(gap)))
        competes = competes or either
        if either or _THEN.fullmatch(gap):
            continue
        if competes and len(set(run)) >= 2:
            return list(dict.fromkeys(run))
        run, competes = [], False
    return []


# -- what is needed together, and what is one thing ------------------------------------------------

_SAID = re.compile(r"(?<=[.!?؟;])\s+|\n")
_NAME = r"§\d+"
_ALSO = r"(?:(?:both|all|each|also|equally|just|only|simply|really|together|now|still|معا) ){0,4}"
_JOINED = (
    r"(?:(?: ?, ?(?:and |و ?)?| (?:and|plus|&|as well as|along with|together with|و) ?)"
    rf"{_ALSO}{_NAME})"
)
GROUP = rf"{_NAME}{_JOINED}+"
_SORT = (
    r"(?: (?:plans?|items?|costs?|works?|parts?|elements?|things?|jobs?|pieces?|options?|"
    r"proposals?|figures?|amounts?|expenses?|projects?))?"
)
_COUNT = r"(?:two|three|four|five)"
_EVERY = (
    rf"(?:(?:them |these |those )?(?:both|all(?: {_COUNT})?)"
    rf"(?: (?:of )?(?:them|these|those|the)(?: {_COUNT})?)?{_SORT}"
    rf"|(?:each|every)(?: single)?(?: one| option)?(?: of (?:them|these|those|the)(?: {_COUNT})?"
    rf"{_SORT})?)"
)
_PAIR = rf"(?:the|these|those) {_COUNT}(?! of){_SORT}"
# ``together`` writes "both plans" and "each plan" in Arabic as these ("الاثنين", "كل منهما").
_EVERY_AR = (
    r"(?:كلاهما|كليهما|كلتاهما|كلتيهما|كل منهما|كلها|جميعها|جميعهم|كلهم|(?:(?:كلا|كلتا|كلي|كلتي) )?"
    r"(?:الاثنان|الاثنين|الاثنتان|الاثنتين|البندان|البندين)(?: معا)?)"
)
_THEY = (
    rf"(?:{_EVERY}|(?:these|they|those|the (?:two|three|four))(?! of)"
    rf"(?: two| three| four)?{_SORT})"
)
_THEY_AR = rf"(?:{_EVERY_AR}|هذه|هذان|هاتان|هما|هي)"
_WHO = rf"(?:(?:both |all )?(?:{GROUP}|{_NAME}){_SORT}|{_THEY}|{_THEY_AR})"
_MANY = rf"(?:(?:both |all )?(?:of )?:? ?{GROUP}|{_EVERY}|(?:كل من )?{GROUP}|{_EVERY_AR})"
# After "both" on its own: "both speed and quality" is about something else.
_STUDY = r"compar|consider|review|evaluat|assess|weigh|stud|discuss|analy|approv"
STUDY_AR = r"مقارن|دراس|تقييم|مراجع|مناقش|تحليل|تسعير|موافق|اختيار"
_ENDS = (
    r"(?= ?(?:[.,;:!?؟()،¤]|$)| (?:eventually|anyway|now|too|together|at once|"
    rf"for(?! (?:\w+ ){{0,2}}?(?:{_STUDY}))|in|by|because|"
    r"since|so|as|this|and we|regardless|معا|في|لان|حتي|قبل|من اجل|كي)\b"
    r"| to (?:open|run|operate|finish|complete|launch|start|make|get)\b"
    rf"| ل(?!ل?(?:{STUDY_AR}))\w{{3,}})"
)
_WEIGHED = rf"(?!(?:{_STUDY}|look|pric|cost|ask|check|sign|quot|not\b|never\b)\w*)"
# What is done with a plan, said of "the two plans": they can also be chosen between or ranked.
_DO = (
    r"(?:implement|do|build|fund|finance|deliver|complete|carry out|execute|undertake|adopt|"
    r"pursue|perform|install|finish|start|launch|proceed with|go ahead with|pay for|include|have)"
)
_PIECES = (
    r"(?:components?|parts?|elements?|pieces?|portions?|sections?|halves|modules?|ingredients?|"
    r"workstreams?|work packages?|stages|phases|line items?|building blocks?)"
)
_MANY_THINGS = r"(?:two|three|four|each|every|different|separate|several|independent|competing)"
_ONE_PLAN = (
    r"(?:plan|project|programme|program|initiative|"
    r"package|scheme|design|job|whole|option|proposal|same one)"
)
_ONE_PLAN_AR = r"(?:ال)?(?:خطه|مشروع|حزمه|تصميم|مقترح|عمل)"
NEEDED = (
    r"(?:required|needed|necessary|essential|mandatory|compulsory|obligatory|indispensable|"
    r"non-negotiable|unavoidable|a must|must-haves?|vital|imperative|not optional|"
    r"(?:(?:a|an|the|our) )?(?:\w+ )?(?:requirements?|prerequisites?|preconditions?|obligations?|"
    r"necessity|necessities))"
)
# Who is made to do it: "we are obliged to ...", "the law obliges us to ...".
_BOUND_TO = (
    r"(?:obliged|obligated|bound|forced|compelled|(?:obliges?|obligates?|forces?|compels?|binds?|"
    r"requires?) (?:us|them|(?:the|our) \w+))"
)
_NEVER = (
    r"(?:cannot|can't|can not|could not|couldn't|impossible to|will not|won't|would not|wouldn't|"
    r"does not|doesn't|do not|don't|refuses? to|never)"
)
# "are", "are now legally", "have been made", "were declared", "remain"
_IS = (
    r"(?:(?:are|is|were|was|be|been|being|will|must|have|has|had|both|all|each|also|equally|just|"
    r"only|simply|really|together|now|still|made|declared|deemed|considered|become|becomes|became|"
    r"remains?|regarded as|seen as|treated as|absolutely|\w+ally) ){0,5}"
)
# "Required to have an inspection" is about each of them, not about doing both.
_FOR_ITSELF = (
    r"(?! (?:(?:\w+ ){0,3}?to (?:have|get|be|pass|meet|include|show)|for each|only|if|unless)\b)"
)
NEEDED_AR = r"(?:مطلوب|ضروري|لازم|الزامي|اجباري|اساسي|واجب|حتمي)\w*"
# Who needs it can stand between the verb and what is needed ("يحتاج المشروع إلى ...").
_NEEDS_AR = (
    r"(?<!\w)(?:س?[نيت]حتاج|[يت]تطلب|[يت]ستلزم|[يت]ستدعي|[يت]شترط|[يت]لزم\w{0,3}|نريد|لا بد من|"
    r"لا غني عن|يجب|ينبغي|يتعين|علينا|سوف|سننفذ|(?:ب|في )?(?:ال)?(?:حاجه|احتياج))"
    rf"(?: (?!{STUDY_AR}|[نيت]?(?:ختار|قارن|درس|قيم|راجع|ناقش|قرر|حدد)|قرار|راي|بين|احد|واحد|اي\b|"
    r"من\b|عن\b|لا\b|سعر|معلوم|تفاصيل)\w+){0,3}?"
)
_TOGETHER = tuple(
    re.compile(pattern)
    for pattern in (
        # "We need both the safety plan and the drainage plan", "we must do both"
        r"\b(?:needs?|requires?|want|must have|have to have|insists? on|depends? on|"
        rf"rel(?:y|ies) on|calls? for|demands?) (?:(?:to {_WEIGHED}\w+ )?(?:for )?{_MANY}"
        rf"|(?:to {_DO} )?{_PAIR}){_ENDS}",
        # "We are obliged to do both", "it is necessary to implement the two plans"
        rf"\b(?:{NEEDED}|{_BOUND_TO}|no (?:choice|option|alternative) but) "
        r"(?:for (?:\w+ ){1,2})?"
        rf"(?:to|that (?:\w+ ){{1,2}}?)\s*(?:{_WEIGHED}\w+ (?:out |with )?{_MANY}|{_DO} {_PAIR})"
        rf"{_ENDS}",
        r"\b(?:must|will|shall|have to|has to|need to|needs to|going to|are|plan to|intend to) "
        rf"(?:(?:all )?{_WEIGHED}(?:be )?\w+ (?:for |in |on |out |with |ahead with )?{_MANY}"
        rf"|{_DO} {_PAIR}){_ENDS}",
        # "It cannot open without both", "... unless both are done", "the one depends on the other"
        rf"\b{_NEVER} (?:\w+ ){{1,5}}?(?:without (?:{_MANY}|{_PAIR}){_ENDS}"
        rf"|(?:unless|until|before) (?:{_MANY}|{_PAIR}) (?:are|is|have|has|get)\b)",
        r"\bonly (?:\w+ ){0,3}?(?:when|once|if|after) "
        rf"(?:{_MANY}|{_PAIR}) (?:are|is|have|has|get)\b",
        rf"{_NAME} (?:(?:{_NEVER} (?:\w+ ){{1,3}}?without)|depends? on|rel(?:y|ies) on|needs?|"
        rf"requires?) {_NAME}",
        rf"{_NEEDS_AR} {_MANY}{_ENDS}",
        # "نحتاجهما" and "نحتاج إليهما" (we need them both), "من الضروري تنفيذ الخطتين"
        rf"(?<!\w)س?[نيت](?:حتاج|تطلب|ستلزم|ريد|نفذ)\w{{0,2}}(?:هما| اليهما){_ENDS}",
        rf"(?<!\w)(?:(?:ال)?{NEEDED_AR}|(?:ملزم|مجبر|مضطر)\w*) (?:ان )?(?!{STUDY_AR})\w+ "
        rf"{_MANY}{_ENDS}",
        rf"(?<!\w)(?:لا|لن|ليس)(?: \w+){{1,5}}? (?:بدون|دون|من غير|الا ب|الا مع) ?{_MANY}{_ENDS}",
        # "Both go ahead", "both will be carried out"
        rf"(?<! of ){_WHO} (?:(?:will|shall|are to|are going to) )?(?:both |all )?(?:"
        rf"go ahead|proceed|be {_WEIGHED}(?:\w+ed|done|built|bought|carried out|undertaken))(?!\w)",
        # "Both are required", "the safety plan is mandatory"
        rf"{_WHO} {_IS}{NEEDED}\b{_FOR_ITSELF}",
        rf"{_WHO} (?:must|have to|has to|need to|needs to) {_ALSO}(?:be {_WEIGHED}\w+|"
        r"go ahead|proceed|happen|go in|come first)",
        rf"{_WHO} (?:معا )?{NEEDED_AR}",
        # "These are the components of a single plan", "they make up one plan"
        rf"{_WHO} (?:are|is|were|form|make up|make|represent) {_ALSO}"
        rf"(?:(?:the|two|three|four|different|necessary|main|cost|a|an) )*{_PIECES}"
        rf"(?: ?(?:[.,;:!?()]|$)| (?:of|in|to|within) (?!{_MANY_THINGS}\b)(?:[\w'-]+ ){{0,5}}?"
        rf"(?:{_ONE_PLAN}\b|{_NAME}))",
        rf"{_WHO} {_ALSO}(?:are |is )?{_ALSO}(?:included in|covered by|belong to|make up|make|form|"
        rf"constitute|fall under|sit within) (?:one|a single|the same|the|this|our|that) (?:\w+ )"
        rf"{{0,3}}?{_ONE_PLAN}\b",
        rf"(?<!§\d is )(?<!§\d\d is )\b(?:one|a single|the same) (?:\w+ )?{_ONE_PLAN} "
        r"(?:with|in|of|made of|made up of|split into|divided into) "
        rf"(?:two|three|four|several) {_PIECES}",
        rf"{_WHO} (?:هي |هما )?(?:مكونات|اجزاء|جزءان|جزء|جزءا|عناصر|بنود|اقسام) (?:من )?(?:نفس )?"
        rf"{_ONE_PLAN_AR}(?!\w)",
        # "The plan includes a safety plan and a drainage plan", "one plan covers both"
        r"(?<!each )(?<!every )(?<!both )\b(?:one|a single|the same|the|this|our|that|any|"
        rf"whichever) (?:[\w'-]+ ){{0,3}}?{_ONE_PLAN} (?:(?:will|would|must|should|has to|also|"
        r"already) )*(?:includes?|contains?|covers?|consists? of|comprises?|combines?|is made up "
        rf"of|needs?|requires?|has|have) (?:{_MANY}{_ENDS}|{_NAME})",
        rf"(?<!\w){_ONE_PLAN_AR}(?: \w+){{0,3}}? (?:س?[تي]شمل|س?[تي]تضمن|س?[تي]ضم|[تي]تكون من|"
        rf"[تي]غطي) (?:{_MANY}{_ENDS}|{_NAME})",
    )
)
# Said of all of them, with or without their names.
_LINKED = re.compile(
    r"\b(?:done|delivered|built|bought|funded|go|goes|belong|come|comes|work) (?:hand in hand|"
    r"together)\b|\bcomplement(?:ary|s? (?:each other|one another))\b|\bone without the other\b|"
    r"\b(?:as|are) (?:a|one) (?:single )?(?:package|bundle|set)\b|\binseparable\b|"
    r"\bnot (?:really )?(?:a |an )?(?:choice|question of|either[- ]or|(?:choosing|deciding|"
    r"picking|selecting) between)\b|"
    r"\bnot (?:really |real |actually )?(?:alternatives|competing|mutually exclusive|options|"
    r"rivals|choices)\b|\b(?:neither|none|no)(?: of (?:them|these|those|the)(?: two| three)?)?"
    r"(?: (?:plans?|one|options?))? "
    r"(?:can|could|may|is) (?:be )?(?:skipped|dropped|omitted|left out|avoided|removed|optional|"
    r"cut)\b|\bcannot (?:skip|drop|omit|leave out|do without|avoid) (?:either|any)\b|"
    r"\b(?:one|a single|either)(?: (?:plan|option|one))?(?: of (?:them|these|the two))? "
    r"(?:(?:alone|only|by itself|on its own) )?(?:is(?:n't| not)|will not be|won't be) "
    r"(?:enough|sufficient|adequate)\b|"
    r"\b(?:only|just) (?:one|a single)(?: (?:plan|option|one))?(?: of (?:them|these|the two))? "
    r"(?:is(?:n't| not)|will not be|won't be) (?:allowed|permitted|possible|acceptable|"
    r"an option)\b|"
    r"\bdepend(?:s|ent)? on (?:each other|one another)\b|"
    r"(?<!\w)(?:ليست (?:خيارات )?(?:بدائل|بديله)|ليست خيارات|ليسا بديلين|ليستا بديلتين|"
    r"(?:مكمل|متكامل)(?:تان|ان|تين|ين)|"
    r"لا (?:يمكن|نستطيع|يمكننا) (?:(?:الاستغناء|التخلي|التنازل) عن|حذف|اسقاط|ترك|الغاء|تجاوز) "
    r"(?:اي|كل)\w*|لا غني عن (?:اي|كل)\w*|"
    r"لا (?:يمكن|يجوز|يكفي) (?:(?:الاكتفاء|تنفيذ|اختيار) )?ب?(?:واحد|احد)\w*|"
    r"لا (?:\w+ ){1,3}?(?:احدهما|احداهما) (?:من )?(?:دون|بدون) الاخر\w*)(?!\w)"
)
_REVISED = re.compile(
    rf"{_NAME} (?:(?:now|has|have|was|is|been|will|then) )*(?:(?:replace[sd]?|supersede[sd]?|"
    r"update[sd]?|revise[sd]?|corrects?|corrected|changed)(?: (?:by|with|to|into))?|(?:a|an|the) "
    r"(?:later |new |newer |latest )?(?:revision|update|(?:revised |updated |newer |new |later )?"
    rf"version|correction) (?:of|to)) {_NAME}"
    rf"|{_WHO} (?:are|is) (?:(?:the|two|three|just|only|both|different) )*(?:revisions?|drafts?|"
    r"estimates?|figures?|updates?) (?:of|for) (?:the same|one|a single)\b"
    rf"|{_NAME} (?:تحل محل|يحل محل|(?:هي |هو )?(?:نسخه معدله|تعديل|تحديث) (?:من|ل)) ?{_NAME}"
)
# A choice that is denied: a "not", and then taking just one or leaving one out. "We cannot select
# just one of these plans" holds "select one", and says the opposite.
_NOT_FREE = (
    r"(?:\b(?:cannot|can't|can not|could not|couldn't|may not|must not|mustn't|should not|"
    r"shouldn't|will not|won't|"
    r"not (?:\w+ ){0,2}?(?:allowed|permitted|able|free|possible|acceptable|legal)|"
    r"no (?:\w+ ){0,2}?(?:discretion|freedom|right|permission|authority|liberty|possibility|way|"
    r"scope|option|choice|power)|forbidden|prohibited|barred|banned|unable|impossible|illegal|"
    r"unlawful|nobody|no one)\b|(?<!\w)(?:لا|لن|ليس\w*|ممنوع|يمنع|غير|يحظر)(?!\w))"
)
_JUST_ONE = r"(?:only |just )?(?:one|a single(?: one)?)(?!\w| (?:yet|now|until|today|before|or))"
_OMIT = (
    r"(?:drop|skip|omit|leave|cut|cancel|remove|exclude|forgo|postpone|defer|avoid|ignore|abandon|"
    r"dropping|skipping|omitting|leaving|cutting|cancelling|removing|excluding|do without)"
)
_NO_CHOICE = re.compile(
    rf"{_NOT_FREE} (?:\w+ ){{0,4}}?(?:"
    rf"(?:choos|pick|select|tak|do|fund|buy|build|adopt|accept|approv)\w* {_JUST_ONE}"
    rf"|{_OMIT} (?:out )?(?:either|any|one|{_NAME} (?:or|nor) {_NAME}|each|both)\b"
    r"|(?:ال)?(?:اختيار|اكتفاء|تنفيذ|تمويل|شراء) (?:ب)?(?:\w+ )?(?:ب)?(?:واحده?|احد\w*)"
    r"(?: (?:فقط|منهما|منها|من))"
    r"|(?:ل|ال|ب)?(?:اسقاط|ترك|حذف|الغاء|استبعاد|تاجيل|تجاهل) (?:اي|احد\w*|واحد\w*|كل))"
    # "Dropping either one is not permitted"
    rf"|\b{_OMIT} (?:out )?(?:either|any|one)(?: (?:one|option|of (?:them|these|the two)))? "
    rf"(?:is|would be) {_NOT_FREE}"
)
# "The Orlop plan includes the safety plan": only what is inside it is no option.
_HOLDS = re.compile(
    rf"{_NAME} (?:(?:will|would|also|already|itself) )*(?:includes?|contains?|covers?|consists? of|"
    rf"comprises?|incorporates?|تشمل|يشمل|تتضمن|يتضمن) (?:both )?(?P<inside>{GROUP}|{_NAME})"
    rf"|(?P<part>{GROUP}|{_NAME}) (?:(?:is|are|هي|هو) )?(?:(?:already|a|جزء) )*"
    rf"(?:part of|parts of|included in|covered by|component of|components of|من) {_NAME}"
)
_DENIED = re.compile(
    r"(?:\b(?:not|never|no|nor|cannot|can't|don't|doesn't|didn't|won't|needn't|isn't|aren't|"
    r"wouldn't|than|instead of|unless|if|whether|without|neither|none)|"
    r"(?<!\w)(?:لا|لن|ليس|ليست|لم|بدون|اذا|هل))"
    r"(?: [\w']+){0,3} $|"
    r"\b(?:do|does|must|should|can|could|would) (?:we|i|they|it|(?:the|our) \w+) (?:\w+ )?$"
)


_ACT = re.compile(
    r"\w+ (?:(?:for|with|ahead|on|in) ){0,2}(?:the|an?|our) (?=\w)|س?ن\w{3,} (?=\w+ \w)"
)


def _mentions(label: str) -> list[str]:
    """How a text may call a cost: "the safety plan", "safety", or "walls" for "depot walls"."""

    whole = _PRICE_WORD.sub(" ", plain(label)).split()
    ways = [plain(label).split(), whole]
    if done := _ACT.match(plain(label)):  # "choose the safety plan" is also the plan itself
        label = plain(label)[done.end() :]
        ways.append(label.split())
    head, own = _split(label)
    if own and len(" ".join(own)) > 2:
        kind = any(re.fullmatch(nouns, head) for nouns in _NOUNS.values())
        ways.append(own if kind else [head])
    return [
        r" ".join(rf"(?:[وفبلك]{{0,2}}(?:ال|لل)?)?{re.escape(bare(w))}" for w in way)
        if ARABIC.search(" ".join(way)) else " ".join(map(re.escape, way))
        for way in ways if way
    ]  # fmt: skip


_ALL_COSTS = re.compile(
    rf"\b(?:all|any|every|each)(?: the| other| of the)* {NEEDED} (?:additional |extra )?"
    r"(?:costs?|expenses?|expenditures?|spending|works?|items?|charges?|fees?)\b"
)


def _broken_plural(noun: str) -> str:
    """The plural keeps the letters of the word and changes what stands between them."""

    root = [re.escape(c) for c in noun if c not in "\u0627\u0648\u064a\u0647\u0626"]
    return "[\u0627\u0648\u064a\u0626]{0,2}".join(root) + (f"{root[-1]}?" if root else "-")


def the_plans_are_all(sentence: str, labels: list[str]) -> str:
    """ "الخطط" (the plans), when the names are those of plans, written as "all of them", like
    "the options" in English. "One of the plans" and "which of the plans" are not all of them."""

    heads = {head for head in (_split(label)[0] for label in labels) if ARABIC.search(head)}
    for noun in {*heads, "خطه"}:
        one = {noun, noun.removesuffix("\u0647")}
        sentence = re.sub(
            rf"(?<!اي )(?<!احدي )(?<!احد )(?<!افضل )(?<!من )(?<!\w)(?:هذه |تلك )?"
            rf"[وف]?ال(?P<many>{_broken_plural(noun)}(?:ات)?)(?!\w)",
            lambda m, one=one: m[0] if m["many"] in one else "كلها",  # type: ignore[misc]
            sentence,
        )
    return sentence


def _counted_arabic(noun: str, text: str) -> str:
    """ "الخطتين" and "كلتا الخطتين" (the two plans), "جميع الخطط" (all the plans) and "كل خطة"
    (each plan), said in the words that the patterns know."""

    stem = f"{noun[:-1]}ت" if noun.endswith("\u0647") else noun
    dual = rf"(?<!\w)[وفبل]?(?:ال|لل){re.escape(stem)}(?P<case>ان|ين)(?!\w)"
    text = re.sub(dual, lambda m: f"الاثن{m['case']}", text)
    text = re.sub(rf"(?<!\w)كل {re.escape(noun)}(?: منهما| منها)?(?!\w)", "كل منهما", text)
    many = _broken_plural(noun)
    counted = rf"ال{many}(?:ات)? (?:الثلاث|الاربع|الخمس)\w?"
    return re.sub(
        rf"(?<!\w)(?:(?:كل|جميع|كافه) (?:هذه )?ال{many}(?:ات)?|{counted})(?!\w)", "كلها", text
    )


def marked_sentences(text: str, labels: list[str]) -> list[str]:
    """The sentences of the text with a number for each of the names in them."""

    low = plain(amounts.MONEY.sub(" ¤ ", amounts.one_form(text)))
    # "We need both suppliers", when the names are those of suppliers. "Each depot" is said of
    # all of them, and is not the short name of one.
    kinds = {asked_for(text).split(" ")[-1], *(_split(label)[0] for label in labels)} - {""}
    known = "|".join(map(re.escape, kinds)) or "-"
    low = re.sub(
        rf"\b(each|every|either|neither|no|one|single) (?:{known}|plan)\b", r"\1 option", low
    )
    for noun in filter(ARABIC.search, {*kinds, "خطه"}):
        low = _counted_arabic(noun, low)
    ways = [(w, n) for n, label in enumerate(labels) for w in _mentions(label)]
    # "The project" is neither of two projects.
    shared = {w for w, n in ways if any(w == other and n != m for other, m in ways)}
    ways = sorted((way for way in ways if way[0] not in shared), key=lambda way: -len(way[0]))
    for way, n in ways:
        low = re.sub(rf"(?<![\w§])(و(?=\w))?{way}(?!\w)", rf"\1 §{n} ", low)
    low = re.sub(r"\b(?:the|an?|our|its|their|your) +(?=§)", "", low)
    low = re.sub(rf"\b(?:{known})(?:e?s)\b", "options", low)
    # "The plans are mandatory" is said of all of them, like "these plans are".
    low = re.sub(
        r"(?<![\w§] )(?<!of )\bthe (?=options (?:are|must|have|go|form|make)\b)", "these ", low
    )
    low = re.sub(rf"\bthe {_COUNT} of (?=(?:them|these|those)\b)", "both of ", low)
    # "Both prices include all mandatory expenses" does not say that all of them are mandatory.
    low = _ALL_COSTS.sub("everything needed", low)
    return [
        " ".join(re.sub(r"(?<=\d) +([.,;:!?])", r"\1", sentence).split())
        for sentence in _SAID.split(low)
    ]


_ALONE = (
    re.compile(rf"{_NAME} {_IS}{NEEDED}\b{_FOR_ITSELF}"),
    re.compile(rf"\b(?:must|have to|has to|need to|{_BOUND_TO} to) {_DO} {_NAME}(?! (?:or|nor) )"),
    re.compile(
        rf"{_NAME} {NEEDED_AR}|(?<!\w)(?:يجب|علينا|لا بد من) (?!{STUDY_AR})\w+ {_NAME}(?! او )"
    ),
)


def needed_alone(text: str, labels: list[str]) -> bool:
    """Whether the text says that one of the names has to be done, whatever is chosen."""

    return any(
        not _DENIED.search(said[: m.start()])
        for said in marked_sentences(text, labels)
        for pattern in _ALONE
        for m in pattern.finditer(said)
    )


# "We have to pay for both" and "علينا ديون للخطتين" (we have debts for both plans) say what is
# owed, and not that both are needed. What is owed is asked about by ``said``.
_IS_OWED = re.compile(
    r"\b(?:pay|paid|repay|repaid|settled?|owed?|debts?|invoices?|instalments?|obligations?)\b"
    r"|(?<!\w)(?:و|ب|ل|ال|لل)?(?:[نيت]?دفع|سداد|[نيت]سدد|دين|ديون|ثمن|مستحقات|فاتوره|فواتير|قسط|"
    r"اقساط|غرامه|غرامات|التزامات)(?!\w)"
)


def together(text: str, labels: list[str], *, by_name: bool = False) -> list[str]:
    """The names, of the costs given, that the text says are needed together, are parts of one
    plan or are revisions of one another, or that none of them may be left out. ``by_name``: only
    when it calls them by their names, and not by "both" or "these"."""

    found: set[int] = set()
    for said in marked_sentences(text, labels):
        named = {int(n) for n in re.findall(r"§(\d+)", said)}
        inside: set[int] = set()
        for m in _HOLDS.finditer(said):
            if not _DENIED.search(said[: m.start()]):
                inside |= {int(n) for n in re.findall(r"\d+", m.group("inside") or m.group("part"))}
        if inside:
            found |= inside
            continue
        if not re.search(r"[?؟]", said) and _NO_CHOICE.search(said):
            return list(labels)
        for pattern in (*_TOGETHER, _REVISED, _LINKED):
            for m in pattern.finditer(said):
                if pattern is not _LINKED and _DENIED.search(said[: m.start()]):
                    continue
                if _IS_OWED.search(m.group(0)):
                    continue
                own = {int(n) for n in re.findall(r"§(\d+)", m.group(0))}
                if pattern is _LINKED and len(named) >= 2:
                    own = named
                found |= own or (set() if by_name else set(range(len(labels))))
    return [label for n, label in enumerate(labels) if n in found]


# -- which names compete ---------------------------------------------------------------------------


class Told(NamedTuple):
    """What is said beside a question and its figures: nothing, that one of the costs is chosen
    (``choice``: the sentences that say it), or something else."""

    kind: Literal["nothing", "one", "other"]
    choice: tuple[str, ...] = ()


class Choice(NamedTuple):
    names: list[str]
    assumed: bool = False  # only their names show it: each says that it is a plan
    unclear: bool = False  # their names could be options, but what is said leaves it open


def reads_as_plan(label: str) -> bool:
    """Whether a name says by itself that it is one plan among others."""

    head, own = _split(label)
    known = re.fullmatch(rf"{_NOUNS['option']}|{_NOUNS['plan']}|{_NOUNS['offer']}", head)
    return bool((known and not amounts.PART.search(" ".join(own))) or VERSION.fullmatch(
        _PRICE_WORD.sub(" ", plain(label)).strip()))  # fmt: skip


def is_plan(label: str) -> bool:
    """Whether a name is that of a plan. Another plan beside the ones to choose from can be part of
    the same decision; another depot, project or client is something else by its name."""

    return bool(re.fullmatch(_NOUNS["plan"], _split(label)[0]))


_CALLED = re.compile(
    r"(?<!\w)[ولب]?((?:خطه|نسخه|عرض|مقترح) ال\w+)"
    r"|\b(?!(?:the|an?|our|this|that|both|each|every|any|either|chosen|whichever|which) )"
    r"([a-z]+ (?:plan|version|offer|proposal))\b"
)


def called(text: str) -> list[str]:
    """The plans that a text names ("خطة السلامة"), when the names of the costs are in the other
    script and cannot be found in it."""

    return list(dict.fromkeys(a or b for a, b in _CALLED.findall(plain(text))))


def revisions(labels: list[str], *, listed: bool = False) -> bool:
    """Whether some of the names differ only in which figure for one thing they are ("original
    plan" and "current plan"). ``listed``: they were given as options, so only "low" and "high"
    or "best case" and "worst case" are still two figures for one."""

    return len({_thing(label, listed) for label in labels}) < len(labels)


def _thing(label: str, listed: bool = False) -> str:
    """A name without the words that say which figure for it is meant."""

    low = _PRICE_WORD.sub(" ", plain(label))
    if listed:
        return " ".join(sorted(BOUND.sub(" ", low).split()))
    low = _ENTIRE.sub(" ", ESTIMATE.sub(" ", low))
    if re.search(rf"(?<!\w)(?:ال)?(?:{_NOUNS['plan']}|{_NOUNS['offer']})(?!\w)", low):
        low = EARLIER.sub(" ", low)
    return " ".join(sorted(low.split()))


def _distinct(labels: list[str]) -> list[str]:
    """The names without the earlier revisions of one that is there too."""

    return list({_thing(label): label for label in labels}.values())


def _kind(label: str, asked: str, choice: bool, buys: bool) -> str | None:
    """Which kind of alternative a name says it is, in this question."""

    head, own = _split(label)
    if not head:
        return None
    kind = next((k for k, nouns in _NOUNS.items() if re.fullmatch(nouns, head)), None)
    marked = bool(_MARK.fullmatch(own[0])) and len(own) == 1
    noun = bare(asked.split()[-1]) if asked else ""
    if kind == "option":
        return kind
    if kind is not None and amounts.PART.search(" ".join(own)):
        return None  # "construction plan" and "marketing plan" are parts of one plan
    if kind == "plan":
        return "option" if choice or marked else None
    if kind == "place":
        return kind if choice else None
    if kind == "offer":
        chosen = choice and re.fullmatch(rf"{_NOUNS['offer']}|{_GIVER.pattern}", noun)
        bought = buys and (_GIVEN.search(head) or own[0] in _FROM)
        return kind if chosen or bought or marked else None
    return head if choice and noun and head[:5] == noun[:5] else None


def competing(
    question: str,
    operation: str,
    labels: list[str],
    covers: Callable[[str, str], bool],
    needed: Callable[[list[str]], list[str]],
    told: Callable[[list[str]], Told],
) -> Choice:
    """The names, of the costs given, that are options to choose between: at least two, or
    none. ``covers(name, whole)``: whether a name adds nothing to what ``whole`` is about.
    ``needed``: those that the employee says are needed together (``together``); ``told``: what
    else is said beside the question and its figures (``said.about``)."""

    named = list({plain(label): label for label in reversed(labels)}.values())[::-1]
    held = needed(named)
    labels = [label for label in named if label not in held]
    main = main_question(question)
    if not _DENYING.search(plain(main)) and (found := _joined(main, labels)):
        return Choice(found)
    stated, chosen = told(labels)
    for sentence in chosen:  # "We can take the safety plan or the drainage plan"
        found = [labels[int(n)] for n in re.findall(r"§(\d+)", sentence)]
        if len(set(found)) >= 2:
            return Choice(list(dict.fromkeys(found)))
    best, assumed = _alike(question, operation, labels, covers)
    if len(best) < 2 or stated == "other":
        return Choice([], unclear=len(_alike(question, operation, named, covers)[0]) >= 2)
    return Choice(best, assumed=assumed and stated != "one")


def _alike(
    question: str, operation: str, labels: list[str], covers: Callable[[str, str], bool]
) -> tuple[list[str], bool]:
    """The names that each say they are one of the things to choose, and whether that is only
    assumed from what they are called."""

    main = main_question(question)
    choice = operation == "choice"
    if choice and _POINTS.search(plain(main)):
        listed = [n for n in labels if not amounts.PART.search(plain(n))]
        if len(listed) >= 2:
            return listed, False
    asked, buys = asked_for(question), bool(_BUYS.search(plain(main)))
    kinds: dict[str, list[str]] = {}
    for label in labels:
        if kind := _kind(label, asked, choice, buys):
            kinds.setdefault(kind, []).append(label)
        low = plain(label)
        if (VERSION.search(low) or ESTIMATE.search(low)) and covers(label, main):
            thing = " ".join(ESTIMATE.sub(" ", VERSION.sub(" ", low)).split())
            kinds.setdefault(f"versions of {thing}", []).append(label)
    best = max(map(_distinct, kinds.values()), key=len, default=[])
    return best, not any(VERSION.search(plain(n)) or _marked(n) for n in best)


def _marked(label: str) -> bool:
    head, own = _split(label)
    return bool(re.fullmatch(_NOUNS["option"], head)) or bool(
        len(own) == 1 and _MARK.fullmatch(own[0])
    )


__all__ = [
    "CONTAINER",
    "EARLIER",
    "ESTIMATE",
    "GROUP",
    "NEEDED",
    "NEEDED_AR",
    "ONE_SIDED",
    "STUDY_AR",
    "VERSION",
    "Choice",
    "Told",
    "asked_for",
    "competing",
    "marked_sentences",
    "reads_as_plan",
    "revisions",
    "together",
]
