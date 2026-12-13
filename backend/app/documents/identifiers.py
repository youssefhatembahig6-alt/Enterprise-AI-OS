"""Record identifiers in questions and sources ("INC-617", "PRJ-26-17", "B17"): whether a
question asks which record it is, and which identifiers read as the asked kind."""

from __future__ import annotations

import re

IDENTIFIER = re.compile(
    r"(?<![\w-])(?:[A-Z]{2,6}(?:-[A-Z0-9]+)*-\d[A-Z0-9]*|[A-Z]{1,3}\d{2,})(?![\w-])"
)
_RECORD_KINDS = (
    r"(?:incident|ticket|project|case|batch|release|handoff|order|invoice|contract|"
    r"account|request|change|problem|issue|sku|po|purchase order)"
)
_ASKS_IDENTIFIER = re.compile(
    rf"\b(?:which|what)\s+(?:\w+\s+)?{_RECORD_KINDS}s?\b(?!\s+(?:policy|process|rule|"
    rf"procedure|steps?|team|owner|manager|status))"
    rf"|\b{_RECORD_KINDS}\s+(?:identifier|id|key|code|reference|number)\b"
    r"|\b(?:identifier|reference number|project key)\b",
    re.I,
)


def asks_identifier(question: str) -> bool:
    """Whether the question asks which record it is ("to which incident...", "what was the
    project identifier...", "the ticket number"), so the answer must name it."""

    return bool(_ASKS_IDENTIFIER.search(question)) and not re.match(
        r"\s*how\s+(?:many|much)\b", question, re.I
    )


def asked_kinds(question: str) -> list[str]:
    """The record kind the question asks for and the word naming it ("support ticket" ->
    ["ticket", "support"], "project identifier" -> ["project"])."""

    m = re.search(rf"\b(?:(\w+)\s+)?({_RECORD_KINDS})s?\b", question, re.I)
    if not m:
        return []
    kinds = [m.group(2).lower()]
    if m.group(1) and m.group(1).lower() not in _QUESTION_WORDS:
        kinds.append(m.group(1).lower())
    return kinds


_QUESTION_WORDS = frozenset(
    ("which", "what", "the", "a", "an", "whose", "of", "for", "to", "and", "or", "that", "this")
)


def of_kind(identifier: str, kind: str) -> bool:
    """Whether the identifier's letter prefix reads as an abbreviation of the kind: its
    letters appear in order in the word, from its first letter (PRJ in project, INC in
    incident, B in batch)."""

    letters = re.match(r"[A-Z]+", identifier)
    if letters is None or not kind or letters.group(0)[0].lower() != kind[0]:
        return False
    rest = iter(kind)
    return all(ch in rest for ch in letters.group(0).lower())


def kind_identifiers(question: str, text: str) -> set[str]:
    """Identifiers in the text of the kind the question asks for ("support ticket number"
    -> SUP-617), when it asks for one."""

    if not asks_identifier(question):
        return set()
    kinds = asked_kinds(question)
    return {f for f in IDENTIFIER.findall(text) if any(of_kind(f, k) for k in kinds)}
