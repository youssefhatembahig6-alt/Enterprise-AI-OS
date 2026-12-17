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
    return tuple(_WORD.findall(value))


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
        if not tokens or (len(tokens) == 1 and len(tokens[0]) < 2):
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
    return Verdict(None)
