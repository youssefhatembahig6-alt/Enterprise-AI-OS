"""The public web search screen (consultant PR 6, revised after the Codex review).

A query leaves the company only if this screen finds nothing private in it, whatever the
employee approved. It fails closed: when the screen cannot read every name it needs, or
would have to cut a list short, the query is refused (``query_check_unavailable``).

Text is compared after normalization, so look-alike spellings do not slip through:

* Unicode NFKC (full-width digits and letters, ligatures), then case folding;
* zero-width and bidirectional control characters removed;
* common Cyrillic and Greek look-alikes mapped to Latin letters;
* Arabic: diacritics and tatweel removed; alef, yaa and taa marbuta forms unified;
  Arabic-Indic and Persian digits mapped to 0-9.

Private names are the tenant's own name and slug, every user's full name, email and
mailbox name, every customer name (``sales_customers``) and every linked Slack or
Atlassian account ID. Each is matched as a whole word or phrase at any length. A name
of six or more characters also matches with spaces removed ("Nile Tech"). A first name
on its own is not a private term; the full name is.

Private names written in Latin letters are also matched when a query writes them in
Arabic letters (D1, 18 Dec 2026: the Arabic spelling of "NileTech" passed while the
Latin one was refused). Both sides are reduced to a consonant skeleton: vowels and the
long-vowel letters (alef, waw, yaa) dropped; sound-alike letters merged (seen, sad,
thaa, zay, thal and zaa with s/z; taa and tah with t; kaf with k, Latin "ch" read as k
or sheen); Arabic proclitics removed in their fixed order (at most one conjunction
wa-/fa-, one preposition bi-/ka-/li-, and the article al-, also stacked: wa-bi-al-,
wa-lil-); doubled letters collapsed. A window of adjacent query words that contains
Arabic script and whose joined skeleton equals a name's skeleton is refused. Only
names with a skeleton of at least four consonants are matched this way, so short
names do not refuse ordinary Arabic words.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from sqlalchemy import Connection, text

# More rows than this in any name list means the screen cannot promise completeness.
MAX_NAMES = 200_000
MAX_PHRASE_WORDS = 8

_INVISIBLE = re.compile(r"[\u00ad\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_ARABIC_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
# Look-alike letters (Cyrillic, Greek), Arabic letter forms and digits, written as escapes.
_CONFUSABLES = str.maketrans(
    {
        "\u0430": "a",
        "\u0432": "b",
        "\u0435": "e",
        "\u0451": "e",
        "\u043a": "k",
        "\u043c": "m",
        "\u043d": "h",
        "\u043e": "o",
        "\u0440": "p",
        "\u0441": "c",
        "\u0442": "t",
        "\u0443": "y",
        "\u0445": "x",
        "\u0456": "i",
        "\u0457": "i",
        "\u0458": "j",
        "\u0455": "s",
        "\u0501": "d",
        "\u04bb": "h",
        "\u04cf": "l",
        "\u051b": "q",
        "\u051d": "w",
        "\u03b1": "a",
        "\u03b2": "b",
        "\u03b5": "e",
        "\u03b7": "n",
        "\u03b9": "i",
        "\u03ba": "k",
        "\u03bd": "v",
        "\u03bf": "o",
        "\u03c1": "p",
        "\u03c4": "t",
        "\u03c5": "u",
        "\u03c7": "x",
        "\u03b6": "z",
        "\u0623": "\u0627",
        "\u0625": "\u0627",
        "\u0622": "\u0627",
        "\u0671": "\u0627",
        "\u0649": "\u064a",
        "\u0629": "\u0647",
        "\u06a9": "\u0643",  # Persian kaf
        "\u06cc": "\u064a",  # Persian yeh
        "\u06be": "\u0647",  # heh doachashmee
        "\u06c0": "\u0647",  # heh with yeh above
        "\u0624": "\u0648",
        "\u0626": "\u064a",
        "\u066b": ".",
        "\u066c": ",",
        "\u060c": ",",
        **{chr(0x0660 + d): str(d) for d in range(10)},  # Arabic-Indic digits
        **{chr(0x06F0 + d): str(d) for d in range(10)},  # Persian digits
    }
)
_WORD = re.compile(r"\w+", re.UNICODE)


def normalize(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value)
    folded = _INVISIBLE.sub("", folded)
    folded = folded.casefold().translate(_CONFUSABLES)
    folded = _ARABIC_MARKS.sub("", folded)
    return " ".join(folded.split())


def words(value: str) -> tuple[str, ...]:
    return tuple(_WORD.findall(value.replace("_", " ")))


_MONEY_WORDS = (
    r"usd|eur|sar|egp|aed|gbp|kwd|qar|dollars?|euros?|pounds?|riyals?|dirhams?|"
    r"ريال|ريالات|جنيه|جنيهات|دولار|دولارات|درهم|يورو|ر\.س|ج\.م"
)
_SCALE_WORDS = r"k|m|mn|bn|b|million|millions|billion|thousand|مليون|ملايين|مليار|الف|الاف"
# Applied to the normalized text (lower case, ASCII digits, unified Arabic letters: so the
# Arabic words below are written in that form, e.g. "سريه" for "سرية").
UNSAFE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("link", re.compile(r"\b(?:https?|ftp)://|\bwww\.")),
    ("internal_host", re.compile(
        r"\b[\w-]+\.(?:local|internal|corp|lan|intranet|localhost|home|invalid|test)\b"
        r"|\blocalhost\b")),
    ("ip_address", re.compile(
        r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){3,7}\b"
        r"|(?:\b[0-9a-f]{1,4})?::(?:[0-9a-f]{1,4}\b)?")),
    ("identifier", re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")),
    ("long_number", re.compile(r"\d[\d,.\s]{4,}\d|\d{5,}")),
    ("money", re.compile(
        rf"(?:[$€£¥]|\b(?:{_MONEY_WORDS}))\s?\d|\d[\d.,]*\s?(?:[$€£¥]|(?:{_MONEY_WORDS})\b)")),
    ("amount", re.compile(rf"\d[\d.,]*\s?(?:{_SCALE_WORDS})\b")),
    ("secret", re.compile(
        r"\b(?:password|passwd|passcode|secret|token|bearer|api[_ -]?key|private key|"
        r"credentials?|كلمه السر|كلمه المرور|رمز الدخول)\b"
        r"|xox[abpr]-|tvly-|\bsk-[a-z0-9]|\bghp_|\bakia[0-9a-z]{4}")),
    ("issue_key", re.compile(r"\b[a-z][a-z0-9]{1,9}-\d+\b")),
    # Slack IDs (C0RIYADH001, U0FAKEMEM1) and Atlassian account IDs: letters with digits.
    ("account_id", re.compile(
        r"\b(?=[a-z0-9]*\d)[cuwgtbd][a-z0-9]{8,12}\b|\b[0-9a-f]{24}\b|\b\d{5,6}:[0-9a-f-]{8,}")),
    ("record_number", re.compile(
        r"\b(?:inv|rinv|bill|po|so|s)[/#-]\d{2,}|\b(?:inv|rinv|bill)\s?\d{2,}|\bs\d{4,}")),
    ("confidential", re.compile(
        r"\b(?:confidential|internal only|internal use|restricted|proprietary|"
        r"do not share|not for distribution|under nda|"
        r"سري|سريه|سري للغايه|للاستخدام الداخلي|داخلي فقط|مقيد|مقيده|لا تشارك)\b")),
)  # fmt: skip


@dataclass(frozen=True)
class Verdict:
    """``reason`` is None when the query may leave; otherwise why it may not."""

    reason: str | None
    detail: str | None = None


class ScreenIncomplete(Exception):
    """A name list could not be read whole: refuse rather than screen a part."""


def _phrases(names: list[str]) -> tuple[set[tuple[str, ...]], set[str]]:
    phrases: set[tuple[str, ...]] = set()
    squashed: set[str] = set()
    for raw in names:
        norm = normalize(raw)
        tokens = words(norm)
        if not tokens:
            continue
        phrases.add(tokens[:MAX_PHRASE_WORDS])
        joined = "".join(tokens)
        if len(joined) >= 6:
            squashed.add(joined)
    return phrases, squashed


def private_names(conn: Connection, tenant_slug: str, tenant_name: str) -> list[str]:
    """Every private name of the caller's tenant, read now under row-level security.
    Raises ScreenIncomplete if any list cannot be read whole."""

    names = [tenant_slug, tenant_name]
    queries = (
        "SELECT email AS a, display_name AS b FROM users",
        "SELECT name AS a, NULL AS b FROM sales_customers",
        "SELECT external_user_id AS a, NULL AS b FROM integration_identity_mappings",
        "SELECT external_identity AS a, external_account AS b FROM integration_connections",
    )
    for sql in queries:
        try:
            with conn.begin_nested():
                rows = conn.execute(text(f"{sql} LIMIT {MAX_NAMES + 1}")).all()
        except Exception as exc:
            raise ScreenIncomplete(sql.split(" FROM ")[1]) from exc
        if len(rows) > MAX_NAMES:
            raise ScreenIncomplete("too_many_names")
        for row in rows:
            for raw in (row.a, row.b):
                if not raw:
                    continue
                value = str(raw)
                names.append(value)
                if "@" in value:
                    names.append(value.split("@", 1)[0])  # the mailbox name
    return names


# -- Arabic renderings of Latin private names (D1) ----------------------------------------

SKELETON_MIN = 4
MAX_WINDOW_WORDS = 6
MAX_ALTERNATIVES = 64
# Arabic letters (after ``normalize``) to skeleton keys. Absent letters (alef, waw, yaa,
# hamza, ain) are vowels or have no Latin consonant and are dropped.
_AR_KEYS = {
    "\u0628": "b", "\u067e": "b", "\u062a": "t", "\u0637": "t", "\u062b": "s",
    "\u062c": "j", "\u062d": "h", "\u0647": "h", "\u062e": "x", "\u062f": "d",
    "\u0636": "d", "\u0630": "s", "\u0632": "s", "\u0633": "s", "\u0635": "s",
    "\u0638": "s", "\u0631": "r", "\u0634": "S", "\u0686": "S", "\u063a": "g",
    "\u06af": "g", "\u0641": "f", "\u06a4": "f", "\u0642": "q", "\u0643": "k",
    "\u0644": "l", "\u0645": "m", "\u0646": "n",
}  # fmt: skip
_AR_LETTER = re.compile(r"[\u0600-\u06ff]")
_SCRIPT_RUN = re.compile(r"[\u0600-\u06ff]+|[a-z]+")
# Proclitics written joined to the next word, in their fixed order: at most one
# conjunction (wa-, fa-), then at most one preposition (bi-, ka-, li-), then at most the
# article (al-). li- followed by al- is written lam-lam ("lil-"). Every combination of
# that order is a prefix (wa-bi-al-, fa-lil-, ka-al-, ...); nothing longer is stripped.
_AR_CONJUNCTIONS = ("", "\u0648", "\u0641")
_AR_PREPOSITIONS = ("", "\u0628", "\u0643", "\u0644")
_AR_ARTICLE = "\u0627\u0644"


def _arabic_prefixes() -> tuple[str, ...]:
    found: set[str] = set()
    for conj in _AR_CONJUNCTIONS:
        for prep in _AR_PREPOSITIONS:
            for art in ("", _AR_ARTICLE):
                if prep == "\u0644" and art:
                    found.add(conj + "\u0644\u0644")  # li- + al- = lil-
                else:
                    found.add(conj + prep + art)
    found.discard("")
    return tuple(sorted(found, key=len, reverse=True))


_AR_PREFIXES = _arabic_prefixes()
_AR_STEM_MIN = 2
# Arabic function words (normalized: alef/yaa unified). A Latin name rendered in Arabic
# never contains one as a separate word, so a window that does is not compared: this
# keeps "wa-bil-idafa ila" and similar phrases from matching a name by chance.
_AR_FUNCTION_WORDS = frozenset(
    {
        "\u0627\u0644\u064a",  # الي
        "\u0627\u0644\u0649",  # الى
        "\u0641\u064a",  # في
        "\u0645\u0646",  # من
        # علي is also the personal name Ali. Keep it in full-name comparisons.
        "\u0639\u0646",  # عن
        "\u0645\u0639",  # مع
        "\u0627\u0648",  # او
        "\u062b\u0645",  # ثم
        "\u0627\u0646",  # ان
        "\u0647\u0644",  # هل
        "\u0645\u0627",  # ما
        "\u0644\u0627",  # لا
        "\u0644\u0645",  # لم
        "\u0644\u0646",  # لن
        "\u0642\u062f",  # قد
        "\u0647\u0630\u0627",  # هذا
        "\u0647\u0630\u0647",  # هذه
        "\u0630\u0644\u0643",  # ذلك
        "\u062a\u0644\u0643",  # تلك
        "\u0627\u0644\u062a\u064a",  # التي
        "\u0627\u0644\u0630\u064a",  # الذي
        "\u0627\u0644\u0630\u064a\u0646",  # الذين
        "\u0643\u0644",  # كل
        "\u0628\u0639\u062f",  # بعد
        "\u0642\u0628\u0644",  # قبل
        "\u062d\u062a\u064a",  # حتي
        "\u0639\u0646\u062f",  # عند
        "\u0628\u064a\u0646",  # بين
        "\u062d\u0648\u0644",  # حول
        "\u0644\u062f\u064a",  # لدي
        "\u0644\u0643\u0646",  # لكن
        "\u0627\u0630\u0627",  # اذا
        "\u0643\u0645\u0627",  # كما
        "\u063a\u064a\u0631",  # غير
        "\u0645\u0646\u0630",  # منذ
        "\u062e\u0644\u0627\u0644",  # خلال
        "\u0646\u062d\u0648",  # نحو
        "\u0647\u0648",  # هو
        "\u0647\u064a",  # هي
        "\u0647\u0645",  # هم
        "\u0646\u062d\u0646",  # نحن
        "\u0627\u0646\u0627",  # انا
    }
)
# Latin spellings to the same keys, longest first; several keys where Arabic writers
# differ ("ch" as k or sh, "g" as g or j, "th" as t or s).
_LATIN_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("tion", ("Sn",)), ("sion", ("Sn",)), ("sch", ("S", "sk")), ("ch", ("S", "k")),
    ("sh", ("S",)), ("kh", ("x",)), ("gh", ("g",)), ("ph", ("f",)), ("th", ("t", "s")),
    ("ck", ("k",)), ("qu", ("k", "q")), ("c", ("k", "s")), ("q", ("q", "k")),
    ("x", ("ks",)), ("z", ("s",)), ("v", ("f",)), ("p", ("b",)), ("g", ("g", "j")),
    ("a", ("",)), ("e", ("",)), ("i", ("",)), ("o", ("",)), ("u", ("",)), ("y", ("",)),
    ("w", ("",)),
)  # fmt: skip
_DOUBLE = re.compile(r"(.)\1+")


def _product(parts: list[tuple[str, ...]]) -> set[str]:
    out = {""}
    for options in parts:
        out = {a + b for a in out for b in options}
        if len(out) > MAX_ALTERNATIVES:
            out = set(sorted(out)[:MAX_ALTERNATIVES])
    return out


def _latin_keys(run: str, *, optional_plural: bool = False) -> tuple[str, ...]:
    parts: list[tuple[str, ...]] = []
    i = 0
    while i < len(run):
        for spelling, keys in _LATIN_RULES:
            if run.startswith(spelling, i):
                parts.append(keys)
                i += len(spelling)
                break
        else:
            parts.append((run[i],))
            i += 1
    found = _product(parts)
    if optional_plural and run.endswith("s") and len(run) > 3:
        found |= {
            k[:-1] for k in found if k.endswith("s")
        }  # "solutions", "\u0633\u0648\u0644\u064a\u0648\u0634\u0646"
    return tuple(sorted(found))


def _arabic_keys(run: str) -> str:
    keys = "".join(_AR_KEYS.get(ch, "") for ch in run)
    return keys[:-1] if run.endswith("\u0647") else keys  # final taa marbuta


def _token_keys(token: str, *, optional_plural: bool = False) -> tuple[str, ...]:
    parts: list[tuple[str, ...]] = []
    for run in _SCRIPT_RUN.findall(token):
        if _AR_LETTER.match(run):
            parts.append((_arabic_keys(run),))
        else:
            parts.append(_latin_keys(run, optional_plural=optional_plural))
    return tuple(sorted(_product(parts))) if parts else ("",)


def _collapse(keys: set[str]) -> set[str]:
    return {_DOUBLE.sub(r"\1", k) for k in keys}


def _latin_name_skeletons(names: list[str]) -> set[str]:
    """Skeletons of every private name written only in Latin letters (whole name,
    words joined), long enough to be distinctive."""

    out: set[str] = set()
    for raw in names:
        tokens = words(normalize(raw))
        if not tokens or not all(t.isascii() and any(c.isalpha() for c in t) for t in tokens):
            continue
        parts = [_token_keys(t, optional_plural=True) for t in tokens[:MAX_PHRASE_WORDS]]
        out |= {k for k in _collapse(_product(parts)) if len(k) >= SKELETON_MIN}
    return out


def _first_word_forms(token: str) -> set[str]:
    forms = {token}
    for prefix in _AR_PREFIXES:
        if token.startswith(prefix) and len(token) - len(prefix) >= _AR_STEM_MIN:
            forms.add(token[len(prefix) :])
    return forms


def _arabic_rendering(tokens: tuple[str, ...], skeletons: set[str]) -> bool:
    if not skeletons:
        return False
    for start in range(len(tokens)):
        for size in range(1, MAX_WINDOW_WORDS + 1):
            window = tokens[start : start + size]
            if len(window) < size:
                break
            if not any(_AR_LETTER.search(t) for t in window):
                continue  # Latin-only windows: the exact screen above applies
            if any(t in _AR_FUNCTION_WORDS for t in window):
                continue  # skip unambiguous function words
            rest = [_token_keys(t) for t in window[1:]]
            for first in _first_word_forms(window[0]):
                found = _collapse(_product([_token_keys(first), *rest]))
                if found & skeletons:
                    return True
    return False


def screen(query: str, names: list[str]) -> Verdict:
    """Refuse a query that contains a private pattern or any private name."""

    norm = normalize(query)
    for label, pattern in UNSAFE_PATTERNS:
        if pattern.search(norm):
            return Verdict("query_unsafe", label)
    tokens = words(norm)
    phrases, squashed = _phrases(names)
    longest = max((len(p) for p in phrases), default=0)
    for size in range(1, min(longest, MAX_PHRASE_WORDS) + 1):
        for start in range(0, len(tokens) - size + 1):
            if tuple(tokens[start : start + size]) in phrases:
                return Verdict("query_unsafe", "private_name")
    joined = "".join(tokens)
    if any(name in joined for name in squashed):
        return Verdict("query_unsafe", "private_name")
    if _arabic_rendering(tokens, _latin_name_skeletons(names)):
        return Verdict("query_unsafe", "private_name")
    return Verdict(None)
