"""Whether something that the employee says of all the costs may mean that all are to be done.

``alternatives.together`` knows the plain ways to say that costs are needed together. There is
always another one ("the tenant has a right to both plans", "the two plans go live in June"), and
a choice between two things that are both needed is a wrong answer. So a sentence about all of
them leaves the choice standing only when it is clear that it

* weighs them or takes one ("compare the two plans", "only one is needed"),
* denies or rejects doing all ("we cannot afford both"),
* tells what somebody thought, made or asked of them ("we reviewed both plans"), or
* describes them ("both plans are good", "each plan takes two months").

Anything else is asked about."""

from __future__ import annotations

import re

from app.consultant.alternatives import (
    DENIED,
    EVERY,
    EVERY_AR,
    FOR_ITSELF,
    GROUP,
    NAME,
    NEEDED,
    NEEDED_AR,
    PAIR,
    STUDY,
    marked_sentences,
)
from app.consultant.words import ARABIC

_ALL_OF = rf"(?:(?:both |all |the )*(?:{GROUP}|{EVERY}|{PAIR}|{EVERY_AR}))"
# One is taken, or they are weighed.
_ONE_OF = re.compile(
    r"\b(?:one of|choos\w*|cho[os]e\w*|(?<!no )choices?|pick(?!s? up\b)\w*|select\w*|compar\w*|"
    r"(?:can|could|may|with|happy|fine|free) (?:\w+ ){0,3}?either|rivals?|"
    r"either (?:\w+ )?(?:would|will|is|can|could)\b(?! (?:not|un))|"
    r"compet\w*|(?<!no )alternatives?|instead|(?:only|just) one|one or|or|not both|skip|"
    r"one option is (?:all|enough|plenty)|for (?:only |just )?one(?: option)?|"
    r"deci\w+ (?:on|between|about)|(?:before|for) (?:\w+ )?(?:deci\w+|judg\w+)|"
    rf"(?:for|under) (?:\w+ )?(?:{STUDY})\w*)\b|"
    r"(?<!\w)(?:(?<!مشروع )(?<!برنامج )(?<!عقد )(?<!حزمه )واحد\w*|احد(?!\w* ال?اخر)\w*|"
    r"بديل\w*|بدائل|متنافس\w*|"
    r"\w{0,2}(?:ختار|ختيار)|او|ام|(?:قبل|بشان|حول) (?:ال)?قرار)(?!\w)"
)
_AGAINST = re.compile(
    r"\b(?:wast\w+|unwise|foolish|pointless|unnecessar\w+|unafford\w+|impossible|overkill|"
    r"redundant|excessive|too (?:much|expensive|costly)|out of the question|unrealistic|"
    r"impractical|not (?:possible|feasible|realistic|affordable|viable|an option)|"
    r"(?:not|n't) have (?:\w+ )?(?:room|money|budget|funds?|time|space|capacity|staff)|"
    r"no (?:room|money|budget|time|space|capacity|reason|point|need)|beyond (?:us|our|the))\b|"
    r"(?<!\w)(?:مكلف جدا|اسراف|لا داعي|مستحيل|غير (?:وارد|ممكن|مقبول|معقول|منطقي|مطروح|ضروري|"
    r"لازم)\w*)"
)
# "Dropping one of them is not possible", "we are fined if we miss either"
_NONE_LEFT_OUT = re.compile(
    r"\b(?:skip|drop|omit|leav|cut|remov|cancel|postpon|defer|delay|forgo)\w* (?:out )?"
    r"(?:either|any|one|each|an? (?:option|plan|proposal|project)|§\d+)\b.*\b(?:"
    r"not|never|cannot|illegal|unlawful|impossible|unsafe|"
    r"unacceptable|no option|against|breach\w*)\b"
    r"|\bif (?:we|you|they) (?:skip|miss|drop|omit|leave out|cut|cancel|postpone) "
    r"(?:either|any|one)\b"
    r"|\bone (?:option )?without the other\b"
    r"|\b(?:neither|no|not|never|cannot)\b.*\bwithout the other\b"
    r"|\bor (?:nothing|none|neither|not at all)\b|(?<!\w)او لا شي"
    r"|\b(?:leav|skip|drop|omit|miss)\w* (?:out )?(?:either|any|one)\b.* would "
    r"(?:stop|block|prevent|delay|void|invalidate|close|sink|end)\b"
    r"|§\d+ first\b.*§\d+ (?:second|next|after|later|last)\b|§\d+ اولا(?!\w).*§\d+"
    # "They depend on each other", "we will pay the cost of both"
    r"|(?<!\w)[يت](?:عتمد|كمل|توقف)\w* (?:\w+ ){0,2}?(?:بعض|الاخر)\w*"
    r"|(?<!لا )(?<!لن )(?<!لم )(?<!\w)(?:س|سوف )?[نيت](?:دفع|غطي|مول|سدد) (?:تكلف|كلف|قيمه|ثمن)\w*"
    r"|\beither option (?:is|remains?|stays?) (?:un\w+|not|missing|incomplete)\b"
    r"|(?:\b(?:not|never|cannot)|n't)\b.*\bwith (?:only|just) one\b"
    r"|\bone option (?:by itself|alone|on its own)\b"
    r"(?!.*\b(?:enough|sufficient|fine|works?|solves?|do)\b)"
    rf"|\b(?:must|ha(?:ve|s) to|needs? to) (?:\w+ )?(?:pay|paid|cover|fund|financ)\w*\b.*{_ALL_OF}"
    r"|(?<!\w)(?:يجب|علينا|لا بد) (?:\w+ )?(?:دفع|تغطيه|تمويل|سداد)(?!\w)"
    r"|\bnot (?:enough|sufficient)\b.*\bone\b|(?<!\w)لا [يت]كفي .*واحد"
    # "The walls alone will not get the permit", "just one leaves us in breach"
    r"|§\d+ (?:alone|by itself|on its own) (?:\w+ )?(?:not|cannot|never)\b"
    r"|§\d+ وحد\w+ (?:لا|لن|ليس\w*|غير)(?!\w)"
    r"|\b(?:only|just) one\b.*\b(?:breach|illegal|unlawful|fail\w*|fine|"
    r"penalt\w+|los(?:e|es|ing)|"
    r"not (?:enough|sufficient|satisfy|meet)|insufficient|incomplete)\b"
    r"|(?<!\w)(?:لا|لن|ليس\w*|ممنوع|يمنع|غير) (?:\w+ ){0,2}?[بل]?(?:ال)?(?:ترك|استبعاد|الغاء|"
    r"حذف|تجاهل|تاجيل|تخطي|اهمال|اسقاط)\w*"
    r"|\b(?:one|single) option (?:\w+ )?(?:(?:will|would|does|do|is|can|could) not|cannot|\w+n't)\b"
    r"|(?<!\w)واحد\w* (?:لا|لن|ليس\w*)(?!\w)"
    # "It takes nothing less than both", "they stand or fall together"
    rf"|\b(?:nothing|not|no|never) (?:\w+ )?(?:less|short|other) (?:than|of) {_ALL_OF}"
    rf"|(?<!\w)(?:لا|لن) (?:\w+ )?باقل من {_ALL_OF}"
    r"|\b(?:stand|fall|belong|go|come|hang) (?:or \w+ )?together\b"
    # "The walls plan is stage one": a stage of something larger
    r"|§\d+ (?:(?:is|will be|forms?|makes up|هي|هو) )?(?:the |our |a )?"
    r"(?:first |second |last |other )?"
    r"(?:stage|phase|step|half|part|ال(?:مرحله|خطوه|جزء|نصف))(?!\w)"
    # "It fails unless both are done", "they cannot be separated"
    rf"|\bunless (?:we |they |you )?(?:\w+ )?{_ALL_OF}"
    rf"|(?<!\w)(?:الا|اذا لم|ما لم)(?: اذا| ان)? \w+ {_ALL_OF}"
    r"|\b(?:not|never|cannot) (?:be )?(?:separat|split|decoupl|unbundl)\w*"
    r"|(?<!\w)(?:لا|لن) (?:\w+ )?(?:ال)?(?:فصل|تفصل|يفصل|تجز)\w*"
    # "We must not leave either undone", "one of them is not enough"
    r"|\b(?:not|never|cannot)\b.* (?:either|any|one)\b.* (?:undone|out|unfinished|incomplete)\b"
    r"|(?<!\w)واحد\w* (?:فقط )?(?:لا (?:تكفي|يكفي)|غير كاف\w*|ليس\w* كاف\w*)"
)
# "There is no choice but to do both", "لا يسري الا بتنفيذ الخطتين" (is not valid unless ...)
_ONLY_WAY = re.compile(
    r"\bonly (?:if|when|once|after|with)\b|(?<!\w)(?:فقط (?:اذا|عند|بعد|مع)|الا اذا)(?!\w)|"
    r"\bno (?:other )?(?:alternative|choice|option|way)\b|"
    r"(?<!\w)(?:لا|لن|ليس|ما) (?:\w+ ){1,4}?(?:الا|سوي) "
)

# What somebody thinks, makes, asks or knows of a plan without doing it.
_LOOKS = re.compile(
    r"(?:un|re|pre|short)?(?:compar|consider|review|evaluat|assess|weigh|stud|discuss|analy|"
    r"examin|inspect|investigat|explor|look|pric|cost|quot|estimat|check|ask|see|saw|seen|show|"
    r"view|visit|receiv|get|got|present|prepar|submit|sen[dt]|describ|explain|attach|list|lik|"
    r"prefer|rank|rat|read|know|knew|understand|mention|propos|suggest|offer|draft|design|"
    r"wr[io]t|sketch|test|audit|summar|bett|best|think|thought|call|name|find|found|judg|approv|"
    r"tender|clarif|recommend|advi[cs]|opinion|feedback|remark|comment|note|observation|report|detail|informat|question|doubt|concern|"
    r"differen|advantage|benefit|risk|problem|happy|satisf|pleased|familiar|interest|contact|"
    r"author|manager|support|back|favou?r|quer|contractor|supplier|vendor|afford|reject|oppos)\w*"
    r"|\w{0,3}(?:قارن|درس|دراس|راجع|ناقش|نقاش|قيم|قييم|حلل|تحليل|سعر|تسعير|تكلف|كلف|ستلم|تلق|قدم|"
    r"تقديم|اعد|عرض|طلب|راي|روي|فضل|عجب|شاهد|قرا|ارسل|ختيار|ختار|فحص|وافق|وصف|طلع|وصي|نصح|نصيح|"
    r"رتب(?!ط)|صنف|راض|سعيد|فكر|علم|عرف|سال|فهم|رفض|عارض|صمم|دعم|وصل|حصل|تاكد|كتب|قترح|حمس|لاحظ|اعداد)\w{0,3}"
)
# Words that no verb or noun of the sentence is, and that open a clause.
_OPENS = re.compile(
    r"(?:\w+ly|and|or|but|that|as|so|if|while|since|because|although|though|when|whereas|are|is|"
    r"were|was|both|between|among|which|of|than|day|month|on|in|by|today|now|then|please|"
    r"بين|يوم|صباح|مساء|ان|هل|لكن|لان|بينما|و|ثم|اي|عدد|اسم)"
)
_SAYS = re.compile(r"(?:think|thought|believ|know|knew|sa[iy]|hope|expect|feel|felt|assum)\w*")
_WITH = (
    r"(?:to|on|upon|for|with|by|at|in|into|from|of|about|over|out|"
    r"الي|علي|في|من|عن|مع|بشان|حول|بخصوص|قبل|بعد)"
)
_BARE = r"(?<!\bboth)(?<!\ball)(?<!\beach)(?<!\bevery)(?<!\bthe)"
# "All the time" and "both speed and quality" are about something else.
_ALONE = (
    r"(?= ?(?:[^\w§ ]|$)| (?:are|is|were|was|will|would|can|could|may|might|shall|should|must|has|"
    r"have|had|need|to|in|by|for|at|on|from|before|after|now|too|together|this|next|because|"
    r"since|so|as|be|and|or|if|when|\w+ly)\b)"
)
_ALL = re.compile(
    rf"(?<!\w)(?:(?:both |all )?(?:of )?{GROUP}|{EVERY}|{PAIR}|(?:these|they|those))"
    rf"(?:{_BARE}(?<!\bthese)(?<!\bthose)(?![\w§])|{_ALONE})"
)
# "الاثنين" is also Monday.
_DONE_AR = (
    r"(?<!اعمال )(?<!اجتماع )(?<!يوم )"
    r"(?:كليهما|كلتيهما|(?:(?:كلا|كلتا|كلي|كلتي) )?(?:الاثنين|الاثنتين))(?!\w)"
)
_DOER_AR = r"(?:كلاهما|كلتاهما|كل منهما|كلها|جميعها|(?:(?:كلا|كلتا) )?(?:الاثنان|الاثنتان))(?!\w)"

_AUX = re.compile(
    r"(?:are|is|were|was|be|been|being|have|has|had|will|would|can|could|may|might|shall|should|"
    r"must|do|does|did|to|going(?= to)|both|all|each|also|just|already|now|still|very|quite|too|so|"
    r"rather|pretty|more|less|most|about|around|here|above|below|listed|given|named|shown|"
    r"\w+ly) "
)
_BINDS = re.compile(
    rf"(?:(?:a|an|one|a single) (?:\w+ )?(?:package|bundle|unit|pair|set|whole)\b|"
    rf"{NEEDED}|written in(?:to)?|crucial|critical|key|central|"
    r"fundamental|integral|inevitable|binding|"
    r"contractual|statutory|inseparable|interdependent|complementary|due|a given|under ?way|"
    r"in (?:the |our )?(?:\w+ )?(?:scope|contract|progress|pipeline|lease|programme|works)|"
    r"on (?:the critical path|order))\b" + FOR_ITSELF
)
_TELLS = re.compile(
    r"(?:the same\b|have|has|had|cost|take|took|last|seem|appear|sound|fit|suit|meet|met|satisf|"
    r"solv|serv|overlap|coincid|conflict|clash|exclud|replac|giv|produc|arriv|dat(?:e|es)\b|remain|stay|expir|"
    r"come (?:with|from|in|to)|came|includ|differ|var[yi]|us(?:e|es)\b|sav|carr|fac|shar|score|"
    r"requir|need|help|improv|reduc|increas|address|cover|exceed|fall|look|work|perform|aim|"
    r"allow|provid|leav|promis|appeal|convinc|pend|miss|compet|wait|impress|worr)\w*"
)
_TELLS_AR = re.compile(
    r"س?[يت](?:ستغرق|كلف|بدو|ناسب|حل|شبه|ختلف|حتاج|تطلب|حسن|وفر|حقق|قلل|خدم|تميز|تشابه|ستوفي|ملك)\w*"
)
# Adjectives that look like something done or going on.
_LIKE = (
    r"(?:(?:promis|appeal|interest|convinc|pend|miss|compet|wait|impress|worr|demand)\w*ing|"
    r"(?:interest|worr|locat|limit|intend|expect|relat|bas|detail|need)\w*ed)\b"
)
_DONE = r"(?:\w+ed|done|built|begun|paid|bought|made|undertaken|run|put|set|kept)"
_PIECE = r"\w+s (?:of|under|in|within|to) (?!(?:good|poor|high|low|similar|different|equal)\b)\w+"
# What obliges: "both plans are in our contract"
_IN_TERMS = re.compile(
    r"\b(?:in|under|by|of|into) (?:the |our |its |a |this )?(?:\w+ )?(?:contract|lease|licen[cs]e|"
    r"permit|agreement|law|rules|regulations|terms|conditions|requirements)\b"
    r"|(?<!\w)(?:في|من|ضمن|بموجب|حسب) (?:ال)?(?:عقد|رخص|ترخيص|اتفاق|قانون|شروط|متطلبات|لوائح)\w*"
)
_BINDS_AR = re.compile(
    r"(?:هما |هي )?(?:خطو|مرحل|جزا|نصف|شرط|ركيز|اساس|متطلب|مرتبط|مترابط|متلازم|متكامل|مكمل|مدرج|"
    r"مشمول|ملزم|مشروط|مشترط|مقرر|"
    r"مستحق|حزمه|وحده واحده)\w*"
)
# What an Arabic sentence says of both: an adjective ("سهلتان") or "it has" ("لهما") describes;
# a noun ("شرط", "متطلب") has to be a plain description.
_ADJ_AR = re.compile(
    r"\w{3,}(?:ان|تا|ين|ات|\u0647)|(?:ل|لدي|عند|علي|في|ب)(?:\u0647|\u0647\u0627|هما)"
)
_IS_AR = re.compile(
    r"(?<!\w)(?:و?(?:ال|لل|ل|ب)?(?:حل|خيار|اعداد|بديل|فكره|تصميم|تقدير|سعر|تكلف|جود|مخاطر|حجم|ملف|مجلد|ملحق|"
    r"مرفق|قائمه|جدول|تقرير|مستند|وثيق|شرك|مورد|مقاول|مهندس|موعد|مده|وقت|جدا|جيد|سيئ|ممتاز|معقول|"
    r"مناسب|قوي|ضعيف|كبير|صغير|رخيص|غالي|مختلف|متشابه|متقارب|متساوي|تماما|تقريبا|نفس|موقع|مساح|"
    r"مطروح|طاول|صفح|اعمال)\w*|"
    r"\u0627\w{2,3} (?:\w+ )?من|غير|ليس\w*|لا|لم|لن)(?!\w)"
)
_GIVEN = re.compile(r"\b(?:if|when|once|after|until|unless|before|as soon as|provided|that)$")
_PIECE_AR = re.compile(
    r"(?:هما |هي )?\w+ (?:(?:من|في) )?(?:نفس )?ل?(?:مشروع|خطه|برنامج|عقد|حزمه)(?!\w)"
)
_APART = re.compile(
    r"\b(?:and|while|whereas|but|though|than|unlike|like|similar\w*|resembl\w*|differ\w*|same|equal\w*|"
    r"beats?|outperform\w*|against|versus|close|near|replac\w*|revis\w*|version|update\w*)\b|[,;:]|"
    r"(?<!\w)(?:و|بينما|لكن|اما|مثل|تشبه|يشبه|(?:\u0627\w{2,3}|\w*(?:رخص|غلي|سرع|فضل|كبر|صغر|قل|كثر|حسن|شد))"
    r"(?: \w+)? من)(?!\w)"
)
_NEXT = re.compile(
    r"\b(?:then|next|afterwards|continu\w+|proceed\w*|mov(?:e|es|ing) (?:on )?to|follow\w*)\b|"
    r"(?<!\w)(?:ثم|بعدها|ننتقل|يليها|تليها|يليه)(?!\w)"
)
_WITHOUT = re.compile(r"\bwithout\b|(?<!\w)(?:بدون|دون|من غير)(?!\w)")
_NOT = re.compile(
    r"\b(?:not|never|neither|nor|cannot)\b|n't\b|"
    r"(?<!\w)(?:لا(?! (?:بد|مفر|غني))|ليس\w*|لن|لم)(?!\w)"
)


# "Both are a good fit", "both are in the annex"; "each is a step towards opening" is not clear.
_IS_A = re.compile(
    r"(?:an?|the|our|one|in|on|at|under|within|of|from|for|by|with) (?!same\b)"
    r"(?!.*\b(?:solutions?|skills?|reach|abilit\w+|results?|outcomes?|fit|match|ideas?|compromise|improvement|alternatives?|options?|rivals?|"
    r"designs?|drafts?|estimates?|quotes?|prices?(?! of)|costs?(?! of)|qualit\w+|risks?|size|range|"
    r"files?|folders?|agenda|annex|appendix|attach\w*|e?mails?|"
    r"(?<!to-do )(?:short ?)?lists?|table|documents?|reports?|pages?|"
    r"good|great|bad|poor|big|small|high|low|similar|different|equal|sensible|reasonable|strong|"
    r"weak|safe|risky|cheap\w*|expensive|firms?|suppliers?|contractors?|architects?|mind|"
    r"consideration|discussion|review|doubt|use|line|favou?r)\b)"
)
# "The inspector wants to see both plans completed"
_FINISHED = re.compile(
    r"\s*(?:(?:are|is|be|being|been|\w+ly) )*(?:done|completed?|finished|"
    r"delivered|built|implemented|installed|carried out|"
    r"running|through|in place|executed|operational|up and running)\b"
)
_ACT_AR = re.compile(
    "[وفبل]?(?:تنفيذ|انجاز|اكمال|انهاء|اتمام|اجراء|تسليم|بناء|شراء|دفع|تمويل|التزام)"
)
_DOER = re.compile(r"ال\w{3,}|\w{3,}(?:ون|ين|ات|ار|ي|و)نا")


def _describes(rest: str) -> bool:
    """Whether what follows "both plans" tells what they are like, and not that they are done."""

    said, helpers = rest.strip(), set()
    while m := _AUX.match(f"{said} "):
        helpers.add(m[0].strip())
        said = said[m.end() :].strip()
    if not said or not re.match(r"\w", said):
        return True
    if _BINDS.match(said) or _IN_TERMS.search(said):
        return False
    if {"have", "has", "had"} & helpers and "to" not in helpers and "been" not in helpers:
        return True  # "both have strong supporters"
    # "Both are required to have an inspection", "each is made up of three parts"
    if _NOT.search(rest) or _LOOKS.match(said) or re.match(rf"{NEEDED}\b|made (?:up )?of\b", said):
        return True
    may = bool(helpers & {"would", "can", "could", "may", "might"})
    if helpers & {"are", "is", "were", "was", "be", "been", "being"}:
        doing = re.match(rf"(?!{_LIKE})(?:{_DONE}|\w+ing)\b", said)
        asks = doing or re.match(_PIECE, said) or re.match(r"(?:part of|what)\b", said)
        return may or not (asks or _IS_A.match(said))
    return may or bool(_TELLS.match(said))


def _describes_ar(before: str, rest: str) -> bool:
    said, verb = rest.strip(), (before.split() or [""])[-1]
    if re.match(rf"(?:هما |هي )?(?:{NEEDED_AR}|لا (?:بد|مفر|غني))", said):
        return False
    if _BINDS_AR.match(said) or _PIECE_AR.match(said) or _IN_TERMS.search(said):
        return False
    if re.fullmatch(r"س?[يت]\w{2,}", verb):  # the verb comes first: "ستبدا الخطتان"
        return bool(_TELLS_AR.fullmatch(verb) or _LOOKS.fullmatch(verb))
    first = (said.split() or [""])[0]
    if _TELLS_AR.fullmatch(first) or _LOOKS.fullmatch(first):
        return True
    if re.fullmatch(r"س[يت]\w{2,}", first):
        return False
    alone = len(said.split()) < 2
    return alone or bool(_ADJ_AR.fullmatch(first) or _IS_AR.search(said))


def _done_to(before: str) -> bool | None:
    """Whether the words before "both plans" do something with them ("we signed for ..."), or
    only look at them; None when nothing before them is about them. The one who does it can
    stand in between in Arabic ("اعد المقاول الخطتين")."""

    if m := re.search(rf"^(.*?)(?:{_WITHOUT.pattern})$", before):
        # "Without both we lose the grant", "there is no opening without both"
        return not m[1].strip() or bool(re.search(rf"{_NOT.pattern}|\bno\b", m[1]))
    m = re.search(rf"([\w']+)(?: {_WITH})?$", before)
    if not m:
        return None
    does = m[1]
    # "The older of the two", "nobody wants both"
    if re.search(
        r"(?:^| )(?:\w+(?:er|est)|best|worst|one|each|any|which|neither|none) of$", before
    ):
        return False
    if re.search(r"\b(?:nobody|no ?one|none)\b|(?<!\w)لا احد(?!\w)", before):
        return False
    if re.search(r"(?:^| )لكل(?: من)?$| (?:about|between|حول|بشان|بخصوص|عن|بين)$", before):
        return False
    if _DOER.fullmatch(does):
        does = (before[: m.start()].split() or [does])[-1]
    if _OPENS.fullmatch(does) or _SAYS.fullmatch(does) or re.fullmatch(r"§?\d+", does):
        return None
    words = before.split()
    acts = not ARABIC.search(does) or _ACT_AR.match(does)  # "طلب تنفيذ الخطتين"
    if not acts and len(words) > 1 and _LOOKS.fullmatch(words[-2]):
        return False  # the one who looked stands in between: "راجع مهندس الخطتين"
    return not (DENIED.search(f"{before} ") or _LOOKS.fullmatch(does))


def _follows(between: str) -> bool:
    """Whether one plan needs, enables or follows the other: "the roof plan ... the walls plan"."""

    if _WITHOUT.search(between):
        alone = re.search(
            r"\b(?:can|could|may|works?|even|well|fine)\b|(?<!\w)[يت](?:مكن|عمل)", between
        )
        return bool(_NOT.search(between) or "only" in between or not alone)
    if _NEXT.search(between) or re.search(r"\bif\b.*(?:\bnot\b|n't\b)", between):
        return True
    # "The walls plan cannot start until the roof plan is finished"
    if _NOT.search(between) and re.search(r"\b(?:until|unless|before)\b|(?<!\w)قبل(?!\w)", between):
        return True
    if _APART.search(between) or _NOT.search(between):
        return False
    return bool(between.strip())


def of_all(text: str, labels: list[str]) -> bool:
    """Whether the text says something of all the names that may mean that all of them are to be
    done, and is not plainly a look at them, a description or a refusal."""

    for sentence in marked_sentences(text, labels):
        if _NONE_LEFT_OUT.search(sentence):
            return True
        against = _AGAINST.search(sentence) and not _WITHOUT.search(sentence)
        if re.search(r"[?؟¤]", sentence) or _ONE_OF.search(sentence) or against:
            continue
        said = _ONLY_WAY.sub("bound ", sentence)
        for m in _ALL.finditer(said):
            before, rest = said[: m.start()].rstrip(), said[m.end() :]
            done = _done_to(before)
            if _FINISHED.match(rest) and (_GIVEN.search(before) or not DENIED.search(f"{before} ")):
                done = True
            if done is None and not DENIED.search(f"{before} "):
                is_all = re.search(r"\w (?:is|are|was|were)(?: for)?$", before) and not re.match(
                    r"\s*\w", rest
                )
                done = bool(is_all) or not _describes(rest)
            if done:
                return True
        for m in re.finditer(_DONE_AR, said):
            before = said[: m.start()].rstrip()
            if _done_to(before) or (not before and not _describes_ar("", said[m.end() :])):
                return True
        for m in re.finditer(_DOER_AR, said):
            before, rest = said[: m.start()], said[m.end() :]
            if not (_NOT.search(before) or _describes_ar(before, rest)):
                return True
        for m in re.finditer(rf"{NAME} (?P<between>[^§]*?) ?(?={NAME})", said):
            if not re.search(GROUP, said) and _follows(m["between"]):
                return True
    return False


__all__ = ["of_all"]
