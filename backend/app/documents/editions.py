"""Which edition of a record stands, read from what the documents say of themselves.

Two documents with the same title apart from its version, status or language are editions
of one record. An edition is set aside only when the documents establish it: it says that
it is a draft or superseded, or it carries a lower version number than another edition
that is already in effect. Upload dates, relevance scores and file order never decide.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from app.documents.checked import Source

_VERSION = r"v(?:er(?:sion)?)?\.?\s*(\d+(?:\.\d+)*)|(?:revision|rev\.?|edition)\s*(\d+(?:\.\d+)*)"
_TITLE_VERSION = re.compile(rf"[\s,(\[_-]*\b(?:{_VERSION})\b[)\]]?", re.I)
_TITLE_STATUS = re.compile(
    r"[\s,(\[_-]*\b(final|draft|superseded|obsolete|archived|withdrawn|approved|current|revised|"
    r"restated|corrected|amended|updated|reissued)\b"
    r"[)\]]?",
    re.I,
)
_HEAD_VERSION = re.compile(rf"^[^\w\n]*(?:{_VERSION}|version\W+(\d+(?:\.\d+)*))", re.I)
_STATUS = re.compile(r"^[^\w\n]*status\W+(.{0,80})", re.I)
_SET_ASIDE = re.compile(r"\b(draft|superseded|obsolete|archived|withdrawn|replaced by)\b", re.I)
_SAYS_SET_ASIDE = re.compile(
    r"\b(?:this|the) (?:document|record|version|edition|report|page|policy|procedure) "
    r"(?:is|was|has been) (?:now )?(?:a |an )?(draft|superseded|obsolete|archived|withdrawn|"
    r"replaced)\b|^[^\w\n]*(superseded|replaced) by\b",
    re.I,
)
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DAY = (
    rf"(?:\d{{1,2}}\s+(?:{_MONTHS})\s+20\d\d|(?:{_MONTHS})\s+\d{{1,2}},?\s+20\d\d|20\d\d-\d\d-\d\d)"
)
# The document's own date, on its version, status or date line, or said of the document
# itself. "The new CFO starts, effective 2027-03-01" dates the appointment, not the page.
_EFFECTIVE = re.compile(
    rf"^[^\w\n]*(?:(?:version|status|effective|valid|in force|approved|date)\b.{{0,80}}?|"
    rf"this (?:document|record|version|policy|procedure|edition) .{{0,40}}?)??"
    rf"\b(?:effective|in force|valid)(?: (?:date|from|on|as of))?\W{{0,6}}({DAY})",
    re.I | re.M,
)
_HEAD_CHARS = 1200


def day(written: str) -> date | None:
    """A written date ("2026-10-01", "1 October 2026", "October 1, 2026")."""

    clean = " ".join(written.replace(",", " ").split())
    for form in ("%Y-%m-%d", "%d %B %Y", "%B %d %Y"):
        try:
            return datetime.strptime(clean, form).date()
        except ValueError:
            continue
    return None


@dataclass(frozen=True, slots=True)
class Edition:
    base: str  # the title without version, status and language
    version: tuple[int, ...] | None
    set_aside: bool  # says of itself that it is a draft, superseded, obsolete or withdrawn
    effective: date | None


def base_title(name: str) -> str:
    bare = _TITLE_STATUS.sub(" ", _TITLE_VERSION.sub(" ", re.sub(r"[_\s]+", " ", name)))
    return " ".join(re.sub(r"[^\w&/' -]+", " ", bare).split()).casefold().strip(" -")


def title_version(name: str) -> tuple[int, ...] | None:
    found = _TITLE_VERSION.search(re.sub(r"[_\s]+", " ", name))
    return tuple(int(n) for n in next(g for g in found.groups() if g).split(".")) if found else None


def title_set_aside(name: str) -> bool:
    """Whether the title itself calls the document a draft, superseded or withdrawn."""

    spaced = re.sub(r"[_\s]+", " ", name)
    return any(_SET_ASIDE.search(m[1]) for m in _TITLE_STATUS.finditer(spaced))


def edition(source: Source) -> Edition:
    name = re.sub(r"[_\s]+", " ", source.name)
    head = source.text[:_HEAD_CHARS].replace("**", "")
    lines = [line for line in head.splitlines() if line.strip()]
    version = title_version(name)
    if version is None:
        for line in lines:
            if found := _HEAD_VERSION.match(line):
                written = next(g for g in found.groups() if g)
                version = tuple(int(n) for n in written.split("."))
                break
    status = next((m[1] for line in lines if (m := _STATUS.match(line))), "")
    aside = (
        bool(_SET_ASIDE.search(status))
        or any(_SAYS_SET_ASIDE.search(line) for line in lines)
        or title_set_aside(name)
    )
    effective = _EFFECTIVE.search(head)
    return Edition(
        base=base_title(name),
        version=version,
        set_aside=aside,
        effective=day(effective[1]) if effective else None,
    )


_LANGUAGE_TAG = re.compile(r"^\[([^\]]+?)/(ar|en)\]", re.I)


def without_translations(sources: tuple[Source, ...] | list[Source]) -> list[Source]:
    """The sources without an Arabic copy whose English original is also there."""

    tags = [_LANGUAGE_TAG.match(s.title.strip()) for s in sources]
    english = {t[1].casefold() for t in tags if t and t[2].lower() == "en"}
    return [
        s
        for s, t in zip(sources, tags, strict=True)
        if not (t and t[2].lower() == "ar" and t[1].casefold() in english)
    ]


def standing(
    sources: tuple[Source, ...] | list[Source],
    today: date,
    key: Callable[[Source], object] | None = None,
) -> tuple[list[Source], list[Source]]:
    """(the editions that stand, the ones set aside), over groups of the same record.
    Editions that nothing puts in order all stand: the caller must show that they differ."""

    groups: dict[object, list[tuple[Source, Edition]]] = {}
    for source in sources:
        found = edition(source)
        groups.setdefault(key(source) if key else found.base, []).append((source, found))
    kept: list[Source] = []
    aside: list[Source] = []
    for group in groups.values():
        live = [(s, e) for s, e in group if not e.set_aside and not _future(e, today)]
        aside += [s for s, e in group if e.set_aside or _future(e, today)]
        versions = [e.version for _, e in live]
        if len(live) > 1 and None not in versions:
            top = max(v for v in versions if v is not None)
            aside += [s for s, e in live if e.version != top]
            live = [(s, e) for s, e in live if e.version == top]
        kept += [s for s, _ in live]
    order = {s.document_id: i for i, s in enumerate(sources)}
    kept.sort(key=lambda s: order[s.document_id])
    aside.sort(key=lambda s: order[s.document_id])
    return kept, aside


def _future(found: Edition, today: date) -> bool:
    return found.effective is not None and found.effective > today
