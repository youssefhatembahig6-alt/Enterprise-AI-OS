"""The amounts an employee gives and what each one is for, by fixed rules in both scripts.

"Construction: EUR 700,000", "EUR 700,000 for construction" and "construction needs EUR
700,000" say the same, so all three read the same. Every amount keeps a name and a role:
none leaves the cost checks because of how it was worded.

``cost``: money the decision spends. ``part``: the same, and the employee says that it is not
all of it ("excluding equipment", "at least"). ``unclear``: what it is for is not said, so it
keeps other costs from being taken as complete and is never checked itself. ``other``: not a
cost of the decision (a budget, a limit, revenue, a loan)."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from app.consultant.calc import dec
from app.consultant.words import ARABIC, bare, cue, plain

Role = Literal["cost", "part", "extra", "unclear", "other"]

_CODES = r"USD|EUR|GBP|EGP|SAR|AED|KWD|QAR"
_SYMBOL = {"$": "USD", "€": "EUR", "£": "GBP"}
# Currency names after an amount ("600,000 euros"), as an Arabic question reads once it is
# translated to English. Plain "pounds" is left out: it does not say which pound.
_NAMED = (
    ("QAR", r"qatari\s+riyals?"),
    ("KWD", r"kuwaiti\s+dinars?"),
    ("AED", r"(?:uae\s+|emirati\s+)?dirhams?"),
    ("SAR", r"(?:saudi\s+)?riyals?"),
    ("EGP", r"egyptian\s+pounds?"),
    ("GBP", r"pounds?\s+sterling"),
    ("USD", r"(?:us\s+)?dollars?"),
    ("EUR", r"euros?"),
)
_AFTER = _CODES + "|" + "|".join(pattern for _, pattern in _NAMED)
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_SCALE_RE = r"(?:\s?(?:k|m|mn|bn|b|thousand|million|billion))?\b"
_SCALE = {
    "": Decimal(1),
    "k": Decimal(1000),
    "thousand": Decimal(1000),
    "m": Decimal(1_000_000),
    "mn": Decimal(1_000_000),
    "million": Decimal(1_000_000),
    "b": Decimal(1_000_000_000),
    "bn": Decimal(1_000_000_000),
    "billion": Decimal(1_000_000_000),
}
MONEY = re.compile(
    rf"(?:(?P<c1>{_CODES})\s?|(?P<sym>[$€£])\s?)(?P<n1>{_NUM})(?P<s1>{_SCALE_RE})"
    rf"|(?P<n2>{_NUM})(?P<s2>{_SCALE_RE})\s?(?P<c2>{_AFTER})\b",
    re.I,
)


def _value(number: str, scale: str | None) -> Decimal:
    value = dec(number.replace(",", "")) * _SCALE.get((scale or "").strip().lower(), Decimal(1))
    return value.quantize(Decimal(1)) if value == value.to_integral_value() else value


def parse_money(match: re.Match[str]) -> tuple[Decimal, str]:
    currency = (match.group("c1") or match.group("c2") or "").upper()
    if currency and not re.fullmatch(_CODES, currency):
        currency = next(code for code, pattern in _NAMED if re.fullmatch(pattern, currency, re.I))
    if not currency and match.group("sym"):
        currency = _SYMBOL[match.group("sym")]
    number = match.group("n1") or match.group("n2")
    return _value(number, match.group("s1") or match.group("s2")), currency


# -- one way of writing a figure -------------------------------------------------------------------

# Arabic-Indic digits, and the Arabic thousands and decimal separators.
DIGITS = str.maketrans(
    {**{chr(0x660 + n): str(n) for n in range(10)}, "\u066c": ",", "\u066b": "."}
)
_NO_SCALE = r"(?!\s?(?:k|m|mn|bn|b|thousand|million|billion)\b)"
_SPACED = re.compile(r"(?<![\d.,])[1-9]\d{0,2}(?:[ \u00a0\u202f]\d{3})+(?![\d,]|\.\d)")
_DOTTED = re.compile(rf"(?<![\d.,])[1-9]\d{{0,2}}(?:\.\d{{3}})+(?![\d,]|\.\d){_NO_SCALE}")
_SCALE_AR = (
    (re.compile(r"(?<=\d)\s*(?:[أا]لف|[آا]لاف)(?!\w)"), " thousand"),
    (re.compile(r"(?<=\d)\s*(?:مليون|ملايين)(?!\w)"), " million"),
    (re.compile(r"(?<=\d)\s*(?:مليار|مليارات)(?!\w)"), " billion"),
)
_NAMED_AR = (
    ("EUR", r"يورو"),
    ("USD", r"دولار(?:[اً]*|ات)?(?:\s+[أا]م[ي]?ر[ي]?كي)?"),
    ("QAR", r"ريال(?:[اً]*|ات)?\s+قطري"),
    ("SAR", r"ريال(?:[اً]*|ات)?(?:\s+سعودي)?"),
    ("AED", r"درهم(?:[اً]*)?(?:\s+[إا]ماراتي)?"),
    ("KWD", r"دينار(?:[اً]*)?\s+كويتي"),
    ("EGP", r"جنيه(?:[اً]*|ات)?\s+مصري"),
    ("GBP", r"جنيه(?:[اً]*|ات)?\s+[إا]?سترليني"),
)
_MONEY_AR = tuple(
    (code, re.compile(rf"(?<![\d.,])((?:{_NUM})(?:\s?(?:thousand|million|billion))?)\s*{p}(?!\w)"))
    for code, p in _NAMED_AR
)


# "600,000 to 700,000 EUR", "between EUR 600,000 and 700,000": the currency is that of both.
_LARGE = r"\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?\s?(?:k|m|thousand|million)\b"
_ENDS = re.compile(
    rf"(?P<both>(?:\bbetween|(?<!\w)بين)\s+)?(?P<c1>(?:{_CODES})\s?|[$€£]\s?)?(?P<low>{_LARGE})"
    rf"(?P<mid>\s*(?:to|up to|[إا]ل[ىي]|[-\u2013\u2014]|and|و)\s*)"
    rf"(?P<c2>(?:{_CODES})\s?|[$€£]\s?)?(?P<high>{_LARGE})(?P<c3>\s?(?:{_CODES})\b)?",
    re.I,
)


def _one_currency(m: re.Match[str]) -> str:
    code = (m["c1"] or m["c2"] or m["c3"] or "").strip()
    if not code or (not m["both"] and m["mid"].strip().lower() in ("and", "و")):
        return m.group(0)
    return f"{m['both'] or ''}{code} {m['low']}{m['mid']}{code} {m['high']}"


def one_form(text: str) -> str:
    """The text with its figures written one way: Arabic digits, "700 000 EUR" and
    "700.000 EUR" are all read as seven hundred thousand, never as seven hundred or nothing."""

    text = text.translate(DIGITS)
    for pattern, scale in _SCALE_AR:
        text = pattern.sub(scale, text)
    text = _SPACED.sub(lambda m: re.sub(r"\s", ",", m.group(0)), text)
    if not re.search(r"\bKWD\b|kuwaiti|كويتي", text, re.I):  # a dinar has a thousand fils
        text = _DOTTED.sub(lambda m: m.group(0).replace(".", ","), text)
    for code, pattern in _MONEY_AR:
        text = pattern.sub(lambda m, code=code: f"{code} {m.group(1)}", text)  # type: ignore[misc]
    return _ENDS.sub(_one_currency, text)


# -- what a name says about a cost -----------------------------------------------------------------

BUDGET = cue(r"budget(?:s|ed)?", "ميزانيه", "موازنه")
# "Cost per account executive per year": a rate, never the cost of an option.
RATE = re.compile(
    r"\b(?:per|each|apiece|annual|monthly|yearly|hourly|salary|wage|rate|unit (?:cost|price))\b"
    r"|(?<!\w)(?:شهري[اً]*|سنوي[اً]*|لكل|في (?:الشهر|السن[ةه]))(?!\w)",
    re.I,
)
# A part of what one step costs ("equipment", "تكلفة البناء"), whatever the step is.
PART_WORDS = (
    r"construction|building|build|equipment|machin\w+|labou?r|materials?|furnitur\w+|"
    r"fit[- ]?out|fitting|racking|licen[cs]\w+|permits?|training|install\w*|shipping|"
    r"transport\w*|freight|salar\w+|wages?|payroll|staff\w*|recruit\w*|marketing|advertis\w+|"
    r"rent|utilities|power|insurance|tax(?:es)?|customs|duties|maintenance|consult\w+|legal|"
    r"contingency|software|hardware|land|design|fees?|deposits?|security|set-?up|commissions?|"
    r"phase \w+|stage \w+"
)
PART_WORDS_AR = (
    "بناء", "انشاء", "انشاءات", "معدات", "اجهزه", "عماله", "مواد", "اثاث", "تجهيز", "تجهيزات",
    "تراخيص", "تصاريح", "تدريب", "تركيب", "شحن", "نقل", "رواتب", "اجور", "تسويق", "ايجار",
    "تامين", "ضرائب", "جمارك", "صيانه", "استشارات", "برمجيات", "ارض", "تصميم", "رسوم",
)  # fmt: skip
PART = cue(PART_WORDS, *PART_WORDS_AR)
# Words that say it is a cost, not of what.
COST_WORD = cue(
    r"it|this|that|these|will|would|should|may|might|which|costs?|expenses?|price|total|overall|"
    r"whole|full|complete|all-in|in all|altogether|estimated|expected|investment|"
    r"spend(?:ing)?|expenditure|outlay|capex|amount|sum|money|value|project|the|of|for|and|in|proposed|grand|entire|all|"
    r"(?:(?<=whole )|(?<=entire ))(?:job|thing|works?|lot|scheme|undertaking|exercise|operation)",
    "تكلفه", "تكاليف", "كلفه", "اجمالي", "اجماليه", "كامله", "كلي", "كليه", "مجموع", "سعر",
    "ثمن", "قيمه", "مبلغ", "مشروع", "نفقه", "نفقات", "مصروف", "مصروفات", "مصاريف",
    "كلف", "كلفت", "يكلف", "تكلف", "سيكلف", "ستكلف", "كلفنا", "كلفتنا",
    "يكلفنا", "تكلفنا", "سيكلفنا", "ستكلفنا",
)  # fmt: skip
ALL_OF_IT = cue(
    r"total|overall|whole|entire|(?:full|complete) (?:cost|price)|in all|all told|altogether|"
    r"all[- ]in(?! (?:all|one|the|place))",
    "اجمالي", "اجماليه", "كامله", "كلي", "كليه", "مجموع", "اجمالا",
)  # fmt: skip
_GIVEN_PLAN = r"(?! (?:plan|option|scenario|offer|version|opening|expansion|launch|rollout))"
# "Another quote says EUR 700,000" gives another figure, not a further cost.
_ANOTHER = (
    r"another(?! (?:(?:one|quotes?|quotations?|estimates?|figures?|source|document|report|"
    r"supplier|vendor|contractor) )?(?:says?|said|puts|gives|shows?|states?|estimates?|claims?)\b)"
)
_NOT_ALL = cue(
    r"excl|exclud\w*|exclusive of|not includ\w*|without|before|plus|if|assuming|provided|unless|"
    r"still|and more|or more|at least|"
    r"minimum|no less than|upwards of|starting (?:at|from)|more than|above|"
    r"first (?:phase|stage|instal\w*|payment|part|step|year|month|quarter)|"
    rf"initial(?:ly)?{_GIVEN_PLAN}|up ?front|deposit|down ?payment|advance|"
    rf"to (?:start|begin|get started)|so far|already|(?:part|half|some|most) of|"
    rf"partial(?:ly)?{_GIVEN_PLAN}|{_ANOTHER}|additional|extra|further|also|"
    r"phase (?:one|1|i)|stage (?:one|1|i)",
    "بدون", "دون", "باستثناء", "عدا", "قبل", "بخلاف", "اضافي", "اضافيه", "اخري", "مبدئيا",
    "دفعه", "عربون", "مقدم",
)  # fmt: skip
# Said to come on top of what was given before it, so what came before is not all of it.
_ON_TOP = cue(
    rf"{_ANOTHER}|additional|extra|further|also|in addition|on top|contingency|buffer|overruns?",
    "اضافي", "اضافيه", "بالاضافه",
)  # fmt: skip
_PLUS = re.compile(r"\bplus\b|[&+]|(?<!\w)زائد(?!\w)", re.I)
# "EUR 400,000 of it" is inside what was given before.
_SHARE = re.compile(
    r"\s*of (?:it|this|that|which|the (?:total|whole|sum))\b|"
    r"\s*من(?:\u0647\u0627|\u0647)(?!\w)",
    re.I,
)
_WITHIN = re.compile(r"\binclud\w*|\bof which\b|(?<!\w)(?:منها|يشمل|تشمل|شامل[ةه]?)(?!\w)", re.I)
# "EUR 600,000 or EUR 700,000": two figures for one cost.
_OR_ELSE = re.compile(r"\s*,?\s*(?:or|او|أو|/)\s*(?:even |maybe |perhaps |about |around )?", re.I)
# "EUR 600,000 to EUR 700,000", "between EUR 600,000 and EUR 700,000": neither is the cost.
_RANGE = re.compile(r"\s*(?:(?:up )?to|[إا]ل[ىي]|[-\u2013\u2014])\s*(?:about |around )?", re.I)
_BETWEEN = re.compile(r"(?:\bbetween|(?<!\w)بين)\s*$", re.I)
_AND = re.compile(r"\s*(?:and\s|و)\s*", re.I)
# Only right before the amount: "from EUR 600,000", "over EUR 600,000", "between ... and ...".
_FROM = re.compile(r"\b(?:from|over|between|first)\s*$|(?<!\w)(?:من|بين|على ال[أا]قل)\s*$", re.I)

# Money a decision brings in, or that pays for it: never what it costs.
_INCOME = re.compile(
    r"revenues?|sales|income|turnover|profits?|margins?|benefits?|savings?|returns?|earnings|"
    r"gains?|loans?|grants?|funding|financing|subsid(?:y|ies)|cash|limits?|cap|ceiling|"
    r"threshold|proceeds|receipts|credit|reserves?|refunds?|"
    r"ايرادات?|مبيعات|دخل|ربح|ارباح|عائد|عوائد|وفورات|توفير|قرض|منحه|تمويل|حد|سقف",
    re.I,
)
# After such a word it stays the same money ("sales target", "cash flow").
_STILL = frozenset(
    "flow value target targets stream amount line money available expected forecast figure "  # noqa: SIM905
    "figures growth increase total estimate estimates balance position volume uplift projected "
    "متوقع متوقعه متاح متاحه".split()
)
_GENERIC = frozenset(
    [
        "amount",
        "value",
        "total",
        "level",
        "sum",
        "share",
        "rest",
        "اجمالي",
        "قيمه",
        "مبلغ",
        "صافي",
        "حجم",
    ]
)
_CUT = re.compile(
    r"\b(?:from|of|for|in|on|by|after|at|per|before|with|to|over|during|this|next|last)\b|[(,\d]"
)


_LIMITED = cue(r"budget|spending", "ميزانيه", "موازنه", "انفاق", "صرف", "مالي", "تمويل", "تكلفه")


def is_income(label: str) -> bool:
    """Whether a name is one of money that is no cost, by the word it is about: "expected
    revenue" is, "sales office fit-out" and "loan repayment" are not."""

    words = [w for w in re.findall(r"[^\W\d_]+|[(,\d]", plain(label)) if w]
    if ARABIC.search(label):  # what it is about comes first
        named = [bare(w) for w in words if bare(w) not in _GENERIC]
        if named == ["سقف"]:
            return False  # a roof as often as a limit: asked about (``roof_or_limit``)
        if len(named) > 1 and named[0] == "سقف" and not _LIMITED.search(" ".join(named[1:])):
            return False  # "سقف المستودع" is the roof of the depot, not a spending limit
        return bool(named and _INCOME.fullmatch(named[0]))
    pieces = [p.split() for p in _CUT.split(plain(label))]
    pieces = [p for p in pieces if p]
    if len(pieces) > 1 and all(w in _GENERIC for w in pieces[0]):
        pieces = pieces[1:]
    head = pieces[0] if pieces else []
    while len(head) > 1 and head[-1] in _STILL:
        head = head[:-1]
    return bool(head and _INCOME.fullmatch(head[-1].strip(".:;-")))


def roof_or_limit(label: str) -> bool:
    """ "السقف" on its own is a roof or a limit: which one is asked, never assumed."""

    return [bare(w) for w in plain(label).split()] == ["سقف"]


def typed_role(label: str) -> Role:
    """The role of an amount the employee typed under a name of its own."""

    low = plain(label)
    if BUDGET.search(low) or is_income(label):
        return "other"
    if roof_or_limit(label):
        return "unclear"
    return "extra" if _ON_TOP.search(low) else "part" if _NOT_ALL.search(low) else "cost"


# -- reading the text around an amount -------------------------------------------------------------

_SENTENCE = re.compile(r"[.!?؟;](?=\s|$)|\n")
_AND = re.compile(
    r"\s+(?:and|plus|&|or|but|while|whereas|versus|vs\.?|against|compared (?:with|to)|"
    r"او|أو|مقابل)\s+|"
    r"[,،;]\s*|\s+و(?=ال|لل|تكلف|كلف|نحتاج|سعر|ثمن|(?:[A-Z]{3}\b)|[\d$€£])"
)
_SPENDS = cue(
    r"need\w*|pay\w*|paid|spen[dt]\w*|cost\w*|pric\w+|quot\w+|requir\w*|tak(?:e|es|ing)|"
    r"charg\w*|afford|invest\w*|buy\w*|purchas\w*|commit\w*|allocat\w*|goes? to",
    "نحتاج", "سنحتاج", "يحتاج", "تحتاج", "سيحتاج", "ستحتاج", "ندفع", "سندفع", "ننفق", "سننفق",
    "نصرف", "تكلف", "يكلف", "ستكلف", "سيكلف", "يتطلب", "تتطلب", "تكلفه", "سعر", "ثمن",
    "نستثمر",
)  # fmt: skip
_BRINGS = cue(
    r"earn\w*|generat\w+|brings?(?: in)?|sav(?:e|es|ed|ing)|receiv\w+|rais(?:e|es|ed|ing)|"
    r"gain\w*|mak(?:e|es|ing)|made|recover\w*|return\w*|yield\w*|cover(?:s|ed)?|contribut\w+|"
    r"sell\w*|sold|owes? us|lend\w*|lent|borrow\w*|won|win|pa(?:y|ys|id) (?:us )?back|"
    r"(?:customers?|clients?|tenants?|buyers?)(?: (?:would|will|could|may|might))?(?: each)? "
    r"(?:pay|pays|paid)",
    "نوفر", "سنوفر", "يوفر", "سيوفر", "نربح", "سنربح", "نحقق", "سنحقق", "يحقق", "سيحقق", "يدر",
    "سيدر", "نحصل", "سنحصل", "نقترض",
)  # fmt: skip
_AT_HAND = re.compile(
    r"^\s*(?:is\s+|are\s+)?(?:available|left|in the bank|in cash|to spend|on hand|متاح)", re.I
)
_ABOUT = re.compile(
    r"(?:(?:^|\s)(?:about|around|roughly|approximately|approx\.?|nearly|almost|some|only|just|"
    r"another|up to|at least|at most|over|above|more than|less than|under|between|from|"
    r"no less than|upwards of|us|the company|(?:an?|the)(?=\s*$)|"
    r"(?:an? |the )?(?:total|sum|maximum|minimum|"
    r"estimated|additional|extra|further|initial|first)(?: of)?|also|probably|likely|"
    r"حوالي|نحو|تقريبا|من|بين))+\s*$",
    re.I,
)
_LINK = re.compile(
    r"(?:\s*[:=\u2013-]|(?:^|\s+)(?:(?:will|would|should|could|may|might|can|must|has to|have to|"
    r"(?:is|are) going to)\s+(?:(?:probably|likely|only|also)\s+)?)?"
    r"(?:(?:is|are|was|were|be)(?:\s+(?:estimated|quoted|priced|costed|expected|set|put|planned|"
    r"budgeted)(?:\s+(?:at|to be|to cost|to come to))?)?|costs?|costing|at|of|needs?|requires?|"
    r"takes?|totals?|equals?|(?:comes?|amounts?|runs?|adds? up)\s+to|quote[sd]?|charges?|"
    r"(?:estimated|quoted|priced) at)"
    r"|(?:^|\s+)(?:هي|هو|تبلغ|يبلغ|ستبلغ|سيبلغ|بلغت|س?[تي]كلف(?:نا)?|تحتاج|يحتاج|ستحتاج|سيحتاج|"
    r"تتطلب|يتطلب|بقيم[ةه]|بمبلغ|بتكلف[ةه]|بسعر|بـ))\s*$",
    re.I,
)
# A sentence that opens with one of these is about someone or something else first ("we need",
# "in total it", "should we open"); its opening words name no cost.
_OPENERS = frozenset(
    "we i you they it he she this that these those there here should would could can may might "  # noqa: SIM905
    "will shall do does did if given assuming assume suppose let since because as in for so also "
    "then now with but what نحن هل اننا اذا".split()
)
_LEAD_IN = _OPENERS | frozenset(
    "the a an our need needs needed require requires required have has had to pay paying paid "  # noqa: SIM905
    "spend spending invest expect think believe reckon estimate estimated know want wish like get "
    "take takes afford be is are was total altogether overall all only just still please and or "
    "commit put set aside about around allocate going نحتاج سنحتاج ندفع سندفع ننفق سننفق نصرف "
    "نستثمر سيكلف ستكلف يكلف تكلف سيكلفنا ستكلفنا يكلفنا تكلفنا سيتطلب يتطلب".split()
)
_ARTICLES = frozenset(
    "and or the a an with what happens but then although though while whereas however yet".split()  # noqa: SIM905
)
_AT_A_COST = re.compile(
    r"\s+(?:at|for|with)\s+(?:an?|the)\s+(?:\w+\s+)?(?:cost|price|sum|investment|amount)$", re.I
)
_GOES_TO = re.compile(
    r"^[\s,]*(?:(?:of|from|out of)\s+(?:the|our|this|its)\s+(?:\w+\s+){0,2}budget\b\s*)?"
    r"(?:of (?:it|this|that|which|the total)\s+)?(?:(?:which|that)\s+)?"
    r"(?:(?:is|are|was|were|(?:will|would|must|should|has to|have to) be)\s+)?"
    r"(?:(?:needed|required|necessary|planned|reserved|allocated|set aside|paid|spent)\s+)?"
    r"(?P<takes>(?:covers?|covering|goes?|going|pays?|paying)\s+)?"
    r"(?P<way>(?:(?:for|on|in|towards?|to|of|as)\s+)*)",
    re.I,
)
_NP_END = re.compile(
    r"[,;:(]|\b(?:which|that|who|so|because|if|when|while|over|within|by|before|after|next|last|"
    r"from|per|with|without|but|in total|in all|altogether|overall|each|every|excluding|"
    r"exclusive|not|plus|at|is|are|was|will|would|should|a (?:month|year|week|day)|"
    r"monthly|annually|yearly|to|and (?:we|i|it|they|this|that|then|there))\b"
    r"|(?<!\w)(?:في|من|قبل|بدون|شهري[اً]*|سنوي[اً]*|لكل|التي|الذي)(?!\w)",
    re.I,
)
_WHEN = re.compile(
    r"\b(?:in\s+)?(?:(?:19|20)\d\d|q[1-4]|year \w+|this|next|last|year|month|quarter|now|today|"
    r"soon)\b.*$",
    re.I,
)
_IT = re.compile(r"^(?:it|this|that|them|these|everything|all(?: of)?(?: it| this)?|start|begin)$")
_EVERY = re.compile(
    r"\b(?P<per>per (?:\w+))|\b(?:a|each|every)\s+(?P<unit>month|year|week|day|quarter)\b|"
    r"/\s?(?P<slash>month|year|week|day)|\b(?P<ly>monthly|annually|yearly|weekly|each|apiece)\b|"
    r"(?<!\w)(?P<ar>شهري[اً]*|سنوي[اً]*|لكل \w+|في (?:الشهر|السن[ةه]))(?!\w)",
    re.I,
)
_LY = {"monthly": "month", "annually": "year", "yearly": "year", "weekly": "week"}
_INVEST = re.compile(r"\b(invest\w*|spend\w*|expenditure|purchase|buy)\b", re.I)
# What someone else paid, or was paid before, is no cost of this decision.
_ELSEWHERE = cue(
    r"competitors?|rivals?|last (?:year|quarter|month)|years? ago|previously|used to",
    "المنافس", "المنافسون", "المنافسين", "الماضي", "الماضيه", "سابقا",
)  # fmt: skip
_OPEN_ENDED = re.compile(r"\s*(?:\+|(?:to|-|\u2013)\s*(?:[A-Z]{3}\s?|[$€£]\s?)?\d)")
_THERE_IS = re.compile(r"\s*(?:and |but )?there\b|\s*(?:و)?(?:هناك|يوجد)(?!\w)", re.I)
_WORTH = re.compile(r"\b(?:worth|valued at)\s*$", re.I)


_LONG = 6  # words in the name of a cost, at most


_BIDS = re.compile(r"quote[sd]?", re.I)
_NOTED = re.compile(r"(?P<name>[^,،()]+)\((?P<note>[^()]{2,40})\)$")
_PLACED = re.compile(r"[^\W\d_]+(?: [^\W\d_]+)?, [A-Z][\w-]+")  # "Depot, Cairo"


def _before(text: str) -> tuple[str, bool]:
    """(the name given before an amount, whether the words between them say it is its cost)."""

    text = _ABOUT.sub("", " " + text.rstrip()).strip()
    link = _LINK.search(text)
    subject = (text[: link.start()] if link else text).strip(" -\u2013:,.(")
    if noted := _NOTED.search(subject):  # "Depot (Cairo): EUR 900,000"
        subject = f"{noted.group('name').strip()} ({noted.group('note').strip()})"
    elif not (link and link.group().strip() == ":" and _PLACED.fullmatch(subject)):
        subject = re.split(r"[,،(]\s*", subject)[-1]
    words = subject.split()
    if words and words[0].lower() in _OPENERS:
        while words and words[0].lower().strip(",") in _LEAD_IN:
            words = words[1:]
    while words and words[0].lower() in _ARTICLES:
        words = words[1:]
    name = _AT_A_COST.sub("", " ".join(words))
    for_it = re.search(r"(?:^|\s)(?:for|by|with|spending|paying|costing)$", name, re.I)
    if for_it:  # "Should we open the depot for EUR 700,000?"
        return name[: for_it.start()].strip(), True
    if link and _BIDS.fullmatch(link.group().strip()) and name:
        return f"{' '.join(name.split()[-_LONG:])} quoted", True  # who, and not what for
    if link is None and len(words) > _LONG:  # a clause, not a name
        return "", False
    return " ".join(name.split()[-_LONG:]), link is not None


def _after(text: str) -> tuple[str, bool]:
    """(what is said right after an amount that it is for, whether a word like "for" says so)."""

    inside = re.match(r"\s*\((?P<in>[^)]{2,60})\)", text)
    goes = _GOES_TO.match(text)
    way = bool(goes and (goes.group("way") or goes.group("takes"))) or bool(inside)
    rest = inside.group("in") if inside else text[goes.end() :] if goes else text
    rest = rest.strip()
    if ARABIC.match(rest) and re.match(r"(?:لل|ل|على |في |من [أا]جل )\w", rest):
        rest, way = re.sub(r"^(?:لل|ل(?=\w{3})|على |في |من [أا]جل )", "", rest), True
    if end := _NP_END.search(rest):
        rest = rest[: end.start()] if end.start() or not way else rest
    rest = " ".join(_WHEN.sub("", rest).strip(" -.!?؟").split())
    words = rest.split()
    while words and words[0].lower() in _ARTICLES | {"our", "its", "their", "this", "that"}:
        words = words[1:]
    name = " ".join(words[:_LONG])
    return ("" if _IT.match(name.lower()) else name), way


@dataclass(frozen=True)
class Amount:
    label: str
    value: Decimal
    currency: str | None
    role: Role


_HOLLOW = cue(
    r"was|were|actually|really|not|now|instead|rather", "كان", "كانت", "فعلا", "ليس", "و", "الي"
)


def _generic(name: str) -> bool:
    left = _HOLLOW.sub(" ", COST_WORD.sub(" ", plain(name)))
    return not re.search(r"\w", left)


def _named(before: str, after: str, asked: bool) -> tuple[str, bool]:
    """(the name of an amount, whether its wording says that it is a cost). ``asked``: it is
    the one amount of the question itself ("Should we invest EUR 9,000 in training?")."""

    left, linked = _before(before)
    right, way = _after(after)
    linked = linked or bool(left)  # "the equipment EUR 210,000"
    if re.search(r"\b(?:we|have|had|has|i) budgeted$", before.strip(), re.I):
        return "budget", False
    for name in (left, right):
        if BUDGET.search(plain(name)):
            return name, False
    left, right = ("" if not _HOLLOW.sub(" ", plain(n)).strip(" ()") else n for n in (left, right))
    whole = bool(ALL_OF_IT.search(plain(f"{before} {after}")))
    if _INVEST.search(before[-40:]) and (asked or not right):
        return "proposed investment", True
    if left and right and not _generic(left):
        name = left if plain(right) in plain(left) else f"{left} ({right})"
    elif right and not _generic(right):
        name = right
    else:
        name = left or right
    if not name or (_generic(name) and whole):
        return ("total cost" if whole else "amount"), linked or way
    if whole and not ALL_OF_IT.search(plain(name)) and not _generic(name):
        name = f"{name} in total"
    return name[:80], linked or way


def _role(label: str, before: str, after: str, said: bool) -> Role:
    if BUDGET.search(plain(label)) or is_income(label):
        return "other"
    if roof_or_limit(label):
        return "unclear"
    low = plain(before)
    spends = [m.end() for m in _SPENDS.finditer(low)]
    brings = [m.end() for m in _BRINGS.finditer(low)]
    if brings and (not spends or brings[-1] >= spends[-1]):
        return "other"
    if _AT_HAND.match(after):
        return "other"
    after = re.split(r"\bbut\b|;", after)[0]
    if _WORTH.search(before) or _ELSEWHERE.search(f"{low} | {plain(after)}"):
        return "unclear"
    if _THERE_IS.match(before) and not spends:
        return "unclear"
    if _SHARE.match(after):
        return "part"
    near = f"{low[-30:]} | {plain(after)} | {plain(label)}"
    if _ON_TOP.search(f"{low[-30:]} | {plain(label)}") and not _WITHIN.search(before):
        return "extra"
    if _NOT_ALL.search(near) or _FROM.search(before) or _OPEN_ENDED.match(after):
        return "part"
    if said or spends or PART.search(plain(label)):
        return "cost"
    return "unclear"


def _pieces(text: str, spans: list[tuple[int, int]]) -> list[tuple[str, str, str]]:
    """(before, after, the sentence's closing mark) of each amount: its own words only. The
    words between two amounts are divided at the last "and" or comma between them."""

    stops = [m.start() for m in _SENTENCE.finditer(text)]
    before, after, marks = [], [], []
    for start, end in spans:
        left = max((s + 1 for s in stops if s < start), default=0)
        right = min((s for s in stops if s >= end), default=len(text))
        before.append(text[left:start])
        after.append(text[end:right])
        marks.append(text[right : right + 1])
    for i in range(1, len(spans)):
        prev_end, start = spans[i - 1][1], spans[i][0]
        if any(prev_end <= s < start for s in stops):
            continue
        between = text[prev_end:start]
        cut = list(_AND.finditer(between))
        if cut:
            after[i - 1], before[i] = between[: cut[-1].start()], between[cut[-1].end() :]
            if re.search(r"plus|&", cut[-1].group(0)):
                after[i - 1] += " "
        elif re.match(r"\s*(?:for|on|in|to|is|goes|لل|ل\w)", between, re.I):
            after[i - 1], before[i] = between, ""
        else:
            after[i - 1], before[i] = "", between
    return list(zip(before, after, marks, strict=True))


# -- amounts without a currency, or in words -------------------------------------------------------

_POUNDS = re.compile(
    rf"(?<![\w.,])(?P<n>{_NUM})(?P<s>{_SCALE_RE})\s?(?:pounds?\b|جنيه(?:[اً]*|ات)?(?!\w))", re.I
)
_BARE = re.compile(
    r"(?<![\w.,/-])(?P<n>\d{1,3}(?:,\d{3})+|\d{5,}|(?!19\d\d\b|20\d\d\b)\d{4}\b|"
    r"\d+(?:\.\d+)?(?=\s?(?:k|m|mn|bn|thousand|million|billion)\b))"
    rf"(?P<s>{_SCALE_RE})(?![\w%/-]|[.,]\d)",
    re.I,
)
_NO_UNIT = re.compile(
    r"^\s*(?:$|[.,;:)!?؟،]|(?:for|on|to|in total|in all|and|plus|per|each|a (?:month|year)|before|"
    r"excluding|is|goes)\b|لل|ل(?=\w)|و)",
    re.I,
)
_ASKS_MONEY = re.compile(
    r"(?:\b(?:needs?|pay|paying|spend|spending|costs?|costing|quoted|afford|charges?)"
    r"|(?<!\w)(?:س?نحتاج|س?ندفع|س?ننفق|س?[تي]كلف|بتكلف[ةه]|بقيم[ةه]|بمبلغ))\s*$",
    re.I,
)
_A_NUMBER = re.compile(
    r"\b(?:order|invoice|ticket|po|no|number|ref\w*|id|item|case|contract|project|issue|code)"
    r"[.:#]?\s*#?\s*$",
    re.I,
)
_IN_WORDS = re.compile(
    r"(?<![\d.,]\s)(?<!\d)\b(?:hundred|thousand|million|billion|grand)s?\s+(?:of\s+)?"
    rf"(?:{_AFTER}|pounds?)\b|(?<!\w)(?:[أا]لف|[آا]لاف|مليون|ملايين|مليار)\s+"
    r"(?:يورو|دولار|ريال|درهم|دينار|جنيه)",
    re.I,
)


def _is_money(before: str, after: str) -> bool:
    """Whether a number without a currency stands where a cost does. "5,000 customers" and
    "12,000 square metres" do not."""

    if not _NO_UNIT.match(after):
        return False
    head = _ABOUT.sub("", " " + before.rstrip())
    if _ASKS_MONEY.search(head):
        return True
    if _A_NUMBER.search(head):
        return False
    name, _ = _before(before)
    purpose, way = _after(after)
    if _LINK.search(head) and name and (PART.search(plain(name)) or _generic(name)):
        return True
    if re.search(r"\bfor\s*$", before) and re.match(r"\s*[.?!]?\s*$", after):
        return True
    return way and bool(PART.search(plain(purpose)))


def in_words(text: str) -> bool:
    """Whether an amount is written out ("half a million euros"), which is never guessed."""

    text = one_form(text)
    read = [m.span() for m in MONEY.finditer(text)]
    return any(
        not any(a < m.end() and m.start() < b for a, b in read) for m in _IN_WORDS.finditer(text)
    )


_OPEN_COST = re.compile(
    r"\bnot (?:yet |been |yet been )?(?:includ|pric|quot|cost|count|cover|cater)ed\b|"
    r"\b(?:do|does|did)(?:n't| not) (?:yet )?(?:include|cover|count)\b|\bexclud(?:es|ed)\b|"
    r"\b(?:the rest|the balance|the remainder)\b|\bmore (?:costs?|to come|later|to pay)\b|"
    r"\bno (?:quote|price|cost|figure)s? (?:yet|for)\b|\bon top\b|\bto be (?:confirmed|determined|"
    r"priced|quoted)\b|\btb[cd]\b|\b(?:is|are|still) (?:un(?:known|priced|costed)|missing)\b|"
    r"\b(?:extra|additional|further|other|hidden) costs?\b|"
    r"\b(?:extra|separate(?:ly)?|to follow)(?=\s*(?:$|[,;)]))|"
    r"\balso (?:needs?|requires?|takes?)\b(?! (?:to|approval|permission|time|your|a decision))|"
    r"(?<!\w)(?:غير (?:مشمول[ةه]?|شامل[ةه]?|معروف[ةه]?|محدد[ةه]?)|لا (?:ي|ت)شمل|باقي|"
    r"تكاليف [أا]خر[ىي])"
    r"(?!\w)",
    re.I,
)
_NOT_COSTS = cue(r"demand|market|benefits?|revenues?|sales|risks?|returns?|date|timing|when",
                 "الطلب", "السوق", "الايرادات", "المبيعات", "المخاطر")  # fmt: skip


def left_open(text: str) -> bool:
    """Whether the employee says, anywhere in the text, that something is not in the costs
    they gave ("Equipment is not included.", "the depot also needs vans")."""

    for sentence in _SENTENCE.split(one_form(text)):
        for m in _OPEN_COST.finditer(sentence):
            clause = re.split(r"[,،;]|\bbut\b", sentence[: m.start()])[-1]
            if not _NOT_COSTS.search(plain(clause)):
                return True
    return False


_LABELLED = re.compile(
    rf"(?P<label>[A-Za-z][A-Za-z ()/&-]{{2,60}}?)\s*(?::|=|costs?|would cost|is|at|of)\s*"
    rf"(?P<money>(?:(?:{_CODES})\s?|[$€£]\s?)(?:{_NUM}){_SCALE_RE}"
    rf"|(?:{_NUM}){_SCALE_RE}\s?(?:{_AFTER})\b)",
    re.I,
)


# A line that goes on from the one before it ("EUR 600,000" / "for the depot").
_GOES_ON = re.compile(
    r"\(|(?:for|to|in|on|of|at|and|or|plus|per|each|an?|which|that|is|are|as|by|from|with|"
    r"without|exclud\w*|includ\w*|before|after|only|so|but)\b|(?:من|في|او|أو|إلى|الى|لكل)(?!\w)",
    re.I,
)


_CUT_OFF = re.compile(
    r"(?:,|\b(?:and|or|plus|to|of|for|the|an?|is|costs?)|(?<!\w)(?:و|او|أو|من))$", re.I
)
_ITEM = re.compile(r"[^.;:]{1,80}?\s*(?::|=|[-\u2013\u2014]|\bis|\bcosts?|\()\s*¤")


def by_line(text: str) -> str:
    """A list written on lines without full stops, with its lines kept apart: the name on one
    line is not that of the amount above it. A sentence that goes on is left as it is."""

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    out = lines[:1]
    for line in lines[1:]:
        last, this = (MONEY.sub("¤", one_form(part)) for part in (out[-1], line))
        ended = bool(re.search(r"¤[\s)]*$", last)) and not _GOES_ON.match(line)
        listed = "¤" in last and bool(_ITEM.match(this) or this.startswith("¤"))
        apart = ended or (listed and not _GOES_ON.match(this) and not _CUT_OFF.search(last))
        out.append(f"; {line}" if apart else line)
    return " ".join(out)


def read(text: str) -> list[Amount]:
    """Every amount of money in the employee's text, with what it is for. An amount without
    a currency is returned without one: it is asked about, never dropped or guessed."""

    text = one_form(text)
    found = [(m.span(), *parse_money(m)) for m in MONEY.finditer(text)]
    for pattern in (_POUNDS, _BARE):
        for m in pattern.finditer(text):
            if any(a < m.end() and m.start() < b for (a, b), _, _ in found):
                continue
            found.append((m.span(), _value(m.group("n"), m.group("s")), ""))
    found.sort(key=lambda f: f[0])
    pieces = _pieces(text, [span for span, _, _ in found])
    # Figures keep the order, and so the ids, of briefs that are already published: first
    # those named by the words before them, then the others.
    first = {m.start("money") for m in _LABELLED.finditer(text)}
    out: list[tuple[int, Amount]] = []
    last, last_end, opens = None, 0, False
    for ((start, end), value, currency), (before, after, mark) in zip(found, pieces, strict=True):
        between, last_end = text[last_end:start], end
        named_pounds = bool(re.search(r"pound|جنيه", text[start:end], re.I))
        if not currency and not named_pounds and not _is_money(before, after):
            continue
        asked = mark in ("?", "؟") and sum(m in ("?", "؟") for _, _, m in pieces) == 1
        label, said = _named(before, after, asked)
        every = _EVERY.search(after)
        if every and not RATE.search(label):
            unit = every["unit"] or every["slash"] or _LY.get((every["ly"] or "").lower())
            label = f"{label} {every['per'] or every['ar'] or (f'per {unit}' if unit else 'each')}"
        role = _role(label, before, after, said)
        ranged = bool(_RANGE.fullmatch(between)) or (opens and bool(_AND.fullmatch(between)))
        opens = bool(_BETWEEN.search(before))
        if last is not None and ranged and _generic(label) and last.role in ("cost", "part"):
            top = "حتى" if ARABIC.search(last.label) else "up to"
            label = "amount" if _generic(last.label) else f"{last.label} ({top})"
            role = "unclear"
            out[-1] = (out[-1][0], replace(last, role="part"))
        elif last is not None and _OR_ELSE.fullmatch(between) and _generic(label):
            label, role = last.label, last.role
        elif (
            last is not None
            and role == "cost"
            and ALL_OF_IT.search(plain(last.label))
            and _PLUS.search(between)
            and not _WITHIN.search(between)
        ):
            role = "extra"
        rank = 2 if not currency else 0 if start in first else 1
        last = Amount(label, value, currency or None, role)
        out.append((rank, last))
    return [amount for _, amount in sorted(out, key=lambda r: r[0])]


__all__ = [
    "ALL_OF_IT",
    "BUDGET",
    "COST_WORD",
    "MONEY",
    "PART",
    "RATE",
    "Amount",
    "Role",
    "in_words",
    "is_income",
    "left_open",
    "one_form",
    "parse_money",
    "read",
    "roof_or_limit",
    "typed_role",
]
