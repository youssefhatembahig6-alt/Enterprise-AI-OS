"""Match short, labelled facts in authorized passages before drafting."""

import re
from typing import Any

from app.reporting.snapshot import FAMILY_RANK

type Passage = dict[str, Any]

_PLACEHOLDER = re.compile(r"<[a-z][\w -]{0,48}>|\{\{[^{}]+\}\}|_{3,}", re.I)
_CLOSE = re.compile(r"\b(?:books|accounts) (?:are |be |do )?clos(?:e|ed)\b", re.I)
_ALLOCATION = re.compile(
    r"\b(?:allocated budget|budget allocated|allocation of the budget)\b", re.I
)
_RANK = re.compile(
    r"(?:(?:which|what) sku (?:sold (?:the )?most|"
    r"had (?:the )?(?:highest|largest) (?:fulfilled |net )?sales)|"
    r"(?:(?:which|what) (?:was|is) the )?(?:largest|top|best[- ]selling) sku) "
    r"in (?:the )?([\w -]+?) family[?.]?",
    re.I,
)


def needs_field(question: str) -> bool:
    if re.search(
        r"\b(?:compare|versus|vs|by region|except|excluding|only|and|or)\b", question, re.I
    ):
        return False
    return bool(
        (
            _CLOSE.search(question)
            and "month" in question.lower()
            and not re.search(r"\b(?:date|\d{4})\b", question, re.I)
        )
        or _ALLOCATION.search(question)
        or FAMILY_RANK.search(question)
    )


def field_pattern(question: str, title: str, bound: bool) -> re.Pattern[str] | None:
    title = title.lower()
    if re.search(
        r"\b(?:compare|versus|vs|by region|except|excluding|only|and|or)\b", question, re.I
    ):
        return None
    if _CLOSE.search(question) and "month" in question.lower() and "month" in title:
        return re.compile(
            r"The (?:books|accounts) close on [^.!?\n]{1,100} after month end\.", re.I
        )
    if _ALLOCATION.search(question):
        year = re.search(r"\b(?:fy\s*|fiscal year )(\d{4})\b", question, re.I)
        department = re.search(r"\] (.+?) budget and spend fy(\d{4})$", title)
        if (
            year
            and department
            and year[1] == department[2]
            and re.search(rf"\b{re.escape(department[1])}\b", question, re.I)
            and not re.sub(
                rf"\b(?:{re.escape(department[1])}|(?:fy\s*|fiscal year ){year[1]}|"
                r"what|was|is|were|are|the|a|an|how|much|of|for|in|to|year|budget|allocated|"
                r"allocation|department|management|did|have|get|receive|been|be|total)\b|[?.\s]",
                "",
                question,
                flags=re.I,
            )
        ):
            return re.compile(r"Allocated budget [A-Z]{3} [\d,]+\.\d{2}\.")
    rank = _RANK.fullmatch(" ".join(question.split()))
    if (
        rank
        and bound
        and title.endswith(f"] {rank[1].lower()} family fulfilled sales")
        and not re.search(r"\b(?:\d{4}|q[1-4]|units|quantity|volume)\b", question, re.I)
    ):
        return re.compile(r"Largest SKU [\w-]+ with [A-Z]{3} [\d,]+\.\d{2}\.")
    return None


def _matches(question: str, passages: list[Passage]) -> dict[tuple[str, str], Passage]:
    found: dict[tuple[str, str], Passage] = {}
    if not needs_field(question):
        return found
    for p in passages:
        pattern = field_pattern(question, p["title"], bool(p.get("dataset_bound")))
        if not pattern:
            continue
        for m in pattern.finditer(p["span_text"]):
            found[p["title"], m[0]] = {
                "text": m[0].replace("**", ""),
                "quote": m[0],
                "cites": [p["source_id"]],
            }
    return found


def draft(question: str, passages: list[Passage]) -> list[Passage]:
    """An ambiguous match is never settled by retrieval order."""
    found = _matches(question, passages)
    return list(found.values()) if len(found) == 1 else []


def ambiguous(question: str, passages: list[Passage]) -> bool:
    """Whether a deterministic field lookup matched multiple conflicting values."""
    return len(_matches(question, passages)) > 1


def problem(question: str, sentences: list[Passage], passages: list[Passage]) -> str | None:
    if any(_PLACEHOLDER.search(s["text"]) for s in sentences):
        return "quote factual evidence instead of a template with blank fields"
    if needs_field(question):
        expected = draft(question, passages)
        if not expected or len(sentences) != 1:
            return "the requested field is missing or ambiguous"
        if any(sentences[0].get(k) != v for k, v in expected[0].items()):
            return "quote only the requested field, with its own value"
    return None
