"""Words of questions and passages in English and Arabic, matched without a model.

An English word cannot be found in an Arabic passage, so a passage is compared with the
question in its own language: with the employee's own words when they asked in Arabic, and
with the English question otherwise. Only the meaning of a passage (its search vector) can
relate it to a question in the other language."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.documents.numeric import AR_NUM_TRANS


def _words(listed: str) -> frozenset[str]:
    return frozenset(listed.split())


STOPWORDS = _words(
    "a an and are as at be by can did do does for from has have how i in is it its many much of"
    " on or our per should the their there this to was we were what when where which who why"
    " will with you your according"
)
_TERM = re.compile(r"\w+", re.UNICODE)
_ARABIC = re.compile("[\u0621-\u064a\u0671-\u06d3]")
_LATIN = re.compile(r"[A-Za-z]")


def stem(term: str) -> str:
    """Very light suffix folding so 'passwords'/'password' and 'invoices'/'invoice'
    match. Deterministic and language-agnostic enough for the development gate."""

    if len(term) > 5 and term.endswith("ies"):
        return term[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if len(term) > len(suffix) + 3 and term.endswith(suffix):
            return term[: -len(suffix)]
    return term


def significant_terms(text_: str) -> set[str]:
    """Question/passage terms for the development relevance gate (no model): a
    candidate passage must share at least one significant term with the question."""

    return {
        stem(t.lower())
        for t in _TERM.findall(text_)
        if (len(t) > 2 or t.upper() == "HR") and t.lower() not in STOPWORDS
    }


# "UAE (الإمارات)": the same name again, after the English one.
_GLOSS = re.compile(r"(?<=[A-Za-z])[ ]?\([^()A-Za-z\d]*\)")


def is_arabic(text_: str) -> bool:
    """Mostly Arabic letters. An English text with a name in Arabic is not, nor is a table
    row whose English label has its Arabic one in brackets."""

    text_ = _GLOSS.sub(" ", text_)
    return len(_ARABIC.findall(text_)) > len(_LATIN.findall(text_))


def has_arabic(text_: str) -> bool:
    return bool(_ARABIC.search(text_))


# One spelling for the alef, yeh and teh variants, digits as 0-9, and neither vowel marks nor
# tatweel. The same table folds the stored text in PostgreSQL (``translate`` drops what has
# no partner).
FOLD_TO = "0123456789" + "ااااي" + "ه"  # noqa: RUF001
FOLD_FROM = "٠١٢٣٤٥٦٧٨٩" + "أإآٱىة" + "ـ" + "".join(map(chr, [*range(0x64B, 0x653), 0x670]))
_FOLD = str.maketrans(FOLD_FROM[: len(FOLD_TO)], FOLD_TO, FOLD_FROM[len(FOLD_TO) :])


_MARKS = frozenset(map(ord, "\u066a\u066b\u066c\u2212"))
_DIGITS = {code: to for code, to in AR_NUM_TRANS.items() if code not in _MARKS}


def fold(text_: str, *, marks: bool = True) -> str:
    """Lower case, digits as 0-9, and one spelling of each Arabic word. With ``marks`` the
    Arabic percent, decimal and thousands marks become "%", "." and "," as well."""

    return text_.lower().translate(AR_NUM_TRANS if marks else _DIGITS).translate(_FOLD)


# Function words and question words, folded.
_ARABIC_STOPWORDS = _words(
    fold(
        "في من على عن إلى الى ما ماذا متى أين كيف كم هل هو هي هم هذا هذه ذلك تلك التي الذي"
        " الذين أو أم ثم لا لم لن إن أن كان كانت يكون تكون يجب ينبغي يمكن مع كل أي بعد قبل"
        " خلال عند بين حتى منذ لدى لدينا لنا نحن أنا به بها له لها فيه فيها عليه عليها منه"
        " منها إذا حيث غير بعض جميع قد تم يتم هناك هنا أيضا الآن فضلك"
    )
)
_ARTICLE = re.compile("^[وف]?(?:بال|كال|لل|ال)")
_ARABIC_SUFFIX = re.compile("(?:ها|هم|ات|ان|ون|ين|يه|ه|ي)$")  # noqa: RUF001


def folded(text_: str) -> tuple[str, list[int]]:
    """``fold`` of the text, and for each character of it the place it came from."""

    kept = [(c, i) for i, char in enumerate(text_) for c in fold(char)]
    return "".join(c for c, _ in kept), [i for _, i in kept]


def _arabic_forms(word: str) -> frozenset[str]:
    """The stems a folded Arabic word may have. A single first letter can be a joined
    preposition ("لشراء") or belong to the word, so both are kept."""

    bare = _ARTICLE.sub("", word)
    bare = bare if len(bare) >= 2 else word
    forms = {bare}
    if bare == word and len(word) > 4 and word[0] in "وفبلك":
        forms.add(word[1:])
    return frozenset(
        cut if len(cut := _ARABIC_SUFFIX.sub("", form)) >= 3 else form for form in forms
    )


def forms(word: str) -> frozenset[str]:
    """The stems a folded Arabic word may have, also of a question word or a preposition."""

    return _arabic_forms(word)


def arabic_words(text_: str) -> list[frozenset[str]]:
    """The content words of an Arabic text in order, each as its possible stems."""

    return [
        _arabic_forms(w)
        for w in _TERM.findall(fold(text_))
        if _ARABIC.match(w) and len(w) > 2 and w not in _ARABIC_STOPWORDS
    ]


def shares_arabic(question: str, passage: str) -> bool:
    """Whether both have a content word in common."""

    said = {form for word in arabic_words(passage) for form in word}
    return any(word & said for word in arabic_words(question))


@dataclass(frozen=True, slots=True)
class Term:
    """One word or phrase of a question, as a PostgreSQL pattern over folded text."""

    text: str
    pattern: str
    contains: str  # a plain part of every match, for a cheap first test
    phrase: bool = False

    @property
    def expression(self) -> re.Pattern[str]:
        """The same pattern for Python."""

        return re.compile(self.pattern.replace(r"\m", r"\b").replace(r"\M", r"\b"))


def _english_term(word: str) -> Term:
    base = stem(word)
    if base.endswith("y") and word.endswith("ies"):
        return Term(word, rf"\m{base[:-1]}(y|ies)\M", base[:-1])
    # A stem cut from a longer word may have lost its last vowel ("invoices" -> "invoic").
    return Term(word, rf"\m{base}{'e?' if base != word else ''}(s|es|d|ed|ing)?\M", base)


def _arabic_term(word: str) -> Term:
    forms = sorted(_arabic_forms(word), key=len)
    pattern = rf"\m[وفبلك]?(ال|ل)?({'|'.join(forms)})[ء-ي]{{0,3}}\M"
    return Term(word, pattern, forms[0])


def search_terms(question: str, original: str | None = None) -> tuple[Term, ...]:
    """The words and two-word phrases to look for: of the English question, and of the
    employee's own words when they asked in Arabic."""

    found: dict[str, Term] = {}
    for text_ in filter(None, (question, original)):
        previous: tuple[str, int] | None = None
        for match in _TERM.finditer(fold(text_)):
            word = match.group(0)
            if _ARABIC.match(word):
                kept = len(word) > 2 and word not in _ARABIC_STOPWORDS
                term = _arabic_term(word) if kept else None
            else:
                kept = (len(word) > 2 or word == "hr" or word.isdigit()) and word not in STOPWORDS
                term = _english_term(word) if kept else None
            if term is None:
                previous = None
                continue
            if len(word) > 2 or word == "hr":  # "7" alone says nothing; "section 7" does
                found.setdefault(word, term)
            gap = fold(text_)[previous[1] : match.start()] if previous else ""
            if previous and gap in (" ", "-") and not _ARABIC.match(word):
                phrase = f"{previous[0]}{gap}{word}"
                spaced = rf"\m{previous[0]}[\s-]+{word}\M"
                found.setdefault(phrase, Term(phrase, spaced, word, phrase=True))
            previous = (word, match.end())
    return tuple(found.values())[:MAX_TERMS]


MAX_TERMS = 24

# -- numbers written as Arabic words ---------------------------------------------------------

_ONES = {
    **{"واحد": 1, "احد": 1, "احدي": 1},
    **{"اثنان": 2, "اثنين": 2, "اثنتان": 2, "اثنتين": 2, "اثنا": 2, "اثني": 2, "اثنتا": 2},
    **{"ثلاث": 3, "اربع": 4, "خمس": 5, "ست": 6, "سبع": 7, "ثمان": 8, "ثماني": 8, "تسع": 9},
}
_TENS = {
    **{"عشر": 20, "ثلاث": 30, "اربع": 40, "خمس": 50},
    **{"ست": 60, "سبع": 70, "ثمان": 80, "تسع": 90},
}
_FIXED = {
    **{"مائه": 100, "مئه": 100, "مائتان": 200, "مائتين": 200, "مئتان": 200, "مئتين": 200},
    **{"الف": 1000, "الفان": 2000, "الفين": 2000, "مليون": 1_000_000, "مليونان": 2_000_000},
}
_SCALES = {"الف": 1000, "الاف": 1000, "الفا": 1000, "مليون": 1_000_000, "ملايين": 1_000_000}
_HUNDREDS = re.compile("^(ثلاث|اربع|خمس|ست|سبع|ثمان|تسع)(?:مائه|مئه)$")
# A noun in the dual says "two" itself: two years, two days, for two weeks, twice. "موظفين" is
# far more often "employees" than two of them.
_DUAL = re.compile(
    "^[وف]?(?:بال|لل|ال|[بلك])?(?:(?:يوم|شهر|سنت|عام|اسبوع|ساعت|دقيقت|مرت|دفعت|نسخت|ليلت|دولار"
    "|ربع)(?:ان|ين)|موظفان)$"
)


_WEEKDAY_NUMBERS = frozenset({"الاحد", "الاثنين"})


def _tens(word: str) -> int | None:
    m = re.fullmatch(r"(\w+?)(?:ون|ين)", word)
    return _TENS.get(m.group(1)) if m else None


def _is_number(word: str) -> bool:
    bare = word.removesuffix("ه")  # noqa: RUF001
    known = word in _FIXED or bare in _ONES or bare == "عشر"
    return known or _tens(word) is not None or _HUNDREDS.match(word) is not None


def _number(words: list[str], i: int) -> tuple[int, int] | None:
    """The number written at ``words[i]`` and how many words it takes."""

    word = words[i]
    after = words[i + 1] if i + 1 < len(words) else ""
    if word.lstrip("وف") in _WEEKDAY_NUMBERS:
        return None  # Sunday and Monday, not "one" and "two"
    if word not in _FIXED:
        # "وخمسة", "بخمسة", "الخمسة", "والثلاثون"
        joined = word[1:] if word[:1] in "وفبلك" else word
        for bare in (joined, joined.removeprefix("ال"), joined.removeprefix("ل")):
            if _is_number(bare):
                word = bare
                break
    ones = _ONES.get(word) or _ONES.get(word.removesuffix("ه"))  # noqa: RUF001
    if ones and after.removesuffix("ه") == "عشر":  # noqa: RUF001
        return 10 + ones, 2
    if ones and after.startswith("و") and (tens := _tens(after[1:].removeprefix("ال"))):
        return tens + ones, 2
    if tens := _tens(word):
        return tens, 1
    if m := _HUNDREDS.match(word):
        return _ONES[m.group(1)] * 100, 1
    if word.removesuffix("ه") == "عشر":  # noqa: RUF001
        return 10, 1
    found = _FIXED.get(word) or _SCALES.get(word) or ones
    return (found, 1) if found else None


def arabic_numbers(words: list[str]) -> list[tuple[int, int, int]]:
    """The numbers that folded Arabic words write: (where, how many words, value)."""

    found: list[tuple[int, int, int]] = []
    i = 0
    while i < len(words):
        read = _number(words, i)
        if read is None:
            i += 1
            continue
        start = i
        value, size = read
        i += size
        if value < 1000 and i < len(words) and words[i] in _SCALES:
            value *= _SCALES[words[i]]
            i += 1
        while i < len(words) and words[i].startswith("و"):  # "مئتان وخمسون": 250
            unit = 1000 if value % 1000 == 0 else 100 if value % 100 == 0 else 0
            rest = _number(words, i)
            if rest is None or rest[0] >= unit:
                break
            value += rest[0]
            i += rest[1]
        found.append((start, i - start, value))
    return found


def is_dual(word: str) -> bool:
    """Whether a folded noun says "two" itself: "سنتان", "يومين", "مرتين"."""

    return _DUAL.match(word) is not None


def number_words(text_: str) -> set[str]:
    """Numbers an Arabic text writes as words: "خمسة" is 5, "خمسة وعشرون" is 25 and neither
    5 nor 20, "ثلاثة آلاف" is 3000, and "سنتان" (two years) has a 2."""

    words = _TERM.findall(fold(text_))
    found = arabic_numbers(words)
    used = {i for start, size, _ in found for i in range(start, start + size)}
    duals = {"2" for i, word in enumerate(words) if i not in used and is_dual(word)}
    return {str(value) for _, _, value in found} | duals


_ENGLISH_ONES = {
    **{"one": 1, "two": 2, "twice": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7},
    **{"eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13},
    **{"fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18},
    "nineteen": 19,
}
_ENGLISH_TENS = {
    **{"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50},
    **{"sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90},
}
_ENGLISH_SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000, "billion": 10**9}


def english_numbers(words: list[str]) -> list[tuple[int, int, int]]:
    """The numbers that lower-case English words write: (where, how many words, value). A
    hyphen between two of them may be a word of its own ("twenty - five")."""

    found: list[tuple[int, int, int]] = []
    i = 0
    while i < len(words):
        start = i
        value = _ENGLISH_ONES.get(words[i]) or _ENGLISH_TENS.get(words[i])
        after = i + 2 if words[i + 1 : i + 2] == ["-"] else i + 1
        if words[i] in _ENGLISH_TENS and 0 < _ENGLISH_ONES.get("".join(words[after:][:1]), 0) < 10:
            value = _ENGLISH_TENS[words[i]] + _ENGLISH_ONES[words[after]]
            i = after
        i += 1
        if value is None and words[i - 1] in _ENGLISH_SCALES:
            value, i = 1, i - 1
        while value is not None and i < len(words) and words[i] in _ENGLISH_SCALES:
            value *= _ENGLISH_SCALES[words[i]]
            i += 1
        if value is not None and value >= 100 and value % 100 == 0 and i < len(words):
            # "one hundred and twenty", as Arabic says "مائة وعشرون"
            rest = i + 1 if words[i] == "and" else i
            less = english_numbers(words[rest : rest + 3])
            if less and less[0][0] == 0 and less[0][2] < 100:
                value, i = value + less[0][2], rest + less[0][1]
        if value is not None:
            found.append((start, i - start, value))
    return found


def english_number_words(text_: str) -> set[str]:
    """Numbers an English text writes as words: "twenty-five" is 25, "three thousand" 3000."""

    return {str(value) for _, _, value in english_numbers(re.findall(r"[a-z]+", text_.lower()))}
