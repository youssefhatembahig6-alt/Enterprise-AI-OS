# ruff: noqa: RUF001 - Arabic words, one letter at a time
"""What a sentence says about each of its quantities, in Arabic and in English.

A translation can keep every number and still change the rule: "5 hours" for "5 أيام", 3 and
5 exchanged between days and weeks, "at least" for "at most", "after" for "before". So a
sentence is read as its quantities in order, each with its unit and its limit, together with
the lengths of time it speaks of, the order of events and what it denies. ``changed`` compares
the two readings by fixed rules. What it cannot match it refuses: a translation is then asked
for again, or nothing is said. ``replaced`` is the narrow form of it, for a sentence whose
other checks stand elsewhere: only a unit that became another one.

The names of the parties are not compared: that "the employee" and "the manager" changed
places while the numbers kept theirs is not seen here.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from app.documents import language, numeric
from app.documents.identifiers import IDENTIFIER

# -- plain text ------------------------------------------------------------------------------

_PERCENT = re.compile(r"(?:في|ب)\s*(?:ال)?(?:مئه|مائه|ميه)(?!\w)|\bper\s?cent\b")
_SCALED = re.compile(
    r"(\d+(?:\.\d+)?)\s*(thousand|million|billion|الاف|الفا|الف|ملايين|مليون|مليار)(?!\w)"
)
_SCALES = {
    **{"thousand": 1000, "million": 10**6, "billion": 10**9},
    **{"الاف": 1000, "الفا": 1000, "الف": 1000, "ملايين": 10**6, "مليون": 10**6, "مليار": 10**9},
}


def plain(text: str) -> str:
    """Without dates and codes, digits as 0-9, amounts with their scale ("5 آلاف" as 5000)
    and "%" for percent."""

    text = numeric.mask_dates(text).translate(numeric.AR_NUM_TRANS)
    for code in (numeric.ID_RE, IDENTIFIER):
        text = code.sub(" ", text)
    folded = _PERCENT.sub("%", language.fold(text))

    def scaled(m: re.Match[str]) -> str:
        return f"{(Decimal(m.group(1)) * _SCALES[m.group(2)]).normalize():f}"

    return _SCALED.sub(scaled, re.sub(r"(?<=\d),(?=\d{3})", "", folded))


# A name with a digit in it ("q1", "5th") is one word.
_TOKEN = re.compile(
    r"[a-z]+\d[\da-z]*|\d+[a-z][\da-z]*|\d+(?:\.\d+)?|[^\W\d_]+(?:['\u2019][^\W\d_]+)?|[^\w\s]"
)

# -- units -----------------------------------------------------------------------------------

_ARABIC_UNITS = {
    **dict.fromkeys(("دقيقه",), ("minute", "one")),
    **dict.fromkeys(("دقائق", "دقايق"), ("minute", "many")),
    **dict.fromkeys(("ساعه",), ("hour", "one")),
    **dict.fromkeys(("ساعات",), ("hour", "many")),
    **dict.fromkeys(("يوم", "يوما"), ("day", "one")),
    **dict.fromkeys(("ايام", "اياما"), ("day", "many")),
    **dict.fromkeys(("اسبوع", "اسبوعا"), ("week", "one")),
    **dict.fromkeys(("اسابيع",), ("week", "many")),
    **dict.fromkeys(("شهر", "شهرا"), ("month", "one")),
    **dict.fromkeys(("اشهر", "شهور"), ("month", "many")),
    **dict.fromkeys(("سنه", "عام", "عاما"), ("year", "one")),
    **dict.fromkeys(("سنوات", "سنين", "اعوام"), ("year", "many")),
    **dict.fromkeys(("ليله",), ("night", "one")),
    **dict.fromkeys(("ليال", "ليالي"), ("night", "many")),
    **dict.fromkeys(("ثوان", "ثواني"), ("second", "many")),
    **{
        stem + end: (unit, "two")
        for stem, unit in (
            *(("دقيقت", "minute"), ("ساعت", "hour"), ("يوم", "day"), ("اسبوع", "week")),
            *(("شهر", "month"), ("سنت", "year"), ("عام", "year"), ("ليلت", "night")),
        )
        for end in ("ان", "ين")
    },
    **{
        stem + end: (unit, "each")
        for stem, unit in (
            *(("يومي", "day"), ("اسبوعي", "week"), ("شهري", "month"), ("سنوي", "year")),
        )
        for end in ("", "ا", "ه")
    },
}
_ARABIC_WORD = re.compile(
    r"^[وف]?(?:(?P<the>بال|كال|لل|ال)|[بلك])?(?P<noun>" + "|".join(_ARABIC_UNITS) + ")$"
)
_ENGLISH_UNITS = {
    **{unit: (unit, "one") for unit in ("minute", "hour", "day", "week", "month", "year", "night")},
    **{
        f"{unit}s": (unit, "many")
        for unit in ("second", "minute", "hour", "day", "week", "month", "year", "night")
    },
    **{"hr": ("hour", "one"), "hrs": ("hour", "many"), "yr": ("year", "one")},
    **{"yrs": ("year", "many"), "workday": ("workday", "one"), "workdays": ("workday", "many")},
    **{"hourly": ("hour", "each"), "daily": ("day", "each"), "weekly": ("week", "each")},
    **{"monthly": ("month", "each"), "yearly": ("year", "each"), "annual": ("year", "each")},
    **{"annually": ("year", "each"), "annum": ("year", "one"), "nightly": ("night", "each")},
}
_WORK_AR = frozenset({"عمل", "العمل", "دوام", "الدوام"})
_WORK = frozenset({"working", "business", "work"})
# Between a number and its unit: "five full working days", "30-day", "100 Egyptian pounds".
_BETWEEN = _WORK | frozenset(
    [
        "-",
        "‐",
        "‑",
        "full",
        "whole",
        "calendar",
        "consecutive",
        "successive",
        "continuous",
        "additional",
        "extra",
        "more",
        "further",
        "paid",
        "unpaid",
        "official",
        "annual",
        "sick",
        "complete",
        "clear",
        "regular",
        "normal",
        "standard",
        "separate",
        "single",
        "net",
        "us",
        "u.s",
        "american",
        "egyptian",
        "saudi",
        "uae",
        "emirati",
        "british",
    ]
)
_MONEY = (
    (re.compile(r"\$|usd|dollars?|[وبل]?(?:ال)?دولار(?:ات|ا|ان|ين)?"), "USD"),
    (re.compile(r"egp|pounds?|[وبل]?(?:ال)?جنيه(?:ات|ا|ان|ين)?"), "EGP"),
    (re.compile(r"€|eur|euros?|[وبل]?(?:ال)?يورو"), "EUR"),
    (re.compile(r"£|gbp|sterling"), "GBP"),
    (re.compile(r"sar|riyals?|rials?|[وبل]?(?:ال)?ريال(?:ات|ا|ان|ين)?"), "SAR"),
    (re.compile(r"aed|dirhams?|[وبل]?(?:ال)?(?:درهم|دراهم)(?:ا|ان|ين)?"), "AED"),
    (re.compile(r"%"), "%"),
)
_WEEKDAYS = frozenset(["الاحد", "الاثنين", "الثلاثاء", "الاربعاء", "الخميس", "الجمعه", "السبت"])
_DATED = _WEEKDAYS | frozenset(
    [
        "يناير",
        "فبراير",
        "مارس",
        "ابريل",
        "مايو",
        "يونيو",
        "يوليو",
        "اغسطس",
        "سبتمبر",
        "اكتوبر",
        "نوفمبر",
        "ديسمبر",
        "رمضان",
    ]
)
_HOLIDAYS = frozenset(["العطل", "عطل", "العطله", "العطلات", "الاجازات", "الاعياد"])  # أيام العطل
_EVERY = frozenset({"كل", "لكل", "وكل", "في"})
# Words that carry a length of time in one language and are said without it in the other.
_MAY = {
    **dict.fromkeys(("مواعيد", "الدوام", "دوام", "الاضافي", "الاضافيه", "اضافيه"), "hour"),
    **dict.fromkeys(("overtime", "o'clock", "am", "pm"), "hour"),
    **dict.fromkeys(("today", "tomorrow", "yesterday", "daytime", "day's"), "day"),
    **dict.fromkeys(("sunday", "monday", "tuesday", "wednesday", "thursday", "friday"), "day"),
    **{"saturday": "day", "weekend": "week", "weekends": "week", "overnight": "night"},
    **{"quarter": "year", "quarterly": "year", "tonight": "night"},
}


@dataclass
class Quantity:
    value: str
    unit: str  # "day", "USD", "%", or "" when it counts something else
    start: int  # in the tokens
    end: int
    said: bool = True  # with a number, or "two" in the noun; not "a day"
    limit: str = ""  # "most", "least", "over", "under", or "soft" ("within")
    each: bool = False  # "monthly"


@dataclass
class Reading:
    quantities: list[Quantity] = field(default_factory=list)
    times: set[str] = field(default_factory=set)  # lengths of time it speaks of
    may: set[str] = field(default_factory=set)  # and those the other language may not name
    single: set[str] = field(default_factory=set)  # said as one: "a day", "يوم"
    each: set[str] = field(default_factory=set)  # how often: "monthly", "شهريًا"
    often: set[str] = field(default_factory=set)  # and what can say it too: "a month"
    events: list[str] = field(default_factory=list)  # "before" and "after", in order
    near: set[str] = field(default_factory=set)  # words that can stand for one of them
    places: set[int] = field(default_factory=set)  # "the fifth"
    denied: int = 0  # negations that are no part of a limit
    plainly: int = 0  # of these, "not" and the like
    partly: int = 0  # "unpaid", "inactive": they can stand for one
    only: int = 0  # "only" stands for "not ... except", and "free" for "without"
    free: int = 0
    either: bool = False  # "or", "nor": one negation for several things


# -- limits ----------------------------------------------------------------------------------

_NEGATORS_AR = re.compile(
    r"[وفب]?(?:لا|لم|لن|ليس\w*|غير|دون|بدون|بلا|عدم|الا|يمنع|تمنع|يحظر|تحظر|ممنوع\w*|محظور\w*"
    r"|معفي\w*)"
)
_NOT_DENIED = frozenset({"بد", "يزال", "تزال", "زال", "زالت", "سيما", "شك"})  # "لا بد": must
_NEGATORS = re.compile(
    r"not|no|never|cannot|without|neither|nor|none|nobody|unless|except|prohibit\w*|forbid\w*"
    r"|forbidden|\w+n['\u2019]t"
)
_PLAIN_NOT = re.compile(r"not|no|never|cannot|prohibited|forbidden|\w+n['\u2019]t")
_PARTLY = re.compile(
    r"un(?!it|iv|iq|if|ion|der|til|less)[a-z]{3,}|non[a-z]*|in(?:valid|eligib|activ|complet)\w*"
    r"|exempt\w*|lack\w*|absen\w+"
)

_LIMITS_AR = re.compile(
    r"(?<!\w)(?:(?P<under>[وفبلك]?اقل من|[يت]قل(?: \S+){0,4} عن|قلت?(?: \S+){0,4} عن"
    r"|ادني من|اقصر من"
    r"|دون(?= ?$))"
    r"|(?P<over>[وفبلك]?اكثر من|(?:[يت]زيد|زادت?|زياده)(?: \S+){0,4} (?:عن|علي)"
    r"|[يتا]?تجاوز\w*|[يت]تعدي"
    r"|[يت]?فوق|اطول من|اعلي من)"
    r"|(?P<most>[بك]?(?:ال)?اقصي|اقصا(?:ه|ها)|علي الاكثر|(?:ال)?سقف\w*|حتي(?= ?$))"
    r"|(?P<least>(?:ال)?ادني|علي الاقل)"
    r"|(?P<soft>خلال|غضون|ضمن|حتي|لغايه|مهله))(?!\w)"
)
_AFTER_AR = re.compile(
    r"(?<!\w)(?:(?P<most>علي الاكثر|[بك]حد اقصي|(?:هو|هي) (?:ال)?حد (?:ال)?اقصي|علي اقصي تقدير"
    r"|فاقل|او اقل|واقل|فما دون|او دون)"
    r"|(?P<least>علي الاقل|[بك]حد ادني|(?:هو|هي) (?:ال)?حد (?:ال)?ادني|فاكثر|او اكثر|واكثر"
    r"|(?:فما|وما|او) فوق\w*))(?!\w)"
)
_LIMITS = re.compile(
    r"(?<!\w)(?:(?P<over>(?:more|longer|greater|higher|later|further) than|over(?! the)|above"
    r"|exceed\w*|beyond|in excess of|surpass\w*)"
    r"|(?P<under>(?:less|fewer|shorter|lower|earlier|sooner) than|under|below)"
    r"|(?P<most>max(?:imum)?|at (?:the )?most|up to|ceiling|cap(?:ped)?|upper|highest|longest)"
    r"|(?P<least>min(?:imum)?|at (?:the )?least|lowest|shortest)"
    r"|(?P<soft>within|by|until|limit\w*))(?!\w)"
)
_AFTER = re.compile(
    r"(?<!\w)(?:(?P<most>at (?:the )?most|max(?:imum)?|or (?:less|fewer|shorter|under)|tops)"
    r"|(?P<least>at (?:the )?least|min(?:imum)?|(?:or|and) (?:more|longer|above|over|up))"
    r"|(?P<over>(?:is|are|was|were) exceeded))(?!\w)"
)
_OPPOSITE = {"over": "most", "under": "least"}
_CLAUSE = frozenset(".;!?؛؟\n")
_TURN = re.compile(r"[,،:]|and|but|while|و.+")  # after it, a limit belongs to what follows

# -- before and after --------------------------------------------------------------------------

_BEFORE_WORDS = frozenset({"before", "prior", "beforehand", "ahead", "preceding"})
_BEFORE_NEAR = frozenset({"by", "until", "earlier", "previous", "previously", "till"})
_AFTER_WORDS = frozenset({"after", "afterwards"})
_AFTER_NEAR = frozenset(
    [
        "following",
        "from",
        "since",
        "upon",
        "once",
        "later",
        "then",
        "thereafter",
        "subsequent",
        "subsequently",
        "post",
        "when",
    ]
)
_BEFORE_AR = re.compile(r"[وف]?(?:مسبق\w*|سابق\w*|سلفا|مقدما|حتي|[يت]سبق|قبل\w*|اقصا\w*)")
_AFTER_NEAR_AR = re.compile(
    r"[وف]?(?:من|منذ|اثر|فور|عند|حال|لدي|اعتبارا|ابتداء|بدءا|[يت]لي|(?:ال)?تالي\w*|بعد\w*|عقب)"
)

_PLACES_AR = {
    **{"ثالث": 3, "رابع": 4, "خامس": 5, "سادس": 6, "سابع": 7, "ثامن": 8, "تاسع": 9, "عاشر": 10}
}
_PLACE_AR = re.compile(rf"[وفبل]?(?:ال|ل)?({'|'.join(_PLACES_AR)})ه?")
_PLACES = {
    **{"third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9},
    **{"tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14},
    **{"fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19},
}
_FIRST = frozenset({"first", "second", "third", "fourth", "last", "final", "1st", "2nd"})
_FIRST_AR = re.compile(r"(?:ال)?(?:اول|اولي|ثاني|ثانيه|ثالث|رابع|اخير)")


class _Sentence:
    def __init__(self, text: str, arabic: bool) -> None:
        self.words = [re.sub(r"['\u2019]s$", "", w) for w in _TOKEN.findall(plain(text))]
        self.arabic = arabic
        self.out = Reading()
        self.taken: set[int] = set()  # words that belong to a quantity
        self._numbers()
        self._times()
        self._order_and_denials()
        self.out.quantities.sort(key=lambda q: q.start)

    def at(self, i: int) -> str:
        return self.words[i] if 0 <= i < len(self.words) else ""

    def unit(self, i: int) -> tuple[str, str, bool] | None:
        """(length of time, "one", "two", "many" or "each", with an article) at a word."""

        if not self.arabic:
            found = _ENGLISH_UNITS.get(self.at(i))
            if found is None:
                return None
            unit, form = found
            if unit == "day" and form != "each":
                before = next((w for w in reversed(self.words[max(0, i - 3) : i]) if w != "-"), "")
                of_work = self.at(i + 1) == "of" and "work" in self.words[i + 2 : i + 4]
                unit = "workday" if before in _WORK or of_work else unit
            return unit, form, False
        m = _ARABIC_WORD.match(self.at(i))
        if m is None:
            return None
        unit, form = _ARABIC_UNITS[m["noun"]]
        if unit == "day" and form != "each" and self.at(i + 1) in _WORK_AR:
            unit = "workday"
        return unit, form, m["the"] is not None

    def money(self, i: int) -> str:
        word = self.at(i)
        code = next((c for pattern, c in _MONEY if pattern.fullmatch(word)), "") if word else ""
        near = (self.at(i + 1), self.at(i - 1))
        return "GBP" if code == "EGP" and {"sterling", "استرليني", "british"} & {*near} else code

    def add(self, value: str, unit: str, start: int, end: int, said: bool = True) -> Quantity:
        quantity = Quantity(value, unit, start, end, said)
        self.out.quantities.append(quantity)
        self.taken |= set(range(start, end))
        return quantity

    # -- numbers and their units --

    def _numbers(self) -> None:
        words = self.words
        read = language.arabic_numbers if self.arabic else language.english_numbers
        spans = [(i, i + 1, w) for i, w in enumerate(words) if re.fullmatch(r"\d+(?:\.\d+)?", w)]
        spans += [(i, i + size, str(value)) for i, size, value in read(words)]
        if self.arabic:
            spans += [
                (i, i + 1, "2")
                for i, w in enumerate(words)
                if ((u := self.unit(i)) and u[1] == "two") or language.is_dual(w)
            ]
        spans = sorted({(a, b, numeric.normalize_number(v)) for a, b, v in spans})
        merged: list[tuple[int, int, str]] = []
        for a, b, value in spans:
            if merged:
                first, last, before = merged[-1]
                gloss = self.at(last) == "(" and a == last + 1 and self.at(b) == ")"
                double = value == before == "2" and a == last  # "يومين اثنين"
                if value == before and (gloss or double):
                    merged[-1] = (first, b + 1 if gloss else b, value)
                    continue
                if a < last:
                    continue
            merged.append((a, b, value))
        units = [self._unit_of(a, b) for a, b, _ in merged]
        for n in reversed(range(len(merged) - 1)):  # "3 to 5 days", "بين 3 و5 أيام"
            between = words[merged[n][1] : merged[n + 1][0]]
            joined = len(between) <= 2 and all(w in _JOINING for w in between)
            if not units[n][0] and (joined or merged[n + 1][0] == merged[n][1]):
                units[n] = (units[n + 1][0], merged[n][1])
        for (a, _b, value), (unit, end) in zip(merged, units, strict=True):
            self.add(value, unit, a, end)
        self._parts()

    def _unit_of(self, start: int, end: int) -> tuple[str, int]:
        """The unit of a number, and where the two end."""

        own = self.unit(start) if self.arabic else None
        if own and own[1] == "two":
            return own[0], end
        if code := self.money(start):  # "دولارين"
            return code, end
        i = end
        if self.arabic and re.match("[وف](?:ال)?ساع", self.at(i)):
            return "", end  # "الساعة 9 والساعة 12"
        while not self.arabic and i < end + 4 and self.at(i) in _BETWEEN:
            i += 1
        if code := self.money(i):
            return code, i + 1
        if (unit := self.unit(i)) and unit[1] != "each":
            return unit[0], i + 1
        if self.arabic and self.at(i) == "ثانيه":
            return "second", i + 1
        if code := self.money(start - 1):
            return code, end
        # "الأيام الخمسة", "Trial period (days): 5", "يوم واحد"
        i, marked = start - 1, False
        while self.at(i) in (")", ":", "=", "ال") or (self.arabic and self.at(i) in _WORK_AR):
            marked = marked or self.at(i) in (":", "=")
            i -= 1
        if unit := self.unit(i):
            one = self.arabic and unit[1] == "one" and not unit[2]
            alone = re.sub("^ال", "", self.at(start)) in ("واحد", "واحده")
            if (marked and unit[1] != "each") or (unit[1] == "many" and unit[2]) or (one and alone):
                self.taken.add(i)
                return unit[0], end
        return "", end

    def _parts(self) -> None:
        """Half a day, a day and a half, a quarter of an hour."""

        for i, word in enumerate(self.words):
            bare = re.sub("^[وفبل](?=نصف|ربع|النصف)|^لل(?=نصف)", "", word) if self.arabic else word
            if self.arabic and bare in ("نصف", "النصف", "ربع"):
                after = self.unit(i + 1)
                if after and after[1] in ("one", "each") and i + 1 not in self.taken:
                    self.add("0.5" if bare == "نصف" else "0.25", after[0], i, i + 2)
                    self.out.may.add(after[0])
                elif bare != "ربع" and not _FIRST_AR.fullmatch(self.at(i + 1)):
                    before = self.unit(i - 1) if word == "ونصف" else None
                    self.add("0.5", before[0] if before else "", i, i + 1)
            elif word in ("half", "semi", "semiannual", "semiannually", "quarter", "quarterly"):
                if self.at(i - 1) in _FIRST or self.at(i + 1) in _FIRST:
                    continue  # the first half, the third quarter
                j = i + 1
                while self.at(j) in ("a", "an", "of", "-", "the"):
                    j += 1
                after = self.unit(j)
                if word.startswith("quarter"):
                    if after and after[1] == "one":
                        self.add("0.25", after[0], i, j + 1)
                    elif word == "quarterly" or self.at(i - 1) in (
                        "a",
                        "one",
                        "every",
                        "each",
                        "per",
                    ):
                        self.add("0.25", "year", i, i + 1)
                elif word.startswith("semiannual"):
                    self.add("0.5", "year", i, i + 1)
                elif after:
                    self.add("0.5", after[0], i, j + 1)
                    self.out.may.add(after[0])
                else:
                    k = i - 2 if self.at(i - 1) in ("a", "one") else i - 1
                    before = self.unit(k - 1) if self.at(k) == "and" else None
                    self.add("0.5", before[0] if before else "", i, i + 1)

    # -- lengths of time without a number --

    def _times(self) -> None:
        out = self.out
        for i, word in enumerate(self.words):
            if word in _MAY:
                out.may.add(_MAY[word])
            if i in self.taken or (unit := self.unit(i)) is None:
                continue
            name, form, the = unit
            day_and_night = self.at(i - 2) == "hours" and self.at(i - 3) == "24"
            if day_and_night or (self.arabic and self._named_elsewhere(i, name, form, the)):
                out.may |= {name, "day"} if name == "workday" else {name}
                continue
            out.times.add(name)
            if form in ("one", "each"):
                out.single.add(name)
                quantity = self.add("1", name, i, i + 1, said=False)
                quantity.each = form == "each"
                if quantity.each:
                    out.each.add(name)
                if quantity.each or not self.arabic or the or self.at(i - 1) in _EVERY:
                    out.often.add(name)
        for quantity in out.quantities:
            if quantity.unit in _LENGTHS and quantity.value not in ("0.5", "0.25"):
                out.times.add(quantity.unit)
                if quantity.value == "1":
                    out.single.add(quantity.unit)
        self._limits()

    def _named_elsewhere(self, i: int, unit: str, form: str, the: bool) -> bool:
        """ "يوم الأحد" is Sunday, "سنة 2026" is 2026 and "المدير العام" the general manager:
        English says these without the length of time."""

        after, before = self.at(i + 1), self.at(i - 1)
        if after in _DATED or after in _HOLIDAYS or re.fullmatch(r"(?:19|20)\d\d", after):
            return True
        if form == "one" and unit in ("month", "hour") and re.fullmatch(r"\d+", after):
            return True  # شهر 5, الساعة 5
        if unit == "year" and after == "الماليه":
            return True
        if self.at(i).endswith("عام"):
            counted = re.fullmatch(
                r"[وفبل]?(?:مده|كل|خلال|قبل|بعد|طوال|لكل|لمده|نهايه|بدايه)", before
            )
            return counted is None
        return the and form == "one" and unit in ("day", "hour")  # اليوم, الساعة

    # -- limits --

    def _limits(self) -> None:
        quantities = sorted(self.out.quantities, key=lambda q: q.start)
        self.consumed: set[int] = set()
        edge = 0  # where the words about the next quantity start
        for n, quantity in enumerate(quantities):
            if quantity.each:
                continue
            start = max(edge, quantity.start - 4) if not quantity.said else edge
            stops = [i for i in range(start, quantity.start) if self.words[i] in _CLAUSE]
            start = stops[-1] + 1 if stops else start
            found = self._limit_before(start, quantity.start)
            if not found:
                later = next((q.start for q in quantities[n + 1 :] if q.said), len(self.words))
                found = self._limit_after(quantity.end, later)
            quantity.limit = found
            if quantity.said or found:
                edge = quantity.end

    def _limit_before(self, start: int, end: int) -> str:
        text = " ".join(self.words[start:end])
        found = list((_LIMITS_AR if self.arabic else _LIMITS).finditer(text))
        strong = [m for m in found if m.lastgroup != "soft"] or found
        if not strong:
            return ""
        m, limit = strong[-1], strong[-1].lastgroup or ""
        if limit in _OPPOSITE:
            at = start + text[: m.start()].count(" ")
            pattern = _NEGATORS_AR if self.arabic else _NEGATORS
            denied = [i for i in range(start, at) if pattern.fullmatch(self.words[i])]
            if denied:
                self.consumed.add(denied[-1])
                return _OPPOSITE[limit]
            if self.arabic and m.group(0) == "دون":
                self.consumed.add(at)
        return limit

    def _limit_after(self, start: int, later: int) -> str:
        end = start
        while end < later and self.words[end] not in _CLAUSE:
            turn = _TURN.fullmatch(self.words[end])
            ahead = " ".join(self.words[end : end + 3])
            if turn and not (_AFTER_AR if self.arabic else _AFTER).match(ahead):
                break
            end += 1
        if end == later < len(self.words):
            end = min(end, start + 3)  # further on, it is about the next quantity
        m = (_AFTER_AR if self.arabic else _AFTER).search(" ".join(self.words[start:end]))
        return (m.lastgroup or "") if m else ""

    # -- the order of events, places and denials --

    def _order_and_denials(self) -> None:
        out, words = self.out, self.words
        for i, word in enumerate(words):
            before, after = self.at(i - 1), self.at(i + 1)
            if self.arabic:
                bare = re.sub("^[وف](?=قبل|بعد)", "", word)
                if bare in ("قبل", "قبيل") and before != "من":
                    out.events.append("before")
                elif (
                    (bare == "بعد" and before not in ("عن", "فيما") and after != "ذلك")
                    or bare == "عقب"
                ) and (after and after not in _CLAUSE):  # "لم يصل بعد": not yet
                    out.events.append("after")
                if _BEFORE_AR.fullmatch(word):
                    out.near.add("before")
                if _AFTER_NEAR_AR.fullmatch(word):
                    out.near.add("after")
                if (m := _PLACE_AR.fullmatch(word)) and not re.fullmatch("(?:ال)?ربع", before):
                    out.places.add(_PLACES_AR[m[1]] + (10 if after in ("عشر", "عشره") else 0))
                if word in ("او", "ولا", "ام"):
                    out.either = True
                if _NEGATORS_AR.fullmatch(word) and i not in self.consumed:
                    if after in _NOT_DENIED:
                        continue
                    out.denied += word not in ("الا", "والا") or not out.denied  # "لا ... إلا"
                    out.plainly = out.denied
                    out.only += re.fullmatch("[وف]?(?:الا|غير)", word) is not None
                    out.free += re.fullmatch("[وف]?(?:دون|بدون|بلا|معفي\\w*)", word) is not None
                continue
            if word in _BEFORE_WORDS or (word == "advance" and before == "in"):
                out.events.append("before")
            elif word in _AFTER_WORDS:
                out.events.append("after")
            if word in _BEFORE_NEAR:
                out.near.add("before")
            if word in _AFTER_NEAR:
                out.near.add("after")
            place = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", word)
            number = int(place[1]) if place else _PLACES.get(word, 0)
            if number > 2 and after != "quarter" and not (before in ("one", "a") and after == "of"):
                out.places.add(number)
            if word in ("or", "nor", "neither"):
                out.either = True
            if i in self.consumed:
                continue
            if _NEGATORS.fullmatch(word):
                out.denied += 1
                out.plainly += _PLAIN_NOT.fullmatch(word) is not None
            elif _PARTLY.fullmatch(word):
                out.partly += 1
            out.only += word == "only"
            out.free += word == "free"


_LENGTHS = frozenset({unit for unit, _ in _ENGLISH_UNITS.values()})
_JOINING = frozenset(
    ["to", "-", "‐", "‑", "–", "—", "or", "and", "a", "/", "الي", "او", "و", "حتي"]
)


def read(text: str, *, arabic: bool) -> Reading:
    return _Sentence(text, arabic).out


# -- comparing -------------------------------------------------------------------------------


def _agree(first: str, second: str) -> bool:
    return first == second or {first, second} in ({"most", "soft"}, {"soft", ""})


def _out_of_order(a: Sequence[object], b: Sequence[object]) -> bool:
    """Whether what both say stands in another order. A quantity may be repeated in one."""

    if list(a) == list(b):
        return False
    kept_a, kept_b = [x for x in a if x in b], [x for x in b if x in a]
    return kept_a != kept_b and list(dict.fromkeys(kept_a)) != list(dict.fromkeys(kept_b))


def changed(arabic: str, english: str) -> str | None:
    """What the English does not keep of the Arabic, or None."""

    source, target = read(arabic, arabic=True), read(english, arabic=False)
    if problem := _denial(source, target):
        return problem
    ours = [q for q in source.quantities if q.said]
    theirs = [q for q in target.quantities if q.said]
    a, b = ([(q.value, q.unit) for q in side] for side in (ours, theirs))
    if ({x for x in a if x[0] != "1"}) != ({x for x in b if x[0] != "1"}):
        return "units_changed" if {v for v, _ in a} == {v for v, _ in b} else "numbers_changed"
    for one, other in ((a, target), (b, source)):
        if any(value == "1" and unit in _LENGTHS - other.single for value, unit in one):
            return "units_changed"
    if source.times - target.times - target.may or target.times - source.times - source.may:
        return "units_changed"
    # "Annually, a month before" is not "monthly, a year before".
    if source.each - target.often - target.may or target.each - source.often - source.may:
        return "units_changed"
    if source.places != target.places:
        return "numbers_changed"
    bare = [
        [q.unit for q in side.quantities if not q.said and not q.each] for side in (source, target)
    ]
    numbered = [[x for x in side if x != ("1", "")] for side in (a, b)]
    if _out_of_order(*numbered) or _out_of_order(*bare):
        return "order_changed"
    if not _same_limits(source, target):
        return "limit_changed"
    return "order_changed" if _events_changed(source, target) else None


def _denial(source: Reading, target: Reading) -> str | None:
    said = target.denied + target.partly
    said += min(source.only, target.only) + min(source.free, target.free)
    if (source.denied and not said) or target.plainly > source.denied:
        return "negation_changed"
    if source.denied > 1 and said < source.denied and not target.either:
        return "negation_changed"
    return None


def _same_limits(source: Reading, target: Reading) -> bool:
    for key in {(q.value, q.unit) for q in source.quantities if not q.each}:
        ours, theirs = (
            [q for q in side.quantities if (q.value, q.unit) == key and not q.each]
            for side in (source, target)
        )
        strict = any(q.said for q in ours) and any(q.said for q in theirs)
        if len(ours) == len(theirs):
            pairs = [(x.limit, y.limit) for x, y in zip(ours, theirs, strict=True)]
        else:  # said once in one language and again in the other
            pairs = [(x.limit, y.limit) for x in ours for y in theirs]
            if any(_agree(*pair) for pair in pairs) or not theirs:
                continue
        for pair in pairs:
            if not _agree(*pair) and (strict or "" not in pair):
                return False
    return True


def _events_changed(source: Reading, target: Reading) -> bool:
    ours, theirs = source.events, target.events
    if "before" in ours and "before" not in theirs and "before" not in target.near:
        return True
    if "after" in ours and "after" not in theirs and "after" not in target.near:
        return True
    if "before" in theirs and "before" not in source.near:
        return True
    if "after" in theirs and "after" not in source.near:
        return True
    return len({*ours}) == 2 and len({*theirs}) == 2 and _out_of_order(ours, theirs)


def replaced(first: Reading, second: Reading) -> bool:
    """Whether a length of time became another one: each side speaks of one that the other
    does not know, or the same number of them has another unit."""

    def day(units: set[str]) -> set[str]:
        return {"day" if u == "workday" else u for u in units}

    a, b = day(first.times), day(second.times)
    if a - b - second.may and b - a - first.may:
        return True

    def of(side: Reading, value: str) -> set[str]:
        return day({q.unit for q in side.quantities if q.value == value and q.unit in _LENGTHS})

    values = {q.value for q in first.quantities if q.said and q.value != "1"}
    return any((x := of(first, v)) and (y := of(second, v)) and not x & y for v in values)


def differs(quote: str, claim: str) -> bool:
    """``replaced`` for two English sentences: the translation of a quote, and a claim."""

    return bool(quote) and replaced(read(quote, arabic=False), read(claim, arabic=False))
