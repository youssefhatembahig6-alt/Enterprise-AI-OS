"""What the employee says beside the question and its figures, when only the names of the costs
show what could be chosen (``alternatives``).

There is always another way to say that two things are both needed, and choosing between them is
then a wrong answer. So a joint need is not looked for here. Costs compete only while nothing else
is said, or when the employee says in so many words that one may be taken without the others
(``one``). Whatever else is said, understood or not, is asked about (``other``)."""

from __future__ import annotations

import re
from collections.abc import Iterable

from app.consultant.alternatives import GROUP, NEEDED, NEEDED_AR, Told, marked_sentences
from app.consultant.intent import main_question
from app.consultant.words import bare, leftover, plain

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
    r"intends? to|plans? to|have decided to|(?:has |have )?(?:asked|told|wants|allows) us to)"
)
_DO = (
    r"(?:choose|pick|select|do|take|fund|finance|buy|purchase|build|open|afford|approve|accept|"
    r"adopt|carry out|implement|pay for|go (?:with|for|ahead with)|proceed with|invest in|"
    r"commit to|sign|live with|settle (?:on|for)|decide on|"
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
    rf"|(?:it (?:is|will be) )?(?:{_OR}|(?:either )?one(?: option)? or the other)"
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
_BOTH_AR = r"(?:(?:كلا|كلتا|كلي|كلتي) )?(?:الاثنين|كليهما|كلتيهما)"
_CHOICE_AR = (
    rf"{_CAN_AR}(?:{_DO_AR} |نحتاج (?:الي )?|نريد |يلزمنا |اختر |اختاروا )(?:فقط )?{_PICK_AR}"
    rf"(?:،? و?ليس {_BOTH_AR}(?: معا)?)?"
    rf"|(?:يكفينا|يكفي|تكفينا|تكفي) (?:{_DO_AR} )?{_ONE_AR}"
    rf"|(?:لدينا|عندنا) (?:ما يكفي|ميزانيه) (?:فقط )?ل{_ONE_AR}"
    rf"|(?:ميزانيتنا|الميزانيه) (?:تكفي|لا تكفي الا) ل{_ONE_AR}"
    rf"|(?:لن|لا) (?:{_DO_AR}|نحتاج(?: الي)?|نريد) (?:سوي|الا|غير) {_ONE_AR}"
    rf"|{_PICK_AR} ?(?:تكفي|يكفي|كافيه|كاف|كافي)"
    r"|(?:الاثنان|الاثنين|هما|هي|كلاهما|هذه) (?:بدائل|بديلان|بديلتان|(?:بديلان |خياران )?"
    r"(?:متنافسان|متنافستان))"
    rf"|{_CAN_AR}(?:اختيار|نختار|نقرر|نفاضل) بين (?:الاثنين|كلها|هما|§\d+ و ?§\d+)"
    rf"|{_CAN_AR}(?:{_DO_AR} )?(?:اما )?§\d+ (?:او|واما|ام) §\d+"
    # "معا" (together) can mean "at the same time", except of a need or a payment.
    rf"|(?:لا|لن) (?:نستطيع|يمكننا|نقدر|نريد|ننوي)(?: ان| علي)? (?:{_PAY_AR} {_BOTH_AR}(?: معا)?"
    rf"|{_DO_AR} {_BOTH_AR})"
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
    asked, chosen, others, doubt = False, [], [], False
    for whole in marked_sentences(text, names):
        sentence = _for_what(whole, subject)
        if _REQUEST.fullmatch(sentence) or _only_figures(sentence, known):
            continue
        if not asked and _ASKS.search(sentence) and re.search(r"[?؟]", sentence):
            asked = True
            if not _only_asks(sentence, known):
                others.append(sentence)
        elif m := _stated(sentence):
            chosen.append(sentence)
            others += [part for part in (m["before"], m["after"]) if part]
        elif not _TO_CHOOSE.fullmatch(sentence.strip(" .!")):
            others.append(sentence)
            doubt |= bool(chosen and (_OF_THEM.search(sentence) or _ALL.search(sentence)))
    if chosen and not (doubt or any(_DENIES.search(s) for s in others)):
        return Told("one", tuple(chosen))
    return Told("other" if others or chosen else "nothing")


__all__ = ["about"]
