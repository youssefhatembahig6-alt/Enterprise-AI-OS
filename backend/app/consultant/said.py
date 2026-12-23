"""What the employee says beside the question and its figures, when only the names of the costs
show what could be chosen (``alternatives``).

There is always another way to say that two things are both needed, and choosing between them is
then a wrong answer. So a joint need is not looked for here. Costs compete only while nothing else
is said, or when the employee says in so many words that one may be taken without the others
(``one``). Whatever else is said, understood or not, is asked about (``other``)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

from app.consultant import amounts
from app.consultant.alternatives import (
    GROUP,
    NEEDED,
    NEEDED_AR,
    STUDY_AR,
    Told,
    called,
    marked_sentences,
    the_plans_are_all,
)
from app.consultant.intent import main_question
from app.consultant.words import ARABIC, bare, leftover, plain

# -- what is known to add nothing ------------------------------------------------------------------


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# A sentence that only gives a figure: these words, the names of the costs and an amount.
_FIGURE = _words(
    "the an of is are was were at for in on to by our us we have has it and with while whereas "
    "based given cost costs costed costing price priced prices amount amounts total totals overall "
    "whole complete full estimate estimates estimated expected quoted about around approximately "
    "roughly nearly will would be come comes vat tax taxes including excluding incl excl per year "
    "years yearly annually month monthly budget budgeted investment outlay approved official "
    "available currently figure figures million thousand eur usd gbp egp sar aed euro euros "
    "dollars pounds "
    "تكلفه تكلفتها تكلفته تكاليف تكلف يكلف تكلفنا يكلفنا ستكلف سيكلف ستكلفنا سيكلفنا كلفه سعر "
    "سعرها سعره اجمالي اجماليه مبلغ قيمه قدرها قدره تبلغ يبلغ حوالي نحو تقريبا هي هو من في علي الي "
    "اما بينما بناء ميزانيه ميزانيتنا معتمده لدينا سنويا شهريا شامل شامله ضريبه مليون الف "
    "يورو دولار جنيه ريال درهم كامله كلي كليه مقدره متوقعه"
)
_NEEDS_MONEY = re.compile(
    r"(?<=§\d) (?:needs|requires)(?= (?:an? \w+ of )?(?:about |around )?¤)|"
    r"(?<!\w)[يت](?:حتاج|تطلب)(?= (?:الي )?(?:(?:حوالي|نحو) )?¤)"
)
_REQUEST = re.compile(
    r"(?:(?:and|also|please|then|hi|hello|kindly|و|من فضلك|لو سمحت) ?)*(?:why|explain(?: why)?|"
    r"thanks?|thank you|(?:give|tell|show) (?:me |us )?(?:the |your )?(?:reasons?|why)|"
    r"what (?:are|is) the (?:main |key )?(?:risks?|reasons?|benefits?)|"
    r"what (?:do|would) you (?:recommend|advise|suggest|think)|(?:help|advise|tell) (?:us|me)|"
    r"(?:compare|weigh|rank|evaluate|assess) (?:them|both|these|the|two|three|all|of|options| )+|"
    r"ولماذا|لماذا|وليه|ليه|اشرح(?: السبب)?|شكرا|ما (?:هي )?(?:المخاطر|الاسباب)|"
    r"(?:ساعد|انصح|اخبر)(?:نا|ني)|قارن (?:بين )?(?:هما|الاثنين|كلها))?[ .!?؟]*"
)
# What a question may hold besides asking: a reason, a condition, or a word for all of them.
_CLAUSE = re.compile(
    r"[,،;:()\u2013\u2014]|\s-\s|\b(?:given|since|because|as|if|when|whenever|while|although|"
    r"though|but|that|who|whose|knowing|seeing|considering|provided|assuming|even|where|until|"
    r"unless|so|whereas|after|before|once|despite|and(?= (?:why|we|it|they|both|all|not|is|are)))\b"
    r"|(?<!\w)(?:علما|لان|لانه|لاننا|بما|حيث|اذا|مع|رغم|لكن|التي|الذي|بينما|عندما|طالما|"
    r"و(?=لماذا|نحن|كل|هما|لا|هل))"
)
_IF_ANY = re.compile(r",? if (?:any|either)\b")
_ASKS = re.compile(
    r"\b(?:which|what|how|should|shall|do|does|is|are|can|could|would|will|recommend|advise|"
    r"suggest|choose|pick|select|decide)\b|(?<!\w)(?:اي|ايه|ايهما|ايهم|ايها|هل|ما|ماذا|\w?ختار\w*|"
    r"\w?ختيار)(?!\w)"
)
_WHICH_OF = re.compile(
    r"\bwhich (?:one )?of (?:these|those|them|the)(?: (?:two|three|four|five))?\b|"
    r"(?<!\w)اي (?:من )?(?:هذه |هاتين |هذين )?(?:الاثنين|كلها)(?!\w)"
)
_PLACE = re.compile(r"(?:for|in|at|regarding|concerning|about|as for|بخصوص|بالنسبه ل\w*|في|ل\w+)\b")
_ALL = re.compile(
    r"\b(?:both|all|each|every\w*|either|neither|none|no|not|never|nothing|nobody|cannot|\w+n't|"
    r"pair|lot|set|whole|entire\w*|together|jointly|package|bundle|two|three|four|five|without|"
    rf"mandate\w*|oblig\w*|{NEEDED})\b|(?<!\w)(?:كل\w*|جميع\w*|كاف\w*|معا|الاثن\w+|لا|لن|ليس\w*|"
    rf"بدون|دون|حزمه|{NEEDED_AR})(?!\w)"
)


def _only_figures(sentence: str, known: frozenset[str]) -> bool:
    """ "The safety plan costs ¤ and the drainage plan ¤": every name has its own amount."""

    sentence = _NEEDS_MONEY.sub(" ", sentence)
    names, sums = len(re.findall(r"§\d+", sentence)), sentence.count("¤")
    return 0 < sums >= names and not leftover(sentence, known)


def _only_asks(question: str, known: frozenset[str]) -> bool:
    """Whether a question only asks what to choose, for what."""

    asked = False
    for clause in _CLAUSE.split(_IF_ANY.sub("", _WHICH_OF.sub("which ", question))):
        part = clause.strip(" .!?؟")
        if _REQUEST.fullmatch(part) or not leftover(part, known):
            continue
        if _ALL.search(part):
            return False
        if not asked and _ASKS.search(part):
            asked = True
        elif not (_PLACE.match(part) and len(part.split()) < 6):
            return False
    return True


# -- what says that one is chosen ------------------------------------------------------------------

# A whole sentence is read, word for word: "we cannot select just one of these plans" holds "select
# just one of these plans", and says the opposite. So does "we can do one of them this month": what
# is not known here ("this month", "first", "the insurer wants") leaves it open.
_N = (
    r"(?:options?|plans?|ones|projects?|proposals?|offers?|sites?|items?|things?|schemes?|"
    r"alternatives?|suppliers?)"
)
_THESE = (
    rf"(?:them|(?:these|those|the|our)(?: (?:two|three|four|five))?(?: {_N})?|§\d+(?:,? and §\d+)+)"
)
_ONE = (
    r"(?:(?:only|just|exactly|at most|no more than) )?(?:one|a single one|a single option|"
    rf"the (?:best|better|right) (?:one|option))(?: option)?(?: of {_THESE})?(?: only)?"
)
_ANY = rf"(?:either|any(?: one)?(?= of))(?: one| option)?(?: of {_THESE})?"
_OR = r"(?:either )?§\d+(?:,? §\d+)*,? or §\d+"
_PICK = rf"(?:{_ONE}|{_ANY}|{_OR}|one option or the other|one or the other)"
# Who decides. What a law or an insurer wants "one of" can be one of them in particular.
_WHO = (
    r"(?:we|i|you|management|(?:the|our) (?:board|company|management|team|project|client|owner|"
    r"committee|manager|director|department))"
)
_CAN = (
    r"(?:can|could|may|must|should|shall|will|would|only|just|simply|have to|has to|need to|"
    r"needs to|want to|wants to|would like to|(?:are|is) (?:going|able|free|allowed) to|"
    r"intends? to|plans? to|ha(?:ve|s) decided to|(?:has |have )?(?:asked|told|wants|allows) us to)"
)
_DO = (
    r"(?:choose|pick|select|do|take|fund|finance|buy|purchase|build|open|afford|approve|accept|"
    r"adopt|carry out|implement|pay for|go (?:with|for|ahead with)|proceed with|invest in|"
    r"commit to|sign(?: up)?(?: for)?|live with|settle (?:on|for)|decide on|"
    r"have (?:the |enough )?(?:(?:money|budget|room|funds|staff|time|space) )?for)"
)
_DONE = (
    r"(?:chosen|picked|selected|done|taken|funded|financed|bought|built|opened|approved|accepted|"
    r"adopted|carried out|implemented)"
)
_NOT = (
    r"(?:cannot|can't|can not|could not|couldn't|will not|won't|would not|do not|don't|does not|"
    r"doesn't|must not|should not|are not (?:going|able) to)"
)
_BOTH = (
    rf"(?:(?:both|all(?: (?:two|three|four|five))?)(?: (?:of )?{_THESE}| {_N})?|the two(?: {_N})?)"
)
_ENOUGH = (
    r"(?:is|will be|would be) (?:enough|sufficient|plenty|fine|acceptable|ok(?:ay)?|"
    r"all (?:that )?we need)(?: (?:for|with) us)?"
)
_CHOICE = (
    # "We can only afford one plan", "choose one of them", "we will fund either plan"
    rf"(?:please )?(?:{_WHO} )?(?:{_CAN} )*(?:{_DO}|needs?|wants?) (?:only |just )?{_PICK}"
    rf"(?:,? (?:but )?not {_BOTH}| and (?:drop|skip|leave|reject|shelve|cancel) the others?)?"
    rf"|(?:please )?(?:recommend|suggest|name|help us (?:to )?(?:choose|pick|select)) "
    rf"(?:(?:me|us) )?{_PICK}"
    r"|(?:the|our) (?:budget|money|funds?) (?:only )?(?:covers?|allows?(?: for)?|is enough for) "
    rf"(?:only |just )?{_ONE}"
    # "Only one of them will be built", "one plan is enough", "either would do"
    rf"|(?:only|just) one(?: option)?(?: of {_THESE})? (?:(?:can|will|may|should|is to|would) "
    rf"(?:be {_DONE}|go ahead|proceed|win)|is (?:needed|necessary|possible|affordable))"
    rf"|(?:only|just) one(?: option)?(?: of {_THESE})? (?:is|gets|is being|is getting) {_DONE}"
    rf"|one(?: option)?(?: of {_THESE})? will be (?:chosen|picked|selected)"
    rf"|(?:{_ONE}|{_ANY}) (?:{_ENOUGH}|(?:will|would) (?:do|suffice|work))"
    rf"|{_ANY} (?:can|may|could) be (?:left out|dropped|skipped|omitted)"
    r"|(?:only|just) one(?: option)?(?:,? please)?"
    # "They are alternatives", "it is one or the other", "our options are ... and ..."
    rf"|(?:{_THESE}|they|both(?: options)?) (?:are|is) (?:mutually exclusive|(?:the |our |two )?"
    rf"(?:alternatives|rivals|(?:competing|alternative|rival|the only|our) {_N}))"
    r"(?: (?:to|of) (?:each other|one another))?"
    rf"|(?:{_THESE}|they) (?:compete|(?:exclude|replace|rule out|compete with) (?:each other|"
    r"one another))"
    rf"|(?:it (?:is|will be|must be|has to be|can only be) )?"
    rf"(?:{_OR}|(?:either )?one(?: option)? or the other)"
    r"(?:,? (?:but )?not both)?"
    r"|(?:our|the) (?:options|alternatives|choices) are (?:either )?§\d+(?:,? §\d+)*,? (?:and|or) "
    r"§\d+"
    # "We have to choose between the two plans"
    rf"|(?:(?:{_WHO} )?(?:{_CAN} )*(?:choose|pick|select|decide)|we are (?:choosing|deciding|torn)|"
    rf"(?:it is a|(?:our|the)) choice(?: is)?) between (?:{_THESE}|{GROUP})"
    rf"|we are weighing (?:up )?(?:{GROUP}|§\d+ (?:or|against|versus) §\d+)"
    # "We do not need both", "we cannot afford both plans"
    rf"|{_WHO} {_NOT} (?:(?:have|need|want|wish|intend|plan) to )?(?:{_DO}|need|want|require) "
    rf"{_BOTH}"
    rf"|(?:there is no need|it is not (?:necessary|required)) (?:for|to {_DO}) {_BOTH}"
    rf"|there is (?:only )?(?:money|budget|room|funding|space|time) for {_ONE}"
    r"|(?:but )?not both"
)
_KIND_AR = r"(?:خطه|خيار|مشروع|موقع|عرض|مستودع|بند|بديل)"
_ONE_AR = (
    rf"(?:{_KIND_AR} )?(?:واحده?|واحدا|احد(?:ي|اهما|هما|اها|ها|هم)?)"  # noqa: RUF001
    r"(?: (?:فقط|منهما|منها|منهم|من (?:الاثنين|الاثنتين|كلها|هذه)|الاثنين|لا غير))*"
)
_PICK_AR = rf"(?:{_ONE_AR}|(?:اي (?:(?:{_KIND_AR}|واحده?|من) ?)*(?:منهما|منها|الاثنين)?))"
_PAY_AR = r"(?:تمويل|شراء|تحمل|دفع|ن(?:مول|شتري|تحمل|دفع))"
_DO_AR = (
    rf"(?:(?:س|سوف )?(?:{_PAY_AR}|ن(?:ختار|نفذ|بني|فتح|عتمد|اخذ))|اختيار|تنفيذ|بناء|فتح|اعتماد)"
)
_CAN_AR = (
    r"(?:(?:نحن|يجب|ينبغي|علينا|يمكننا|يمكن|نستطيع|نريد|نود|نحتاج|فقط|ان|الي|علي|قررنا|نقدر) )*"
)
_BOTH_AR = r"(?:(?:كلا|كلتا|كلي|كلتي) )?(?:الاثنين|الاثنتين|كليهما|كلتيهما)"
_CHOICE_AR = (
    rf"{_CAN_AR}(?:{_DO_AR} |نحتاج (?:الي )?|نريد |يلزمنا |اختر |اختاروا )(?:فقط )?{_PICK_AR}"
    rf"(?:،? و?ليس {_BOTH_AR}(?: معا)?)?"
    rf"|(?:يكفينا|يكفي|تكفينا|تكفي) (?:{_DO_AR} )?{_ONE_AR}"
    rf"|(?:لدينا|عندنا) (?:ما يكفي|ميزانيه) (?:فقط )?ل{_ONE_AR}"
    rf"|(?:ميزانيتنا|الميزانيه) (?:تكفي|لا تكفي الا) ل{_ONE_AR}"
    rf"|(?:لن|لا) (?:{_DO_AR}|نحتاج(?: الي)?|نريد) (?:سوي|الا|غير) {_ONE_AR}"
    rf"|{_PICK_AR} ?(?:تكفي|يكفي|كافيه|كاف|كافي)"
    r"|(?:الاثنان|الاثنين|هما|هي|كلاهما|كلها|هذه) (?:بدائل|بديلان|بديلتان|(?:بديلان |خياران )?"
    r"(?:متنافسان|متنافستان))"
    rf"|{_CAN_AR}(?:ال)?(?:اختيار|نختار|نقرر|نفاضل|مفاضله) "
    r"بين(?:هما|ها| (?:الاثنين|كلها|هما|"  # noqa: RUF001
    r"§\d+ و ?§\d+))"
    rf"|{_CAN_AR}(?:{_DO_AR} )?(?:اما )?§\d+ (?:او|واما|ام) §\d+"
    # "معا" (together) can mean "at the same time", except of a need or a payment.
    rf"|(?:لا|لن) (?:نستطيع|يمكننا|نقدر|نريد|ننوي)(?: ان| علي)? "
    rf"(?:{_PAY_AR} (?:(?:تكلفه|كلفه|تكاليف|ثمن) )?{_BOTH_AR}(?: معا)?|{_DO_AR} {_BOTH_AR})"
    rf"|(?:(?:ال\w+ )?لا (?:نحتاج|نريد|[يت](?:تطلب|حتاج|ستلزم))(?: الي)?(?: تنفيذ)?|(?:ليس من "
    rf"الضروري|ليس ضروريا|لا (?:داعي|ضروره|حاجه)) (?:الي |ل)?{_DO_AR}) {_BOTH_AR}(?: معا)?"
)
_STATES = re.compile(
    r"(?:(?P<before>.*?)(?:,|\s) ?(?:but|so|therefore|hence|لذلك|لذا|لكن|ولكن) )?"
    rf"(?:{_CHOICE}|{_CHOICE_AR})(?:,? (?:and |of which |و ?)?(?:{_CHOICE}|{_CHOICE_AR}))?"
    r"(?:,? (?:because|since|لان\w*) (?P<after>.*))?"
)
_SHORT = ((re.compile(r"\bit's\b"), "it is"), (re.compile(r"(?<=\w)'re\b"), " are"),
          (re.compile(r"(?<=\w)'ll\b"), " will"), (re.compile(r"(?<=\w)'ve\b"), " have"),
          (re.compile(r"(?<=\w)'d\b"), " would"))  # fmt: skip
_PRICED = re.compile(r"(?: (?:at|for|costs?|ب)| ?[:(])? ?¤ ?\)?")
# "We need one plan for the Aswan depot": what a choice is for, at the end of the sentence.
_FOR = re.compile(
    r" (?:(?:for|in|at|في) (?P<what>(?:[^\W\d_]+ ?){1,5})"
    r"|(?P<to>ل[^\W\d_]{3,}(?: [^\W\d_]+){0,3}))(?P<end>[ .!]*)$"
)
_TO_CHOOSE = re.compile(
    rf"(?:{_WHO} )?(?:{_CAN} )*(?:choose|pick|select|recommend|suggest|compare) "
    rf"(?:an?|one|the) {_N}"
    rf"|{_CAN_AR}(?:اختيار|نختار) {_KIND_AR}"
)
# Beside a clear choice, what takes it back: a duty or a "not" anywhere, and anything that is
# said of the plans afterwards ("we need only one of them. The other one follows next year").
_DENIES = re.compile(
    r"\b(?:not|never|no|neither|nor|nothing|nobody|cannot|\w+n't|without|if|unless|until|whether|however|"
    r"although|though|actually|still|insist\w*|demand\w*|forb\w+|prohibit\w*|oblig\w*|bound|"
    r"bind\w*|forced?|compel\w*|illegal|unlawful|everything|lot|pair|set|package|bundle|together|"
    rf"jointly|wrong|impossible|refus\w*|{NEEDED})\b"
    r"|\b(?:must|needs?|ha(?:ve|s) to|requir\w+|wants?)\b.*(?:§|\b(?:options?|them|both|all|each|"
    r"two|three|these|those|either|one)\b)"
    r"|\b(?:when|once|after|only)\b.*(?:\b(?:both|all|each)\b|§\d+ and §)"
    r"|(?<!\w)(?:لا|لن|ليس\w*|لم|غير|بدون|دون|الا|اذا|لكن|ولكن|معا|ممنوع|يمنع|ملزم\w*|كل|كلها|جميع\w*|"
    rf"يجب|علينا|{NEEDED_AR})(?!\w)"
)

_OF_THEM = re.compile(
    r"§|\b(?:them|they|these|those|one|ones|first|second|third|last|others?|rest|remaining)\b"
    r"|(?<!\w)(?:هما|هي|هم|هذه|هذان|هاتان|الاخري|الاخر|الاولي|الاول|الثانيه|الثاني|الباقي\w*|"
    r"\w+(?:هما|يهما))(?!\w)"
)


def _for_what(sentence: str, subject: set[str]) -> str:
    """The sentence without what it is for: the thing that the question is about, or anything when
    the sentence only says that a choice is to be made."""

    if m := _FOR.search(sentence):
        what, before = m["what"] or m["to"], sentence[: m.start()]
        about_it = {bare(w) for w in what.split()} <= subject
        if about_it or (_TO_CHOOSE.fullmatch(before) and not _ALL.search(what)):
            return before + m["end"]
    return sentence


def _stated(sentence: str) -> re.Match[str] | None:
    """The sentence when all of it says that one is to be chosen."""

    said = " ".join(_PRICED.sub(" ", sentence).split())
    for short, long in _SHORT:
        said = short.sub(long, said)
    return _STATES.fullmatch(said.strip(" .!;،,"))


def about(text: str, names: list[str], figures: Iterable[str]) -> Told:
    """What the text says beside its question and its figures. ``names``: the costs that could be
    options, as this text writes them; ``figures``: the names of all amounts given."""

    def says_more(name: str) -> bool:
        """ "Safety plan (mandatory)", "safety plan that nobody may skip"."""
        words = " ".join(w for w in re.findall(r"\w+", plain(name)) if w not in _FIGURE)
        return bool(_ALL.search(plain(name)) or _CLAUSE.search(words))

    if any(map(says_more, names)):
        return Told("other")
    labels = [plain(f) for f in figures if not says_more(f)]
    known = _FIGURE | leftover(" ".join(labels), _FIGURE)
    subject = {bare(w) for w in plain(main_question(text)).strip(" ?؟.").split()}
    asked, chosen, others, of_them = False, [], [], []
    for whole in marked_sentences(text, names):
        sentence = _for_what(whole, subject)
        if _REQUEST.fullmatch(sentence) or _only_figures(sentence, known):
            continue
        if not asked and _ASKS.search(sentence) and re.search(r"[?؟]", sentence):
            asked = True
            if not _only_asks(sentence, known):
                others.append(sentence)
                of_them += [part for part in _remarks(sentence) if _of_all(part, len(names))]
        elif m := _stated(sentence):
            chosen.append(sentence)
            others += [part for part in (m["before"], m["after"]) if part]
        elif not _TO_CHOOSE.fullmatch(sentence.strip(" .!")):
            others.append(sentence)
    of_them += [
        s
        for s in others
        if not re.search(r"[?؟]", s)
        and (_OF_THEM.search(s) or _ALL.search(s) or _of_all(s, len(names)))
    ]
    if chosen and not (any(map(_DENIES.search, others)) or any(map(_takes_back, of_them))):
        return Told("one", tuple(chosen))
    return Told("other" if others or chosen else "nothing")


# -- what is said of all the options that were named -----------------------------------------------

# Options that are named compete until something is said of them together that may mean they do not:
# "both are under contract", "we owe the price of the two", "neither can be cancelled". There is
# always another way to say so, so no duty is looked for here. What is looked for is whether a
# sentence speaks of the options as a group, which only a few small words can do, and whether it is
# one of the few remarks that are known to leave the choice open. All others are asked about.
_AUX = (
    r"(?:are|is|was|were|be|been|have|has|had|will|would|must|should|shall|can|cannot|could|may|"
    r"might|needs?|do|does|did|\w+n't)"
)
_GROUP = re.compile(
    # What only looks like it: "neither noise nor dust", "each month", "the cheaper one".
    r"\beither (?:way|case|event)\b|\beither (?!one\b|of\b|options?\b)\w+(?: \w+)? or\b"
    rf"|\bneither (?!one\b|of\b|options?\b|{_AUX}\b)\w+(?: \w+)? nor\b"
    rf"|\bboth (?:(?:the|our|an?) (?:(?!{_AUX}\b)[a-z]+ ){{1,3}}|(?!(?:options?|of|{_AUX}|"
    r"(?!speed)\w+ed)\b)"
    r"[a-z]+ )and (?:(?:the|our|an?) )?[a-z]+|\b(?:each|these) (?:day|week|month|quarter|year|"
    r"time)s?\b|\bthose who\b"
    r"|\b(?:the|an?|this|that|which\w*|no|any)(?: (?!other\b)\w+)? one\b(?! (?:and|or|but) "
    r"(?:not )?the other)"
    r"|(?:in|under) (?:both|any|each|every|all) (?:cases?|events?|scenarios?)\b"
    r"|(?:يوم |مساء |صباح )الاثنين|(?<!\w)الاثنين (?:القادم|المقبل|الماضي|الموافق)"
    r"|(?<!\w)(?:مهما|درهما)(?!\w)"
    r"|(?P<all>\b(?:both|either|neither|each|none|them|they|these|those|everything|all of it|"
    r"it all)\b|\b(?:the|these|those) (?:(?:whole|full|entire) )?(?:two|three|four|five|(?:pair|"
    r"lot|"
    r"set|package|bundle)(?! of (?!them|these|those|both)))\b|\ba (?:package|bundle|pair)\b(?! of)"
    r"|\b(?:the )?(?:first|former) (?:and|or) (?:the )?(?:second|latter)\b"
    r"|\bthe (?:first|former)\b.*\bthe (?:second|latter)\b"
    rf"|\bthe (?:second|latter)(?= {_AUX}\b|[.,;:!?)]|$)"
    # What was agreed for the options: "the contracts are signed", "we paid two deposits".
    r"|\b(?:contracts|agreements|orders|purchases|deposits|invoices|commitments|deals|leases)\b"
    r"|\b(?:are|is|be|been|come|comes|go|goes|sold) (?:\w+ )?(?:together|jointly)\b"
    r"|(?:'s|\b(?:is|are|was|were|been)) all\b"
    r"|\bno (?:(?:other|real) )?(?:choice|alternative)(?= (?:but|to|than|here|left)\b|[.,;!]|$)"
    rf"|\b(?:every|all)(?= (?:one|of|two|three|four|five|options?|these|those|{_AUX})\b|"
    r"[.,;:!?)]|$)"
    r"|\bthe others?(?! (?!one\b|options?\b|later\b|next\b|too\b|in\b|on\b|at\b|by\b|after\b|"
    rf"follows?\b|comes?\b|{_AUX}\b)\w)"
    r"|(?:^|\b(?:the|our|these|those|two|three|four|other|of|for|their|and|such|no) )options\b"
    rf"|\bone(?: option)?(?: (?:alone|only|by itself|on its own))?(?= {_AUX}\b|[.,;:!?)]|$)"
    r"|\bone (?:(?:and|or|but) (?:not )?the other|after)\b|\beach other\b"
    r"|(?<!\w)(?:و|ف|ب|ل|ك)?(?:كلا|كلتا|هاتان|هاتين|هذان|هذين|كلها|جميعها|كل منها|كل شيء|"
    r"(?:ال|لل)?اثن(?:ان|ين|تان|تين)|ال\w{3,}ت(?:ان|ين)|\w*هما|الكل|"
    # "العقدين" (the two contracts), and not "الموظفين" (the staff) or "القوانين" (the laws)
    r"ال[^\Wمتا][^\Wا](?:(?!ا)\w){1,4}ين|"  # noqa: RUF001
    r"ال\w{3,}ان (?!هذا|هنا|لنا|جدا|كما|مما|الا|اذا|ايضا|غدا)\w{2,}(?:ان|ا)|"  # noqa: RUF001
    r"الاولي? (?:\w+ )*و?الثانيه?|"
    r"(?:ال)?(?:عقود|طلبيات|فواتير|دفعات|التزامات|اتفاقيات|اتفاقات|مشتريات)|"
    rf"(?:و|ف|ب|ل)?(?:كل|جميع) (?:{_KIND_AR}|ال(?:خطط|خيارات|عروض|مشاريع|مشروعات|مواقع|بدائل))|"
    r"^ال(?:خطط|خيارات|عروض|مشاريع|مشروعات|بدائل))(?!\w)"
    r"|^(?:و|ف)?(?:هي|انها)(?!\w)|^(?:(?!ال\w+(?:ه|ات)(?!\w))\w+ )*(?:علي|من|ل|ب|في|الي)ها(?!\w)"  # noqa: RUF001
    r"|(?<!ال)(?<!\w)(?:و|ب|ل)?الاخري?(?!\w)"
    r"|(?<!\w)واحده?(?: \w+)? (?:لا|لن|ليس\w*)(?!\w)|(?<!\w)(?:لا|لن) [يت]كفي "
    r"(?:\w+ )?واحد\w?(?!\w))"
)
_OF_KIND = re.compile(r"(?<!\w)ال(?!اثن)\w+ الاخري?(?!\w)")  # "the other departments"
# "Whichever of them we choose": which one it is, and not all of them.
_WHICH_IT_IS = re.compile(
    r"\b(?:whichever|whatever|(?:regardless of|no matter|irrespective of) (?:which|what|the))\b"
    r"(?: (?:one|option|options))?(?: of (?:them|these|those|both|the (?:two|three|four|options)))?"
    r"(?: (?!(?:both|all|they|them|each|these|those|neither|either)\b)[^\s,;.]+){0,6}"
    r"|(?<!\w)(?:ايا كان\w*|اي كان\w*|مهما كان\w*)(?: \w+){0,2}"
)
_TOGETHER = "both options"  # what stands for two or more names that are joined
_REF = (
    r"(?:both|all|each|either|neither|these|those|they|them|the two|the three)(?: one)?"
    rf"(?: (?:of )?(?:them|these|those|the))?(?: (?:two|three|four))?(?: (?:{_N}|bids?|quotes?))?"
    r"|(?:the|our) options"
)
_REF_AR = (
    r"both options|(?:(?:كلا|كلتا) )?(?:ال|لل)?اثن(?:ان|ين|تان|تين)|(?!و)\w*هما|كلها|جميعها|"
    r"(?:كل|اي) منه\w+"
)
# Who does it: "our engineers", and not "the city signed".
_BY = (
    r"(?:we|i|they|management|(?:the|our|an?|two|some|its)(?: (?!(?:and|or|but|the|which|that|"
    r"who)\b|"
    r"(?!asked)\w+ed\b)\w+){1,4}?)"
)
_BY_AR = (
    r"(?:(?:قد|لقد|سوف|ان|يجب|نريد|نود|علينا|يمكننا|بعد|تم|تمت|جرت|جري|لم|لا|نحتاج|يلزم|"
    r"الي|ال\w+) ){0,3}?"
)
# Words that begin something new about the options: the rest of a remark that is known holds none.
# (May is a month after these.)
_MONTH = "".join(rf"(?<!\b{w} )" for w in ("in", "by", "until", "before", "last", "next", "since"))
_ON = (
    r"(?:(?!\b(?:both|all|each|either|neither|they|them|we|and|but|so|"
    rf"{_AUX.replace('may|', f'{_MONTH}may|')})\b)[^,;:()§])"
)
_WHEN = (
    r"(?: (?:carefully|closely|thoroughly|in detail|again|already|now|first|briefly|recently|"
    r"yesterday|today|at length|side by side|with each other))*"
    rf"(?: (?:last|this|next|in|on|by|with|for|against|before|at|during|from|using) {_ON}+)?"
)
_LOOK = (
    r"(?:compar(?:e|es|ed|ing)|review(?:s|ed|ing)?|evaluat(?:e|es|ed|ing)|assess(?:es|ed|ing)?|"
    r"consider(?:s|ed|ing)?|stud(?:y|ies|ied|ying)|discuss(?:es|ed|ing)?|inspect(?:s|ed|ing)?|"
    r"visit(?:s|ed|ing)?|examin(?:e|es|ed|ing)|rank(?:s|ed|ing)?|analy[sz](?:e|es|ed|ing)|"
    r"see|seeing|look(?:s|ed|ing)? at|weigh(?:s|ed|ing)?(?: up)?|decide (?:on|about|between))"
)
_LOOKING = (
    r"comparisons?|reviews?|evaluations?|assessments?|inspections?|discussions?|analys[ie]s|"
    r"audits?|"
    r"stud(?:y|ies)|information"
)
_AGREED = (
    r"(?:committed(?: to)?|signed(?: (?:for|up for|a contract for))?|ordered|bought|purchased|"
    r"booked|"
    r"contracted(?: for)?|under contract(?: for)?|bound(?: to)?|agreed(?: to)?)"
)
_TO_DO = (
    r"(?:do|doing|fund|funding|financ(?:e|ing)|buy|buying|build|building|choos(?:e|ing)|tak(?:e|"
    r"ing)|"
    r"pay for|paying for|hav(?:e|ing)|open|opening|carry(?:ing)? out|implement(?:ing)?)"
)
_TOO_MUCH = (
    r"(?:out of the question|(?:im|not )possible|unaffordable|unnecessary|not necessary|wasteful|"
    r"pointless|too (?:much|expensive|costly)|not an option|no option)"
)
_BINDING = r"(?:mandatory|compulsory|required|needed|necessary|essential|obligatory|binding|urgent)"
_THE_OTHER = r"(?:the other(?: one| option)?|§\d+)"
_COUNT = (
    r"(?:about |around |only |just |roughly |nearly |at least |up to )*(?:\d[\d.,]*|an?|one|two|"
    r"three|"
    r"four|five|six|seven|eight|nine|ten|eleven|twelve|half an?)"
)
_LASTS = (
    rf"(?:(?:would|will|should|can|may) )?(?:takes?|lasts?|needs?|requires?|covers?|runs? for) "
    rf"{_COUNT}(?: (?:more |working |square |cubic )?\w+)?(?: (?:to|each|longer|less|more) ?\w*)?"
)
_ONE_OF = r"(?:§\d+|both options|both|each(?: option| one)?|they)"
_THEIR_PRICE = (
    r"(?:both|the|these|those|all|each|either|neither|the two|our)(?: of)?(?: the)?"
    r"(?: (?:total|quoted|listed|stated|given|two|three))*"
    r" (?:prices?|costs?|quotes?|figures?|totals?|estimates?|amounts?)(?: (?:for|of) both options)?"
)
_SETTLED = tuple(
    re.compile(pattern)
    for pattern in (
        # The options are looked at: "we compared both", "the two were reviewed by our engineers".
        rf"(?:please |let us |let's )?(?:{_BY} )?(?:(?:{_AUX}|to|also|already|now|just|only|"
        r"still) )*"
        rf"{_LOOK} (?:the \w+ (?:of|for|between) )?(?:{_REF}|§\d+ (?:or|and|with|against|to|"
        r"versus) "
        rf"§\d+){_WHEN}",
        rf"(?:{_REF}) (?:(?:{_AUX}|being|to|also|already|now|just|only|still) )*(?:\w+ly )?{_LOOK}"
        rf"(?: by {_ON}+)?{_WHEN}",
        # Somebody asks for that: "we need the two compared", "the board requires both for review".
        rf"{_BY} (?:needs?|wants?|requires?|asked for|asks for) (?:(?:an? )?(?:\w+ "
        rf")?(?:{_LOOKING}) "
        rf"(?:of|between) (?:{_REF})|(?:{_REF}) (?:(?:to be )?{_LOOK}|for (?:an? |the |their |"
        r"its )?"
        rf"(?:{_LOOKING})))",
        # How long an offer stands.
        rf"(?:the (?:offers?|quotes?|prices?|bids?) (?:for|of) )?(?:{_REF}) (?:(?:are|is|"
        r"remains?|stays?|"
        rf"stand) )+(?:valid|open|unchanged) (?:until|till|for|through) {_ON}+",
        # What each of them has to meet: "both must comply with the fire code".
        rf"(?:{_REF}) (?:(?:must|should|shall|will|would|have|has|need|needs|to|also|still|each|"
        r"all|"
        r"both|be|are|is|required) )*(?:compl(?:y|ies|iant) with|meets?|satisf(?:y|ies)|"
        r"pass(?:es)?|"
        rf"respects?|observes?|conforms? to) (?!(?:in|on|at)\b)(?:{_ON}+|(?:the )?§\d+ "
        rf"(?:{_LOOKING}|"
        r"rules?|codes?|standards?|requirements?|tests?|checks?))",
        # How they compare: "§1 is quicker to build than §0", "§0 takes six months and §1 four".
        rf"§\d+ (?:(?:is|was|would be|will be|\w+s) )?{_ON}*\bthan (?:§\d+|the other(?: one| "
        rf"option)?)(?: {_ON}+)?",
        rf"{_ONE_OF} {_LASTS}(?:(?:,|,? (?:and|but|while|whereas)) §\d+ (?:{_LASTS}|{_COUNT}(?: "
        r"\w+)?))*",
        rf"§\d+ (?:is|was|has) the (?:\w+er|\w+est|(?:more|most|less|least) \w+|better|best|worse|"
        rf"worst)(?: \w+)? of (?:{_REF})",
        rf"the (?:\w+ )?differences? between (?:{_REF}) (?:is|are|lies) {_ON}+",
        rf"(?:{_WHO} )?(?:cannot|can not|can't|(?:are|is) not able to|must not|will not) {_DO} "
        r"more than "
        rf"one(?: option)?(?: of (?:{_REF}))?",
        rf"(?:{_WHO} (?:are|is) )?free to (?:drop|skip|omit|leave out) (?:{_REF}|one of "
        rf"(?:{_REF}))",
        # That all of them are not needed: "doing both is out of the question", "neither is
        # mandatory", "neither depends on the other", "they are separate proposals".
        rf"{_TO_DO} (?:{_REF}) (?:is|would be|was) {_TOO_MUCH}",
        rf"it (?:is|would be) {_TOO_MUCH} to {_TO_DO} (?:{_REF})",
        rf"{_BY} (?:can|could) (?:live|manage|do) without (?:{_REF})",
        rf"(?:{_REF}) (?:is|are) (?:needed|required|necessary) only (?:if|when) {_BY} (?:skip|"
        r"drop|reject|"
        rf"(?:do not|don't) (?:choose|do|take|build|fund)) {_THE_OTHER}",
        rf"if {_BY} (?:needed|wanted|had to {_TO_DO}) (?:{_REF}), {_BY} would {_ON}+",
        rf"(?:nobody|no one|none of us) (?:wants|needs|asked for|asks for) (?:{_REF})",
        rf"neither(?: one| option)?(?: of them)? is {_BINDING}(?: by {_ON}+)?",
        rf"(?:{_REF}) (?:are|is) (?:not {_BINDING}|optional|voluntary)",
        rf"{_BY} (?:(?:{_AUX}|to) )*(?:drop|skip|omit|leave out|reject) one(?: option)?"
        rf"(?: of (?:{_REF}))?",
        rf"either(?: one| option)?(?: of (?:{_REF}))? (?:(?:would|will|can|could) )?(?:solves?|"
        rf"meets?|fix(?:es)?|suits?|serves?|satisf(?:y|ies)|answers?) {_ON}+",
        rf"(?:{_REF}) (?:compete for|differ(?: (?:only|mainly|mostly))? (?:in|on|by)) {_ON}+",
        rf"(?:neither(?: one| option)? depends|§\d+ does not depend) on {_THE_OTHER}",
        rf"(?:each|either|both|they|§\d+)(?: one| option)? can be {_DONE} without {_THE_OTHER}",
        rf"(?:{_REF}) are (?:not (?:linked|connected|related)|(?:not parts of one \w+)|(?:(?:two|"
        r"three) "
        r")?(?:independent|separate|unrelated)(?: options| proposals| projects)?)"
        r"(?: (?:to|of|from) (?:each other|one another))?",
        rf"(?:{_REF}) (?:do|does|serve|serves|give|gives) the same (?:job|work|purpose|result|"
        r"thing)",
        rf"(?:تنفيذ|تمويل|شراء) (?:{_REF_AR}) (?:غير وارد|مستحيل|غير ممكن)",
        rf"لن (?:ننفذ|نمول|نشتري|ندفع)(?: تكلفه| ثمن)? (?:{_REF_AR})",
        # The answer to the question that is asked here: "we have not signed for either".
        rf"(?:{_BY} )?(?:(?:have|has|did|are|is) not|(?:have|has|did|are|is)n't) (?:(?:yet|"
        r"already|been) )*"
        rf"{_AGREED}(?: (?:anything|any \w+|an? \w+))?(?: (?:for|with|on|to))? "
        rf"(?:either|any)(?: (?:one|option))?(?: of (?:{_REF}))?(?: (?:yet|so far))?",
        rf"{_BY} (?:have|has) (?:made |given )?no (?:commitments?|contracts?|orders?|obligations?)"
        rf"(?: (?:to|for|on|with) (?:either|any)(?: (?:one|option))?(?: of (?:{_REF}))?)?"
        r"(?: (?:yet|so far))?",
        rf"(?:neither(?: one| option)?(?: of (?:{_REF}))?|nothing|none of (?:{_REF})) (?:(?:is|"
        r"has|was|"
        rf"been|yet) )+{_AGREED}(?: (?:yet|so far))?",
        r"لم (?:نوقع|نتعاقد|نلتزم|نطلب|ندفع|نشتر)(?: بعد)?(?: علي| ثمن)? ?(?:ب|ل)?اي منه\w+(?: "
        r"بعد)?",
        # What the prices are: "both prices include tax", "delivery is not in these prices".
        r"(?:these|those|they|both) (?:(?:are|were) (?:(?:all|only|just|both|the|our|first|"
        r"rough|latest|"
        r"current|final) )*(?:estimates?|quotes?|prices?|figures?|costs?|totals?|amounts?|net|"
        r"gross|"
        rf"approximate|rounded|before|after|without)|(?:include|exclude))(?: {_ON}+)?",
        rf"{_ON}+ (?:is|are) (?:not )?(?:included|covered|contained|reflected) (?:in|by) "
        rf"{_THEIR_PRICE}",
        rf"{_THEIR_PRICE} (?:(?:already|also|both|all) )*(?:(?:do not |don't )?(?:include|"
        r"exclude|cover)"
        r"|includes|excludes|covers|(?:are|is) (?:not )?(?:estimates?|approximate|rounded|gross|"
        r"net|"
        rf"(?:exclusive|inclusive|net) of|before|after))(?: (?:{_ON}+|it|them|these))?",
        # Where the cost of something else goes: "its cost must be added to either price".
        r"(?:and |but )?(?:it|this|that|they|(?:its|their|the|this|that) (?:costs?|prices?|"
        r"fees?)) "
        rf"(?:(?:{_AUX}|also|not|to|come|comes|charged) )*(?:added to|on top of|extra to) "
        rf"{_THEIR_PRICE}",
        r"(?:(?!و|\w*(?:هما|تان|تين)(?!\w))\w+ ){0,5}?السعر(?:ان|ين) (?:لا )?[يت](?:شمل|تضمن|"
        r"غطي)\w*",
        # What there is to choose from: "we have two offers: §0 and §1".
        r"(?:we|they|there|(?:the|our) \w+) (?:(?:have|has|are|is|got|received|only|now) )+"
        r"(?:two|three|four) (?:(?!signed|ordered)\w+ ){0,2}"
        r"(?:options|offers|bids|proposals|quotes|alternatives|choices|candidates|suppliers|sites)"
        rf"(?: (?:to choose from|on the table|for {_ON}+))?(?: ?[:,\u2013\u2014-]? ?both options)?",
        # "There are no contracts in place."
        r"there (?:are|is) no (?:contracts?|commitments?|obligations?|orders?|agreements?)"
        r"(?: (?:in place|yet|so far))?",
        r"لا [يت]وجد (?:اي )?(?:عقود|التزامات)(?: (?:ساريه|قائمه|بعد|حتي الان))?",
        # A date for the work, whichever it is.
        rf"everything (?:must|has to|needs to|should) be (?:ready|finished|completed?|done) (?:by|"
        rf"before|within|no later than) {_ON}+",
        # The same in Arabic.
        rf"(?:{_BY_AR}(?:س?[اتني]?(?:قارن|فاضل|حتار|درس|راجع|ناقش|قيم(?!ه)|عاين|حلل|بحث|زار|زر)"  # noqa: RUF001
        rf"\w{{0,3}}|(?:{STUDY_AR})\w*)(?: (?!و|\w*اثن)\w+){{0,2}}?(?: بين)? (?:{_REF_AR}))(?: "
        r"(?:في|من قبل|مع|قبل|بعد|خلال|امس|اليوم|الان|جيدا|بعنايه|مطولا|الاسبوع|الشهر|العام)"
        r"(?: (?!و)\w+){0,4})?",
        r"(?:يجب|ينبغي|لا بد)(?: من)? ان [يت](?:لتزم|ستوفي|توافق|راعي|طابق)\w{0,2} "
        rf"(?:{_REF_AR}) (?:(?!و)\w+ ?){{1,5}}",
        r"§\d+ (?:هو |هي )?ا\w{2,3} (?:\w+ ){0,3}?من §\d+",  # noqa: RUF001
        r"§\d+ [يت]ستغرق (?:\w+ ){1,4}?و ?§\d+(?: \w+){1,4}",
        rf"(?:لا|لن) (?:يمكن|يمكننا|نستطيع|نقدر)(?: علي| ان)? {_DO_AR} اكثر من واحده?"
        r"(?: (?:منهما|منها|من (?:الاثنين|كلها)))?",
        rf"[يت]ستغرق (?:{_REF_AR})(?: (?!و)\w+){{1,4}}",
    )
)  # fmt: skip
# Words that a name can hold and that say something of it: "the plans that we signed".
_SAYS = _words(
    "signed ordered contract contracts contracted committed owed owe owes paid due needed"
)
_JUST_LOOKS = re.compile(rf"(?:{_REF_AR})")  # the group alone is no remark
# A question, or a request, says nothing itself. What is said beside it does: before a comma, in a
# clause of its own ("given that both are signed"), or after the options that it names.
# "اخبرنا" is "tell us", and "we told" them beside a noun.
_ASKS_US = re.compile(
    r"(?:(?:and|but|so|then|or|also|please|kindly|now|hi|hello|و|من فضلك|لو سمحت) ?)*(?:"
    r"(?P<asks>which|what|how|why|who|when|where|whether|should|shall|do|does|did|is|are|can|could|"
    r"would|will|may|و?(?:اي\w*|هل|ما|ماذا|كيف|متي|لماذا|من|بم|بماذا))"
    r"|recommend|advise|study|look at|check|consider|weigh|suggest|choose|pick|select|decide|tell|"
    r"show|help|explain|compare|rank|list|"
    r"summari[sz]e|evaluate|assess|review|calculate|analy[sz]e|outline|describe|"
    r"give (?:me|us) (?!both|all|them|each)|"
    r"و?(?:قارن|لخص|اعرض|اشرح|انصح\w*|ساعد\w*|اختر|رتب|حلل|قيم|وضح|اخبر\w*(?! ال)))\b"
)
_AND_ASKS = re.compile(r"(?<!\w)و(?=(?:ما|ماذا|كيف|اي\w{0,3}|متي)(?!\w))")
# "Pick one of them and pay for both."
_AND_DO = re.compile(r" and (?=(?:pay for|\w+) (?:both|them|all|either|each|the (?:two|three))\b)")
_FOR_THEM = re.compile(
    r"\b(?:for|in|at|of|between|among|from|about|to|on) (?:both|either|all|each|every|these|those|"
    r"them|the (?:two|three|four)|options)\b(?: (?:the|of|two|three|them|these|those|options?))*"
    r"|(?<!\w)(?:ل|في |من |بين |علي )?(?:كل منهما|ايهما|بينهما|منهما)(?!\w)"
)
_WHAT_TO_DO = re.compile(
    r"\b(?:choose|pick|select|take|do|buy|approve|recommend|prefer|better|best|advise|suggest|go "
    r"for)(?: (?:only |just )?one(?: of (?:them|these|both|the (?:two|three)))?)?"
    r"\b|(?<!\w)(?:نختار|تنصح\w*|افضل|نفعل|نعتمد|توصي)(?!\w)"
)
# What rules out that all of them are done. "We are choosing between them" only asks again.
_NOT_BOTH = re.compile(
    r"\b(?:only|just|enough|sufficient|plenty|(?:will|would) (?:do|suffice|work|be)|not|cannot|no|"
    r"\w+n't|alternatives?|rivals?|competing|exclusive|exclude|replace|either|other)\b"
    r"|(?<!\w)(?:فقط|[يت]كفي\w*|ميزاني\w+|لا|لن|ليس|بدائل|بديل\w*|متنافس\w*|سوي|الا|غير|"
    r"احد\w*)(?!\w)"
)


_TAIL = re.compile(
    r"\w \b(?:now|given|since|because|as|while|when|once|after|with|if|though|although)\b "
    r"|\w (?:علما|لان|بعد|حيث|بما|طالما|مع) "
)


# What "we need only one of them" does not take back: that they were bought all the same.
_COMMITS = re.compile(
    r"\b(?:signed|contracts?|contracted|ordered|(?<!in )orders?|bought|purchased|paid|ow(?:e|ed|"
    r"es|ing)|"
    r"due|"
    r"liable|committed|commitments?|booked|awarded|invoiced|(?:non-|un|ir)?(?:cancel\w*|revoc\w*|"
    r"refund\w*))\b|(?<!\w)\w{0,3}(?:عقد|عقود|تعاقد|متعاقد|وقعنا|توقيع|دفعنا|مدفوع|اشترينا|شراء|"
    r"طلبنا|التزام|التزمنا|مستحق|الغاء)\w{0,3}(?!\w)|(?<!\w)(?:موقعان|موقعين|موقعت\w+|"
    r"وقعت\w*)(?!\w)"
)
# Words that tell nothing by themselves, and who may speak of the options.
_SMALL = _words(
    "the an our my us we they them their it its this that these those is are was were be been has "
    "have had in on at of for to by from with as about after one two three both each all either "
    "also too very quite so plan plans option options project projects proposal proposals own "
    "same some many first second last next week month year today yesterday monday tuesday "
    "wednesday thursday friday saturday sunday team staff colleagues manager managers director "
    "directors board council committee management engineer engineers architect architects teams "
    "contractor consultant "
    "consultants employees customers residents mayor everyone people "
    "في من لكل علي الي عن مع بشان حول هذا هذه يوم قبل بعد لنا لدينا لديهما لها له عليهما كل "
    "كلا كلتا كلاهما كلتاهما هما منهما اثنان اثنين اثنتان اثنتين خطه خطتان خطتين خطط خيار "
    "خياران خيارين مشروع مشروعان مشروعين فريق فريقنا موظفون موظفين زملائي مدير مجلس اداره "
    "مهندس مهندسون مهندسونا حصلت مهندسين مقاول مستشار عملاء سكان جميع قرار عام اسبوع شهر ماضي "
    "موقع خاص نفسه جدا ايضا"
)
# An opinion, a quality, or how the options were drawn up and presented. No word belongs here that
# can say that they were ordered, agreed or have to be paid for: one that is missing costs a
# question, and one too many a wrong recommendation.
_OPINION = re.compile(
    r"\b(?:matters?|likes?|loves?|prefers?|favou?rs?|supports?|supported by|backed by the finance "
    r"team|supporters?|critics?|views?|opinions?|remarks?|comments?|questions?|doubts?|concerns?|"
    r"asked for clarification|disagrees?|differ|overlap|happy|pleased|enthusiastic|excited|"
    r"looks?|seems?|sounds?|on paper|good(?: fit)?|strong|weak|attractive|interesting|promising|"
    r"popular|useful|sensible|reasonable|practical|realistic|feasible|workable|viable|safe|modern|"
    r"ambitious|important|similar|alike|different|complex|simple|complete solution|solutions?|"
    r"solid|nice|great|excellent|impressive|convincing|suitable|appropriate|relevant|helpful|"
    r"beautiful|clever|detailed|thorough|innovative|friendly|(?:well )?known|perfect|praised|"
    r"(?:good )?(?:quality|reviews?|reputations?)|expensive|cheap|"
    r"(?:dis)?advantages?|strengths?|weakness(?:es)?|benefits?|merits?|drawbacks?|pros|cons|"
    r"(?:carry|carries) some risks?|within our skills|include the same components|made up of|parts|"
    r"(?:well )?(?:designed|written|prepared|explained|presented|proposed|suggested|costed)|drew|"
    r"wrote|received|arrived|(?:result of )?a study|need approval|"
    r"would like to do both one day|annex|agenda|own manager)\b"
    r"|(?<!\w)(?:و|ال|لل)?(?:(?:مهم|جيد|مناسب|واقعي|معقول|عملي|امن|واعد|مختلف|متشابه|متقارب|مشروح|متحمس|ممتاز|"
    r"رايع|رائع|ملائم|مفيد|جذاب|مشهور|مبتكر)"
    r"(?:\u0647|ان|ين|تان|تين|ون)?|سهل\w* التنفيذ|قابل\w* للتنفيذ|مقبول\u0647?|[يت](?:عجب|"
    r"حب|دعم|فضل)(?:ون|ان)?|لست متاكدا|اريد توصيه|يريد رؤيه|حل(?: كامل)?|عيوب|مزايا|"
    r"مميزات|ملاحظات|عدد الاصوات|الموافقه المبدئيه|جدول اعمال|الصفحه \w+|اعد|اعداد|اقترح|"
    r"عرض(?= ال)|استلمنا|اطلع|مدير خاص)(?!\w)"
)
_WORD_IN = re.compile(r"[^\W\d_]{2,}")
_TO_HAVE = re.compile(r"\bha(?:ve|s|d) (?:both|all|them|each|either|these|those|the|§)")


# "We can afford only one of them" limits the money, and not what is needed.
_NO_MONEY = re.compile(
    r"\b(?:afford\w*|budget|money|funds|room|time|space)\b"
    r"|(?<!\w)(?:\w{0,2}ميزاني\w+|نستطيع|نقدر|يمكننا|تحمل|[يت]كفي)(?!\w)"
)


def _same_script(a: str, b: str) -> bool:
    return bool(ARABIC.search(a)) == bool(ARABIC.search(b))


def _of_all(sentence: str, options: int) -> bool:
    """Whether a sentence speaks of the options as a group: with one of the words for it, or by
    the names of two of them."""

    named = {int(n) for n in re.findall(r"§(\d+)", sentence)}
    if len(named & set(range(options))) > 1:
        return True
    rest = _OF_KIND.sub(" ", _WHICH_IT_IS.sub(" ", sentence))
    return any(m["all"] for m in _GROUP.finditer(rest))


def _leaves_it_open(sentence: str) -> bool:
    """Whether all of a sentence is a remark that is known to say nothing about how many of the
    options are needed."""

    said = " ".join(_PRICED.sub(" ", sentence).split()).strip(" .!;،,")
    joined = re.sub(rf"(?:both |all )?{GROUP}", _TOGETHER, said)
    return any(p.fullmatch(s) for p in _SETTLED for s in {said, joined}) and not (
        _JUST_LOOKS.fullmatch(said)
    )


# The options of a question: "which one suits us - phased hiring and a full launch?"
_LISTED = (
    r"(?:(?:an?|the|our|between|either) )*§\d+"
    r"(?:(?:,|،)? ?(?:and|or|versus|vs|و|او|ام)? ?(?:(?:an?|the|our) )?§\d+)*"
)


def _remarks(sentence: str) -> list[str]:
    """What a sentence says: all of it, or what it says beside what it asks."""

    whole = _IF_ANY.sub("", sentence)
    question = bool(re.search(r"[?؟]", whole))
    first = _ASKS_US.match(whole)
    if not question and (first is None or first["asks"]):
        return [sentence]
    out = []
    parted = _AND_DO.sub(", ", _AND_ASKS.sub(", ", _WHICH_OF.sub("which", whole)))
    for clause in _CLAUSE.split(parted):
        part = clause.strip(" .!?؟")
        asks = _ASKS_US.match(part) or re.search(r"\b(?:which|whether|what)\b", part)
        # In a request: "compare both and do both", "check both contracts that we signed".
        if not question and (_COMMITS.search(part) or re.match(rf"{_AUX}\b", part)):
            asks = None
        if not asks:
            named = " ".join(_PRICED.sub(" ", part).split())
            if not re.fullmatch(rf"{_OR}|{_LISTED}|(?:{_FOR_THEM.pattern}) ?", named):
                out.append(part)
            continue
        # "Should we choose §0 or §1 now both contracts are signed?"
        end = max((m.end() for m in re.finditer(r"§\d+", part)), default=None)
        if end is None:
            # "Tell the suppliers that both are approved."
            start = asks.end()
            told = None if question else re.search(r"\bthat\b", part)
            rest = told.end() if told else len(part)
            end = max((m.end() for m in _WHAT_TO_DO.finditer(part, start)), default=rest)
        out.append(_FOR_THEM.sub(" ", part[end:]))
    return out


_TOO = re.compile(r"\b(?:also|too|as well|already|now|the)\b|(?<!\w)(?:ايضا|كذلك)(?!\w)|[^\w\s§]")


# When or where: "ordered in May", and "ordered in June".
_AT = re.compile(
    r" (?:in|on|since|last|next|this|by|at|during|from|until|yesterday|today) ?.*$"
    r"|(?<!\w)(?:في|منذ|امس|اليوم|قبل|خلال) ?.*$"
)


def _alike(sentences: list[str]) -> set[str]:
    """The sentences that say the same of two options, one at a time ("the contract for §0 is
    signed. The contract for §1 is signed too."), or that each has a contract, order or debt."""

    same: dict[str, dict[str, str]] = {}
    for sentence in sentences:
        if len(names := re.findall(r"§\d+", sentence)) == 1:
            key = " ".join(_TOO.sub(" ", sentence.replace(names[0], "§")).split())
            short = _AT.sub("", key)
            keys = {short if re.sub(rf"\b{_AUX}\b|§", "", short).strip() else key}
            if _COMMITS.search(sentence):
                keys.add("")
            for k in keys:
                same.setdefault(k, {})[names[0]] = sentence
    return {s for rows in same.values() if len(rows) > 1 for s in rows.values()}


def of_extras(sentence: str, plans: bool) -> bool:
    """Whether "both" in a sentence that names nothing is said of the costs besides the options
    (``beside``). "Both options" are the options, unless other plans have to be paid too."""

    if "§" in sentence or not _COMES_TOO.search(sentence):
        return False
    if plans and len(called(sentence)) > 1:
        return True
    m = _PLURAL.search(sentence)
    return m is not None and (plans or not re.match(r" (?:\w+ )?options\b", sentence[m.end() :]))


_NEEDS_IT = re.compile(
    r"\b(?:needs?|requires?)(?= (?:about |around )?¤)|(?<!\w)[نيت](?:حتاج|تطلب)(?= (?:الي )?¤)"
)
_APIECE = re.compile(r"[,،;:()]|\b(?:and|but|while|whereas|or)\b|(?<!\w)و(?= ?(?:§|¤))")


def _beyond_figures(remark: str, known: frozenset[str]) -> str:
    """The remark without what only gives the cost of an option: "§0 needs ¤", "¤ for §1"."""

    if "¤" not in remark:
        return remark
    clauses = _APIECE.split(_NEEDS_IT.sub(" ", remark))
    return " , ".join(c for c in clauses if leftover(c, known))


def _comes_besides(sentence: str) -> bool:
    """Whether what a sentence names is needed whichever option is chosen, and not only "§1 too"."""

    rest = _TOO.sub(" ", sentence)
    return whichever(rest) or (whichever(sentence) and bool(_HAS_TO.search(rest)))


# "Nothing is signed yet, and only one will go ahead."
_ONLY_ONE_AT_THE_END = re.compile(r",? and (?=(?:only|just) one\b)")


def _takes_back(remark: str) -> bool:
    """Whether a remark on the options may stand against "we need only one of them", said before it
    or after it. That one is enough does not say that the other one need not be paid for, so only a
    remark that is known to be about something else is settled by it."""

    rest = remark.replace("كل منهما", " ")  # "each of them" alone is no duty
    return bool(_DENIES.search(rest)) or not _of_no_cost(rest)


def _of_no_cost(remark: str) -> bool:
    """Whether every word of a remark is known, and each of its parts gives an opinion of the
    options, describes them or says who presented them."""

    parts = [p for p in re.split(r"[,،;:]|\b(?:and|but|while)\b", remark) if _WORD_IN.search(p)]
    if _TO_HAVE.search(remark):  # "it is important to have both"
        return False
    return bool(parts) and all(
        _OPINION.search(p) and not leftover(_OPINION.sub(" ", p), _SMALL) for p in parts
    )


def about_named(
    text: str,
    names: list[str],
    figures: Iterable[str],
    costs: list[str] | None = None,
    *,
    plans: bool = False,
) -> Told:
    """What the text says of the options named, all of them together. ``figures``: the names of all
    amounts given; ``costs``: those that are none of the options, which "both" may be said of as
    well; ``plans``: whether some of them are plans. What is said of such a cost, or of one option,
    is not read here."""

    first, extras = len(names), costs or []
    known = _FIGURE | leftover(" ".join(map(plain, (*names, *figures))), _FIGURE | _SAYS)
    # "The drainage plan now both contracts are signed": a remark that was read into the name.
    if any((m := _TAIL.search(plain(n))) and _of_all(n[m.end() :], first) for n in names):
        return Told("other")
    sentences = [the_plans_are_all(s, names) for s in marked_sentences(text, [*names, *extras])]
    # "نحتاج إلى خطة السلامة وخطة الصرف" beside options that are named in English. What is needed
    # whichever option is chosen is none of them.
    foreign = {
        s
        for s in sentences
        if "§" not in s
        and len(theirs := called(s)) > 1
        and not any(_same_script(n, theirs[0]) for n in names)
    }
    sentences = [s for s in sentences if not (s in foreign and _comes_besides(s))]
    alike = _alike([s for s in sentences if _beyond_figures(s, known) == s])
    chosen: list[str] = []
    others: list[str] = []
    for whole in sentences:
        sentence = _beyond_figures(whole, known)
        if any(int(n) >= first for n in re.findall(r"§(\d+)", sentence)):
            # "§2 is needed, but both options are under contract"
            on = {n for n in re.findall(r"§(\d+)", sentence) if int(n) < first}
            if len(on) > 1 and not (
                _comes_too(sentence, by_option=True) or _APART.search(sentence)
            ):
                others.append(sentence)
            parts = [
                p for p in re.split(r"[,;:]|\b(?:but|while|whereas)\b", sentence) if "§" not in p
            ]
        else:
            halves = [sentence] if _stated(sentence) else _ONLY_ONE_AT_THE_END.split(sentence)
            parts = [p for half in halves for p in ([half] if _stated(half) else _remarks(half))]
        for part in parts:
            m = _stated(part)
            if m:
                chosen.append(part)
            for said in [p for p in (m["before"], m["after"]) if p] if m else [part]:
                if not (_of_all(said, first) or whole in alike or whole in foreign):
                    continue
                every = re.sub(r"§\d+", _TOGETHER, said) if whole in alike else said
                if _leaves_it_open(every) or _held(said) or (extras and of_extras(said, plans)):
                    continue
                others.append(said)
    sure = [s for s in chosen if _NOT_BOTH.search(s) and not _NO_MONEY.search(s)]
    if others and (not sure or any(map(_takes_back, others))):
        return Told("other", tuple(chosen))
    return Told("one" if chosen else "nothing", tuple(chosen))


# -- what has to be paid besides -------------------------------------------------------------------

# That the price of an option holds another cost lets it fit the budget, so all of a sentence has to
# say it: "the prices should include them" and "only part of them" do not.
_MANY = r"(?:(?:both|all|each|every|either|any|the|these|those|our|of|two|three|four|five) )*"
_NAMES = r"§\d+(?:(?:,| ,)?(?: and| or)? §\d+)*"
_STILL = r"(?:(?:already|also|now|both|all|each|fully) )*"
_PRICE = (
    rf"(?:{_MANY}(?:(?:total|quoted|listed|stated|given|full|complete|overall|final) )*"
    r"(?:prices?|totals?|figures?|costs?|quotes?|amounts?|options?|¤)"
    rf"(?: (?:of|for|given for|quoted for) {_MANY}(?:options?|{_NAMES}|step|decision))?"
    rf"|{_MANY}{_NAMES}(?: ?'s)?(?: (?:total )?(?:prices?|totals?|figures?|costs?|quotes?))?)"
)
_ALL_EXTRAS = (
    rf"(?:{_MANY}(?:(?:other|such|mandatory|required|necessary|compulsory|additional|extra) )+"
    r"(?:expenses?|costs?|expenditures?|spending|works?|items?|charges?|fees?|options?)"
    r"|everything(?: (?:else|we need|needed|required|mandatory))?)"
)
_IT = r"(?:both|all) of them|both|them|it|these|those|they"
_HELD = rf"(?:{_MANY}(?:cost of )?(?P<names>{{n}})|(?P<all>{_ALL_EXTRAS})|(?P<it>{_IT}))"
_NOTHING_MORE = r"(?:,? (?:so|and) (?:nothing|no (?:extra|additional|further|other)) .*)?"
_HOLDS = r"(?:includes?|covers?|contains?|(?:is|are) inclusive of)"
_INSIDE = r"(?:included|covered|contained)"
_PRICE_AR = (
    r"(?:(?:كلا|كل|جميع|هذه|من|في) )*(?:ال)?(?:سعر|سعران|سعرين|اسعار|اجمالي|مبلغ|مبالغ|تكلفه|"
    r"تكلفتان|تكلفتين|تكاليف|خياران|خيارين|الاثنان|الاثنين|كل منهما|¤)"
    r"(?: (?:ال)?(?:اجمالي|كلي|نهائي|معلن)\w*)?"
    r"(?: (?:ل|من )?(?:كل خيار|كل منهما|كلا الخيارين|الخيارين|الاثنين|§\d+(?: و ?§\d+)*))?"
)
_NAMES_AR = r"§\d+(?:(?:،|,)? ?و? ?§\d+)*"
_ALL_EXTRAS_AR = (
    r"(?:(?:جميع|كل|كافه) )(?:ال(?:نفقات|تكاليف|مصاريف|مصروفات|بنود|اعمال|خطط)"
    r"(?: ال(?:الزامي|اضافي|مطلوب|ضروري|لازم|اخري|اجباري)\w*)+|شيء)"
)
_HOLDS_AR = r"[يت](?:شمل|تضمن|غطي|حتوي علي)(?:ان|ون)?"
_INCLUDES = tuple(
    re.compile(pattern.replace("{h}", _HELD.replace("{n}", names)))
    for pattern, names in (
        (rf"{_PRICE} {_STILL}{_HOLDS} {_STILL}{{h}}{_NOTHING_MORE}", _NAMES),
        (rf"{{h}} (?:is|are) {_STILL}{_INSIDE}(?: (?:in|by|within) {_PRICE})?{_NOTHING_MORE}",
         _NAMES),
    )
)  # fmt: skip
_HELD_AR = rf"(?:(?:كلا من |كل من )?(?P<names>{_NAMES_AR})|(?P<all>{_ALL_EXTRAS_AR}))"
_INCLUDES_AR = (
    re.compile(rf"{_PRICE_AR} {_HOLDS_AR} {_HELD_AR}"),
    re.compile(rf"{_NAMES_AR} {_HOLDS_AR} {_HELD_AR}"),
    re.compile(rf"{_HOLDS_AR} {_PRICE_AR} {_HELD_AR}"),
    re.compile(rf"{_HELD_AR} (?:مشمول|متضمن|محسوب|داخل)\w* (?:في|ضمن) {_PRICE_AR}"),
)
# For something else, unless the same sentence also says that it has to be paid.
_APART = re.compile(
    r"\b(?:another|a different|a separate|some other|an unrelated|(?:its|their) own) (?:\w+ )?"
    r"(?:project|programme|budget|decision|department|division|company|branch|office|client|team)"
    r"\b|\bunrelated\b|\bnothing to do with\b|\bnot (?:a )?(?:part of|related to|relevant to) "
    r"(?:this|the) (?:\w+ )?(?:decision|choice|question|project|step)\b|"
    r"\bfor (?:comparison|reference|information) only\b"
    r"|(?<!\w)(?:(?:مشروع|قرار|قسم|فرع) اخر|ميزانيه (?:اخري|مستقله|منفصله)|لا علاقه|"
    r"(?:ليس|ليست) جزءا من (?:هذا|القرار))(?!\w)"
)
_UNSURE = re.compile(
    r"\b(?:not|never|if|whether|unless|may|might|could|perhaps|probably|possibly|unclear|unsure|"
    r"think|should)\b|(?<!\w)(?:لا|ليس\w*|قد|ربما|هل|اذا|لو|نظن|نعتقد)(?!\w)"
)
_WHICHEVER = (
    r"whichever|whatever|regardless|irrespective|no matter|either way|(?:in|for|to|with|under|of) "
    r"(?:any|either|both|every|each) (?:cases?|options?)|also|too(?! \w)|as well|additionally|"
    r"in addition|on top|extra"
)
_WHICHEVER_AR = (
    r"ايا كان\w*|اي كان\w*|مهما|بغض النظر|(?:كلتا )?الحالتين|(?:كل|جميع) (?:الاحوال|"
    r"الحالات)|سواء|ايضا|كذلك|\w{0,2}الاضافه|اضافه الي|علاوه علي|فوق ذلك"
)
_PAY = (
    r"(?:pay (?:for|the|an?|our|their)|(?:to|must|we|will|also) (?:buy|fund|finance|purchase|"
    r"cover)|"
    r"be (?:paid|funded|financed|bought|covered))"
)
_COMES_TOO = re.compile(
    rf"\b(?:{_WHICHEVER}|{NEEDED}|{_PAY})(?!\w)|(?<!\w)(?:{_WHICHEVER_AR}|{NEEDED_AR}|"
    r"(?:ال)?(?:دفع|تمويل|شراء)|[نس]\w?دفع|لا يمكن (?:تجنب|تاجيل|الاستغناء))(?!\w)"
)
# "Every option needs it".
_BY_OPTION = re.compile(
    r"\b(?:both|either|each|every|all|any)(?: (?:of )?the)?(?: \w+)? options?\b"
    r"|(?<!\w)(?:كلا الخيارين|(?:كل|جميع|اي) (?:ال)?خيار\w*|كل منهما)(?!\w)"
)
_HAS_TO = re.compile(
    rf"{_COMES_TOO.pattern}|\b(?:must|ha(?:ve|s) to|needs?|requires?|cannot|can't|pay)\b"
    r"|(?<!\w)(?:يجب|علينا|لا بد|[نيت]حتاج|[يت]لزم\w*|[يت]تطلب)(?!\w)"
)
# "We need EUR 900,000 for the Cairo depot" gives a cost, and does not say that it comes besides.
_GIVES = re.compile(
    r"\b(?:needs?|requires?|pay|spend|costs?) (?:\w+ )?¤ (?:for|to|on)\b|¤ (?:is|are|will be) "
    r"(?:needed|required) (?:for|to)\b|(?<!\w)(?:[نيت]حتاج|دفع|[يت]لزم\w*|[يت]تطلب|مطلوب\w*)"
    r"(?: \w+)?(?: الي)? ¤"
)
_MUST = re.compile(rf"\b{NEEDED}\b|(?<!\w){NEEDED_AR}")
_PLURAL = re.compile(
    r"(?<!one of )\b(?:both|all|these|those|they|them|the (?:two|three|four))\b(?! (?:\w+ )?§)"
    r"|(?<!\w)(?:كلاهما|كلتاهما|كلها|هما|جميعها)(?!\w)"
)
# "If we choose the Orlop plan, the safety plan is needed": said of that option only.
_WITH_IT = re.compile(
    r"\b(?:if|when|once|only|with|under|for) (?:we )?(?:\w+ )?(?P<if>§\d+)"
    r"|(?P<needs>§\d+) (?:\w+ ){0,2}?(?:needs?|requires?|depends? on|calls? for|comes? with|"
    r"(?:cannot|can't|can not) (?:\w+ ){1,3}?without|"
    r"[يت]حتاج|[يت]تطلب|[يت]ستلزم)(?!\w)"
    r"|(?<!\w)(?:اذا|لو|مع|في حال\w*) (?:\w+ )?(?P<ar>§\d+)"
)
# An expense that has no figure at all: "we must also pay for the harbour plan".
_SOMETHING = re.compile(
    r"\b(?!(?:which\w*|what\w*|the|an?|any|our|this|that|chosen|selected|best|better|new|final|"
    r"same|right|whole|entire|approved|preferred|other|either|each|every|one|§\d+) )\w+ "
    r"(?:plans?|projects?|works?|refit|upgrade)\b|"
    r"(?<!\w)(?:خطه|مشروع|اعمال|تكلفه|رسوم) (?:ال)?\w{3,}"
)
_ON_TOP_OF = re.compile(
    r"\b(?:in addition to|on top of|besides|as well as|along with|alongside) (?:whichever|whatever|"
    r"either|any|both|each|every|the (?:chosen|selected))\b"
)


class Besides(NamedTuple):
    """What is said of the costs that are none of the options, by their place in the list, each
    with the options that it is said of. ``open``: something has to be paid that has no figure, or
    the prices are said to leave something out."""

    needed: dict[int, frozenset[int]]
    inside: dict[int, frozenset[int]]
    apart: frozenset[int]
    open: bool = False


def _held(sentence: str) -> re.Match[str] | None:
    """The sentence when all of it says that a price includes something."""

    said = sentence.strip(" .!;،,")
    return next((m for p in (*_INCLUDES, *_INCLUDES_AR) if (m := p.fullmatch(said))), None)


def whichever(text: str) -> bool:
    """Whether a text is about what comes besides the choice."""

    return bool(re.search(rf"\b(?:{_WHICHEVER})\b|(?<!\w)(?:{_WHICHEVER_AR})(?!\w)", plain(text)))


def _comes_too(text: str, *, by_option: bool = False) -> bool:
    """Whether a text says that something has to be paid whichever option is chosen, or that an
    option needs it (``by_option``: it names one), and not only what it costs."""

    text = _GIVES.sub(" ", text)
    by_option = by_option or bool(_BY_OPTION.search(text))
    return bool(_COMES_TOO.search(text) or (by_option and _HAS_TO.search(text)))


def _required(sentence: str) -> bool:
    """Whether a sentence that names no cost says that something else has to be paid."""

    if re.search(r"[?؟]|§", sentence):
        return bool(_ON_TOP_OF.search(sentence))
    thing = amounts.PART.search(sentence) or _SOMETHING.search(sentence)
    paid = re.search(rf"\b{_PAY}\b|(?<!\w)(?:دفع|تمويل|شراء|ندفع)(?!\w)", sentence)
    return bool(
        _ON_TOP_OF.search(sentence)
        or (whichever(sentence) and _HAS_TO.search(sentence) and (paid or thing))
    )


def beside(
    text: str, options: list[str], costs: list[str], *, plans: Iterable[int] = ()
) -> Besides:
    """What the text says of ``costs``, the ones that are none of the ``options``. ``plans``: the
    places of those that are plans too, so that "both plans" can be said of them."""

    first, every, plans = len(options), frozenset(range(len(options))), set(plans)
    needed: dict[int, frozenset[int]] = {}
    inside: dict[int, frozenset[int]] = {}
    apart: set[int] = set()
    rest: list[str] = []  # what can still say that a price leaves something out
    unpriced = holds_them = False

    def need(rows: Iterable[int], of: frozenset[int] = every) -> None:
        for n in rows:
            needed[n] = needed.get(n, of) | of

    # "A mandatory licence costs EUR 90,000": its name says it.
    names = [(n, plain(cost)) for n, cost in enumerate(costs)]
    need(n for n, name in names if _comes_too(name) and not re.search(r"\btotal\b|اجمالي", name))
    known = _FIGURE | leftover(" ".join(map(plain, costs)), _FIGURE)
    for sentence in marked_sentences(text, [*options, *costs]):
        named = {int(n) for n in re.findall(r"§(\d+)", sentence)}
        rows, on = {n - first for n in named if n >= first}, frozenset(named & every)
        if _only_figures(sentence, known):
            continue
        if m := _held(sentence):
            holds_them = holds_them or not m["names"]
            for n in rows if m["names"] else ():
                inside[n] = inside.get(n, frozenset()) | (on or every)
            continue
        duty = bool(_HAS_TO.search(sentence))
        if re.search(r"[?؟]", sentence):  # "Should we fund it?" is not "we fund it"
            duty = bool(whichever(sentence) or _MUST.search(sentence))
        elif rows.isdisjoint(plans):  # something else by its name: more has to be said
            duty = _comes_too(sentence, by_option=bool(on))
        rest.append(re.sub(r"\balso\b", " ", sentence) if rows and duty else sentence)
        if rows:
            if (m := _APART.search(sentence)) and not (
                duty or _UNSURE.search(sentence[: m.start()])
            ):
                apart |= rows
            elif duty:
                one = _WITH_IT.search(sentence)
                only = one is not None and len(on) == 1
                need(rows, on if only else every)
        elif costs and not on and _COMES_TOO.search(sentence) and (m := _PLURAL.search(sentence)):
            # "Both plans" are the options, unless another cost is a plan too.
            of_options = re.match(r" (?:\w+ )?options\b", sentence[m.end() :])
            need(plans if of_options else range(len(costs)))
        elif _required(sentence):
            unpriced = True
    if holds_them:  # "both prices include them": what was said to be needed
        inside = dict.fromkeys(needed, every) | inside
        unpriced = False
    return Besides(needed, inside, frozenset(apart), unpriced or amounts.left_open(" ".join(rest)))


# -- what is already signed, owed or paid for ------------------------------------------------------

# Choosing one option does not end what was agreed for another. So a sentence with a word for a
# contract, an order, a debt or a payment is asked about, whatever else it says, unless it is known
# to say that nothing was agreed, that it ends free of charge, or what an option holds. What *we*
# did about an option is asked about too, unless it is known only to look at it or to think of it.
_MONEY = r"(?:money|funds?|budget|payments?|price|amount|sum|half|part|¤)"
_A_BILL = r"(?:balance|payment|invoice|price|amount|money|¤|rent|fee|deposit|bill|instalment)s?"
_AR = r"(?<!\w)[وفبلكس]{0,2}(?:ال|لل)?"
_BINDS = re.compile(
    # A contract, a duty, a debt
    r"\b(?:signed|our signature|ink is|contracted|contractual\w*|under contract|commit(?:ted|"
    r"ments?)?|oblig(?:ed|ated|ations?)|bound|(?<!non-)binding|liable|(?:responsible|"
    r"accountable) for|liabilit\w+|legal (?:action|duty|claim|dispute|case)s?|must be honou?red|"
    r"ow(?:e|ed|es|ing)|debts?|indebted|borrowed|mortgaged?|"
    r"liens?|letters? of credit|pledged|gave our word|shook hands|done deal|guaranteed the|"
    r"(?:we|management|the board) (?:have |has )?promised|agreed (?:to (?:buy|purchase|pay|take)|"
    r"terms|a price|with)|accepted (?:(?:the|their|its|an?|one of the|this) )?(?:quote|offer|bid|"
    r"tender|terms)s?|in (?:force|effect))\b"
    r"|\b(?:have|has|had|took|taken|got) (?:out )?an? (?:\w+ )?(?:loan|lease|contract|agreement)\b"
    # An order, a payment, a bill
    r"|\b(?:ordered|bought|purchased|booked|awarded|sold (?:to )?us|paid|prepaid|payable|unpaid|"
    r"overdue|arrears|down payments?|instal\w*ments?|invoiced|billed|charged to|"
    r"outstanding (?:\w+ )?(?:balance|debt|invoice|payment|amount|liabilit\w+|"
    r"obligation|commitment|bill|sum)s?)\b"
    rf"|\b{_A_BILL} (?:\w+ ){{0,4}}?(?:is|are|falls?|becomes?|was|were) (?:\w+ )?(?:due|"
    r"outstanding)\b|\bbills? .*\bsettled\b|\bsettled .*\bbills?\b"
    rf"|\b{_MONEY}\b.*\b(?:spent|transferred|released|gone|lost|tied up)\b"
    r"|\bdeposits? .*\blost\b"
    rf"|\b(?:spent|transferred|released) (?:\w+ ){{0,3}}?{_MONEY}"
    # No way out, or one that costs something
    r"|\b(?:non-|un|ir)?(?:cancel\w*|terminat\w*|refund\w*|revo[ck]\w*|recoverable)\b"
    r"|\b(?:withdraw\w*|penalt\w+|(?:exit|holding) fees?|forfeit\w*|break clause|"
    r"sued?|lawsuits?|in court|litigation|money back|"
    r"(?:back|pull|get|way) out|walk away|no (?:way|going) back|point of no return|too late|"
    r"locked in\w*|tied (?:in\w*|to)|on the (?:hook|line)|holds? us|release us|go through with|"
    r"breach (?:of |the |our |its )*(?:contract|agreement|order))\b|§.*\bbreach\b|\bbreach\b.*§"
    # The work has started
    r"|(?:\b(?:work|works|construction|building|installation|implementation|delivery|project)\b"
    r"[^,]*|§\d+) (?:has |have |is |are )?(?:already |now )?(?:started|begun|began|under ?way|in "
    r"progress)\b|\bon site\b|\balready working\b|\bstarted (?:work|to build|building|"
    r"manufactur\w+|production)\b"
    r"|\b(?:has|have|was|were) (?:already |just )?(?:been )?(?:delivered|shipped|installed|"
    r"arrived|hired|engaged|appointed|commissioned|charged)\b"
    r"|\bgave the (?:go-? ?ahead|green light)\b"
    r"|\bnamed (?:the|a) winner\b"
    # The same in Arabic
    rf"|{_AR}(?:\w?(?:لتزم|تعاقد|تعهد)\w*|التزام\w*|ملزم\w*|مرتبط\w*|ارتبطنا|"
    r"وقعنا|وقعت|توقيع|(?<=عقد )موقع|(?<=اتفاق )موقع|موقع\w{1,3}(?= بالفعل)|اتفقنا|وعدنا|"
    r"كفال\w+|خطاب ضمان|دين|ديون\w*|مدين\w*|مديون\w*|ندين|ذمتنا|قرض\w*|قروض|اقترضنا|رهن|"
    r"مستحق\w*|دفعنا\w*|ندفع\w*|دفعه|مدفوع\w*|سدد\w*|[تين]سدد|سداد|خصم|عربون\w*|قسط|اقساط|"
    r"فاتور\w+|فواتير|طلبنا|طلبي\w+|اشترينا\w*|حجزنا\w*|صرفنا|انفقنا|تحويل|حولنا|ترسي\w+|"
    r"ارسينا|[تي]?سترد\w*|استرداد|الغا(?:ء|و|ئ)\w*|نلغي|فسخ|غرام\w+|جزائي|تراجع|نتراجع|"
    r"انسحاب|ننسحب|رسوم (?:ال)?(?:انهاء|فسخ)|مطالبه|تصنيع|رجعه|"
    r"مقاضا\w+|[سي]{1,2}قاضي\w*|قضائي\w*)(?!\w)"
    r"|(?:عقد|عقود|عقدا|اتفاق|§\d+) (?:ال)?(?:ساري\w*|سار|نافذ\w*)(?!\w)"
    r"|(?<!\w)(?:علينا|يجب|لا بد من) (?:\w+ ){0,2}?(?:ثمن|سعر|قيمه|مبلغ|تكلفه|دفع)(?!\w)"
    r"|(?<!\w)(?:امر|اوامر) (?:ال)?شراء(?!\w)|(?<!\w)حول (?:\w+ )?مبلغ|"
    r"(?<!\w)وصلت? (?:ال)?(?:معدات|مواد|شحن\w*)(?!\w)|"
    r"(?<!\w)(?:بدا|بدات|بدانا|جاري|قيد) (?:ال)?(?:عمل|تنفيذ|بناء|انشاء|توريد)\w*(?!\w)"
)
# These can also be a part of what an option holds: "it includes a maintenance contract".
_AGREEMENT = re.compile(
    r"\b(?:contracts?|agreements?|pay|pays|payments?|invoices?|purchases?|leases?|loans?|"
    r"deposits?|bank guarantees?|(?:an?|the|our|this|firm) orders?|orders? (?:for|with|from))\b"
    rf"|{_AR}(?:عقد|عقود|عقدا|عقدين|اتفاق\w*|دفع|شراء|ضمان بنكي)(?!\w)"
)
_HOLDS_ONE = re.compile(
    r"\b(?:would|could|might|includes?|including|offers?|needs?|requires?|comes? with|draft|"
    r"proposed|every|any|(?:contract|order|purchase) (?:price|value|sum|amount|cost)s?|"
    r"once we (?:choose|decide)|after (?:this|the) decision)\b"
    r"|(?<!\w)(?:[يت](?:شمل|تضمن|تطلب|حتاج)|كل|اي|مسوده|مقترح\w*)(?!\w)"
)
_MUST_PAY = re.compile(r"\b(?:have|has|need|needs) to\b|\bmust\b")
# "It would be paid from the reserve", "we can pay for only one": what a choice would cost.
_IF_CHOSEN = re.compile(
    r"\b(?:would|can|could|cannot|can't|couldn't|may|might) (?:not )?(?:only )?(?:be )?(?:pay|paid|"
    r"sign(?:ed)?|order(?:ed)?|bought|buy|purchased?)\b(?: (?:in|over) (?:\w+ ){0,3}?instal\w+)?"
    r"|\b(?:pay|paying) for (?:only|just) one\b|\bonly (?:have to |need to )?pay for one\b"
    r"|(?<!\w)(?:يمكن\w*|نستطيع|بوسعنا|بامكاننا|نقدر علي) (?:ان )?(?:ال)?(?:دفع|ندفع|شراء|نشتري|"
    r"سداد|نسدد|تحمل)(?: (?:ثمن|سعر|قيمه|تكلفه|تكاليف))?(?!\w)"
)
# "Even if we drop it", "whatever happens": it is owed all the same.
_ALL_THE_SAME = re.compile(
    r"\b(?:even|anyway|still|already|whatever|regardless|either way|instead|drop\w*|stop\w*|"
    r"leav\w+)\b|(?<!\w)(?:مهما|رغم|بالفعل|ما زال\w*|لا يزال)(?!\w)"
)
_WE_DID = re.compile(
    r"\b(?:we|i|management|(?:the|our) (?:board|company|management|bank|finance team|director))"
    r"(?: (?:have|has|had|already|also|just|now|recently|\w+ly))* (?P<verb>(?!need\b)\w+ed|"
    r"gave|given|put|took|taken|made|sent|sold|spent|sunk|sank|let|began|begun|set|got|held|won|lost|lent|left|"
    r"struck|laid|built|bid)\b"
    r"|^(?:(?:و|لقد|قد|نحن|بالفعل) )*(?P<verb_ar>\w{2,6}نا)(?!\w)"
)
_ONLY_LOOKED = re.compile(
    r"(?:compared|reviewed|evaluated|assessed|considered|studied|discussed|inspected|visited|"
    r"examined|ranked|rated|scored|analy[sz]ed|looked|weighed|checked|measured|tested|costed|"
    r"priced|estimated|calculated|asked|requested|received|wanted|needed|liked|loved|preferred|"
    r"favou?red|supported|backed|proposed|suggested|recommended|presented|explained|described|"
    r"designed|drafted|prepared|planned|developed|updated|revised|changed|improved|published|"
    r"mentioned|noticed|learned|hoped|expected|voted|approved|endorsed|rejected|postponed|"
    r"delayed|worried|attached|shared|called|named|added|listed|sent|given|got|used|tried)"
    r"|[سيت]{1,2}كلفنا|\w*(?:قارن|راجع|درس|ناقش|قيم|عاين|حلل|بحث|زر|حدد|اعدد|عرض|اقترح|استلم|سال|طور|صمم|حدث|"
    r"شرح|فضل|دعم|رفض|اجل|ايد|فحص|قدر|حسب|كتب|سمع|علم|وصف|ارفق|كن|عند|لدي|فريق|مدير|مهندسو|"
    r"موظفو|عملاو|مكتب|شركت|ميزانيت|مجلس)نا"
)
_NO_AGREEMENT = re.compile(
    # "We have not signed anything", "the contract is not signed yet", "we do not owe"
    r"\b(?:have|has|had|did|do|does|are|is|was|were|am)(?: not|n't)(?: \w+){0,2}? (?:sign(?:ed)?|"
    r"contracted|under (?:any )?(?:contract|obligation|commitment)|commit(?:ted)?|owe|"
    r"order(?:ed)?|bought|buy|purchased?|book(?:ed)?|awarded|bound|obliged|obligated|liable|"
    r"in debt|binding|promised|agreed?|have (?:an?|any) (?:\w+ )?(?:contract|commitment|"
    r"obligation|debt|agreement|order)s?|paid (?:anything|any))\b"
    r"|\bnever (?:signed|committed|ordered|bought|agreed)\b"
    # "No contract has been signed", "nothing is owed"
    r"|\b(?:no|nothing|none|neither|nobody|no one)\b(?: \w+| §\d+){0,4}? (?:signed|contracts?|"
    r"commit(?:ted|ments?)|obligations?|orders?|ordered|deposits?|debts?|owed?|liabilit\w+|"
    r"agreements?|paid|penalt\w+|binding|bought)\b|\bsigned (?:nothing|no)\b"
    r"|\b(?:contract|agreement|order) .*\b(?:is|are) (?:\w+ )?an? (?:\w+ )?draft\b"
    # "It is still to be signed"
    r"|\bto be signed\b|\bunsigned\b|\bready (?:to sign|for signature)\b"
    r"|(?<!\w)لم (?:[نيت](?:وقع|لتزم|تعاقد|طلب|شتر|حجز|تعهد|قترض|توصل|تفق|برم)|"
    r"[يت]تم (?:ال)?(?:توقيع|تعاقد|شراء)|ندفع (?:اي|شيئا|عربون))\w*(?!\w)"
    r"|(?<!\w)(?:لا [يت]وجد|ليس\w*|لسنا|غير)(?: \w+){0,3}? (?:عقد|عقود|عقدا|التزام\w*|ملتزم\w*|"
    r"ملزم\w*|دين|ديون|مدين\w*|عربون|غرام\w+|مستحقات|تعاقد|متعاقد\w*|موقع\w*)(?!\w)"
    r"|(?<!\w)لا (?:ندين|عقد|اتفاق|التزام|ديون|دين)(?!\w)"
)
# What it does not cover: "not signed, only for §0", "no way to cancel".
_BUT_FOR = re.compile(
    r"\b(?:only|except|apart from|other than|but) (?:\w+ ){0,3}?§"
    r"|\b(?:no|not|nothing|neither|none)\b.*\b(?:cancel\w*|refund\w*|recover\w*|return\w*|"
    r"avoid\w*|way|out of|longer|doubt|question|choice|invoices?)\b"
    r"|(?<!\w)(?:الا|سوي|باستثناء|ما عدا)(?!\w)"
    r"|(?<!\w)(?:لا|لن|غير)(?!\w).*(?:الغا|[اتي]سترد|فسخ|تراجع|انسحاب)"
)
_AT_NO_COST = (
    r"(?:free of (?:charge|cost)|for free|(?:at no|without(?: any| a)?) (?:\w+ )?(?:cost|charge|"
    r"penalty|fee|liability)|مجانا|(?:بدون|دون|بلا) (?:اي )?(?:تكلفه|غرامه|رسوم|مقابل|جزاء))"
)
_ENDS_FREE = re.compile(
    r"\b(?:can|may|could|free to)\b.{0,120}?\b(?:cancel|terminat|withdr[ae]w|end|drop|leav|"
    rf"abandon|stop)\w*\b.{{0,120}}?{_AT_NO_COST}"
    r"|(?<!\w)(?:يمكن\w*|نستطيع|يحق لنا)(?!\w).{0,120}?(?:الغا|فسخ|تراجع|انسحاب|تخلي|ترك)"
    rf".{{0,120}}?{_AT_NO_COST}"
)
_PAID_BACK = re.compile(
    r"\b(?:fully|completely) refundable\b|\brefund(?:able|ed) in full\b"
    r"|(?<!\w)(?:قابل\w*|يمكن) (?:لل)?استرداد\w* (?:بالكامل|كاملا)"
)
_NOT_FREE = re.compile(
    r"\b(?:not|cannot|never|no longer|if|unless|until|before|after|only|partly|\w+n't)\b"
    r"|(?<!\w)(?:لا|لن|لم|غير|اذا|قبل|بعد|حتي|فقط)(?!\w)"
)
_ONLY_PAID = re.compile(
    r"\b(?:deposits?(?!.*\blost\b)|pay|pays|paid|prepaid|payments?|billed|invoiced|charged to)\b"
    r"|(?<!\w)(?:علينا|يجب)(?!\w)|عربون|دفع"
)
# Words that only look like one: "in order to", "it pays for itself", "bound to help".
_LOOKS_LIKE = re.compile(
    r"\bin (?:order(?! with)|(?:this|that|good) order|agreement)\b|\b(?:out )?of order\b"
    r"|\bpayments? (?:is|are) (?:(?:made |paid )?(?:month|quarter|year|annual)ly|due (?:within|"
    r"upon|on (?:delivery|completion|receipt)))\b"
    r"|\b(?:read|review|check|draft|prepare|negotiate|compare)(?:s|ed|ing)? (?:(?:the|an?|both|"
    r"each|their|its) )?(?:draft )?contracts?\b"
    r"|\bpayable (?:in|over|on|upon|within) (?:\w+ ){0,3}?(?:instal\w+|months?|years?|days|"
    r"completion|delivery|receipt|signature)\b"
    r"|\bpays? (?:for itself|(?:itself )?off|(?:itself )?back|attention)\b"
    r"|\b(?:bound|obliged|obligated) to (?!§|(?:us|it|the|an?|buy|pay|take|settle|go)\b)\w+"
    r"|\bcommitted to (?:quality|safety|sustainability|excellence|(?:our|its|their) (?:customers|"
    r"clients|staff|mission))\b|\bfree of (?:any )?(?:obligations?|commitments?)\b"
    r"|\bwithout an? (?:contract|deposit|agreement|commitment|order)\b"
    r"|(?<!\w)(?:بدون|دون) (?:عقد|عربون|التزام)(?!\w)"
    r"|(?<!\w)[سيتن]{0,2}(?:راجع|يقرا|تقرا|درس) (?:\w+ ){0,2}?(?:ال)?عقد(?!\w)"
)
_PARTED = re.compile(
    r"[,،;:.()\u2013\u2014]|\b(?:and|but|although|though|while|whereas|because|since|as|so|however|yet)\b"
    r"|(?<!\w)(?:و?لكن\w{0,3}|بينما|لان|رغم)(?!\w)|(?<!\w)و(?=(?:وقع|دفع|لتزم|التزم|سدد|علينا|طلبنا|"
    r"اشتر|تعاقد|لم|لا|لن)\w*)"
)
# "It can be cancelled at any time and at no cost" is one clause.
_ALSO_FREE = re.compile(rf"(?:\s*[,،]|\s+and\b){{1,2}}\s+(?=at any time\b|{_AT_NO_COST})")
_WAY_OUT = re.compile(
    rf"{_AT_NO_COST}|\b(?:cancel|terminat|withdr[ae]w|end|drop|leav|abandon|stop)\w*"
    r"|(?<!\w)(?:ال)?(?:الغا|فسخ|تراجع|انسحاب|تخلي|ترك)\w*"
)
# A way out is for what was agreed in another clause only when no other word is in it: "it can be
# cancelled free of charge", "the contract can be", and not "the office lease can be".
_OF_IT = _words(
    "it this that they them these we you which the a our be is are can may could free to at any "
    "time in for on of from also contract contracts agreement agreements order orders commitment "
    "commitments obligation obligations deposit deposits payment payments money sum amount signed "
    "paid "
    "يمكن يمكننا يمكنك نستطيع يحق لنا هو هي هذا هذه في اي وقت عقد العقد عن علي كل اتفاق التزام "
    "طلب طلبيه عربون العربون دفعه الدفعه مبلغ المبلغ قابل قابله بالكامل كاملا"
)
_DEPOSIT = re.compile(r"\b(?:deposits?|down payments?)\b|عربون")
_OWES = re.compile(
    r"\b(?:ow(?:e|ed|es|ing)|debts?|indebted|borrowed|loans?|mortgaged?|unpaid|overdue|arrears|"
    r"outstanding|(?:is|are) due|invoice[ds]?|bill(?:s|ed)?)\b"
    rf"|{_AR}(?:علي(?:نا|كم)|دين|ديون\w*|مدين\w*|مديون\w*|ندين|ذمتنا|قرض\w*|قروض|اقترضنا|مستحق\w*|"
    r"فاتور\w+|فواتير)(?!\w)"
)
_INSTALMENT = re.compile(r"\binstal\w*ments?\b")
_PAY_FOR = re.compile(r"\bpay for (§\d+)")
_ONE_OF_THEM = re.compile(r"\bone of\b|(?<!\w)احدي?(?!\w)")
_SIGNED_NAME = re.compile(
    r"\b(?:signed|ordered|contracted|committed|owed?|already paid|under contract|bought)\b"
    r"|(?<!\w)(?:متعاقد|مدفوع|موقعه|ملتزم)\w*"
)


def commitment(
    text: str, names: list[str], figures: Iterable[str], costs: list[str]
) -> frozenset[int] | None:
    """Whether the text says that something is already signed, owed or paid for, or may say so,
    and the places in ``names`` of what it is said of: none when it names nothing. None when no
    such thing is said, or when it is known to end free of charge. ``costs``: those that are none
    of the options; what is only paid for them is read by ``beside``."""

    every = frozenset(range(len(names)))
    known = _FIGURE | leftover(" ".join(map(plain, (*names, *figures))), _FIGURE)
    agreed = [
        _Agreed(frozenset({n}), "contract")
        for n, a in enumerate(names)
        if _SIGNED_NAME.search(plain(a))
    ]
    ends: list[_Agreed] = []
    for sentence in (the_plans_are_all(s, names) for s in marked_sentences(text, [*names, *costs])):
        # "We have a debt of ¤ for §0" is no price, though all of its words are those of figures.
        owes = _BINDS.search(_INSTALMENT.sub(" ", sentence)) or _we_did(sentence)
        if (_only_figures(sentence, known) and not owes) or _leaves_it_open(sentence):
            continue
        besides = not _said_of(sentence) & every and ("§" in sentence or whichever(sentence))
        extra = {f"§{n}" for n in range(len(names), len(names) + len(costs))}
        for remark in _remarks(sentence):
            parts = _PARTED.split(_ALSO_FREE.sub(" ", _LOOKS_LIKE.sub(" ", remark)))
            clauses = [part for part in parts if part.strip()]
            # "Only before June", in any of its clauses, may limit a way out.
            ways = [None if _NOT_FREE.search(sentence) else _way_out(c) for c in clauses]
            # What another clause is said of, unless it is a way out for something else.
            on = _said_of(" ".join(c for c, w in zip(clauses, ways, strict=True) if not w))
            for clause, way in zip(clauses, ways, strict=True):
                own = _said_of(clause)
                part = _beside_the_way_out(clause, len(own)) if way else clause
                if way:
                    ends.append(_Agreed(own or (on if len(on) == 1 else frozenset()), way))
                other = _PAY_FOR.search(part)  # "with §0 we would have to pay for §2 as well"
                of_another = besides or (
                    other and other[1] in extra and not _ALL_THE_SAME.search(part)
                )
                if not _may_commit(part, remark) or (of_another and _is_paid(part)):
                    continue
                of_all = _of_all(part, len(names)) and not _ONE_OF_THEM.search(part)
                agreed.append(_Agreed(own or (every if of_all else on), _kind(part)))
    left = [a.on for a in agreed if not any(_is_ended(a, e, len(agreed)) for e in ends)]
    return frozenset().union(*left) & every if left else None


class _Agreed(NamedTuple):
    """A commitment, or what a way out ends: the options and other costs that it is said of, none
    when it names none, and "contract", "debt", "payment" or "deposit"; "other" for a way out that
    is not known to be for anything agreed in another clause."""

    on: frozenset[int]
    kind: str


def _way_out(clause: str) -> str:
    """What the clause says is given back in full, or ends free of charge."""

    back = _PAID_BACK.search(clause)
    if not back and not _ENDS_FREE.search(clause):
        return ""
    rest = _WAY_OUT.sub(" ", _PAID_BACK.sub(" ", clause))
    if leftover(re.sub(r"§\d+", " ", rest), _OF_IT):
        return "other"
    return "contract" if not back else "deposit" if _DEPOSIT.search(clause) else "payment"


def _beside_the_way_out(clause: str, named: int) -> str:
    """What the clause says is agreed, beside what it says is given back or ends: "we signed the
    contract for §0 with a fully refundable deposit"."""

    if _PAID_BACK.search(clause):
        return _ONLY_PAID.sub(" ", _PAID_BACK.sub(" ", clause))
    rest = _WAY_OUT.sub(" ", clause)
    # A contract that the clause names is the one that ends; a debt is not, or that of another.
    return rest if _kind(rest) != "contract" or (named > 1 and _BINDS.search(rest)) else ""


def _is_ended(agreed: _Agreed, end: _Agreed, commitments: int) -> bool:
    """Whether a way out is known to be for this commitment: a cancellation for a contract, a
    refund for what was paid. One that names something ends nothing that names nothing, and one
    that names nothing is for the only commitment there is."""

    if agreed.kind != end.kind and (agreed.kind, end.kind) != ("deposit", "payment"):
        return False
    return bool(agreed.on) and end.on >= agreed.on if end.on else commitments == 1


def _kind(part: str) -> str:
    if _OWES.search(part):
        return "debt"
    if not _is_paid(part):
        return "contract"
    return "deposit" if _DEPOSIT.search(part) else "payment"


def _said_of(sentence: str) -> frozenset[int]:
    return frozenset(map(int, re.findall(r"§(\d+)", sentence)))


def _is_paid(part: str) -> bool:
    """Whether all that is said is that something is paid, which a refund gives back."""

    return bool(_ONLY_PAID.search(part)) and not _BINDS.search(_ONLY_PAID.sub(" ", part))


def _we_did(part: str) -> bool:
    """Whether it says what we did, other than looking at it."""

    did = _WE_DID.search(part.strip())
    return did is not None and not _ONLY_LOOKED.fullmatch(did["verb"] or did["verb_ar"])


def _may_commit(part: str, remark: str) -> bool:
    """Whether a part of a remark may say that something is signed, owed or paid for."""

    if _NO_AGREEMENT.search(part) and not _BUT_FOR.search(remark):
        return False
    if _APART.search(part) and "§" not in part:  # "for another project"
        return False
    all_the_same = bool(_ALL_THE_SAME.search(part))
    if not all_the_same:
        part = _IF_CHOSEN.sub(" ", part)
    if _BINDS.search(part) or ("§" in part and _we_did(part)):
        return True
    if not _AGREEMENT.search(part):
        return False
    # "We need ¤ for the lease" gives a cost.
    holds = "¤" in part or (_HOLDS_ONE.search(part) and not _MUST_PAY.search(part))
    return all_the_same or not holds


__all__ = ["Besides", "about", "about_named", "beside", "commitment", "whichever"]
