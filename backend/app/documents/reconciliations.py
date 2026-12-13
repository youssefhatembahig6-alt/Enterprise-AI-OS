"""Evidence boundaries for dataset-derived review notes.

An authorized excerpt is still only evidence for its own measure. Never infer
receipts from orders or a reporting interval from the order of search results.
"""

import re
from datetime import date
from typing import Any

type Passage = dict[str, Any]

_CASH = re.compile(
    r"\b(?:cash (?:inflows?|received|receipts?|collected|arrived|reached|deposited|paid)|"
    r"(?:bank|customer) (?:deposits?|receipts?)|payments? received|money (?:received|deposited))\b"
    r"|التحصيل النقدي|النقدية المحصلة",
    re.I,
)
_AGE = re.compile(r"past[ -]due|overdue|missed .*deadline|late (?:bills|invoices)", re.I)
_LABEL = re.compile(r"\b(?:flag|label\w*|marked|stored|tagged|status)\b", re.I)


def cash_question(question: str) -> bool:
    return bool(_CASH.search(question))


# A stored status is written in capitals, as the source records it ("178 OVERDUE",
# "370 were OPEN"). Plain English "overdue" means past due by date.
_STATUS = r"(?:OPEN|OVERDUE|PAID)"
_BY_STATUS = re.compile(
    rf"\bstored {_STATUS} count is ([\d,]+)|\b([\d,]+) (?:were |are |is |was )?{_STATUS}\b"
)


def wrong_measure(question: str, claim: str, quote: str) -> bool:
    """Reject a count by stored status given as the past-due total.

    Only a question about lateness by date qualifies. A question that names a stored
    status ("OPEN invoices past due") or asks about labels is asking for that subset.
    """
    if not _AGE.search(question) or _LABEL.search(question) or re.search(_STATUS, question):
        return False
    labels = {a or b for a, b in _BY_STATUS.findall(quote)}
    return any(value in labels for value in re.findall(r"\b\d[\d,]*\b", claim))


def compares_bounds(question: str) -> bool:
    return bool(
        re.search(r"\b(?:first|earliest)\b", question, re.I)
        and re.search(r"\b(?:last|latest|final)\b", question, re.I)
        and re.search(r"\bquarters?\b", question, re.I)
        and re.search(r"\b(?:dataset|export|coverage)\b", question, re.I)
    )


def bookends(passages: list[Passage], first: date, last: date) -> list[Passage]:
    """Require both coverage boundaries among authorized quarterly summaries."""
    result = []
    for day in (first, last):
        quarter = f"{day.year}-Q{(day.month - 1) // 3 + 1}"
        matches = [
            p
            for p in passages
            if p.get("dataset_bound")
            and quarter in p["title"]
            and re.search(r"\bfulfilled orders\b", p["span_text"], re.I)
        ]
        if len(matches) != 1:
            return []
        result.extend(matches)
    return result if result[0]["document_id"] != result[1]["document_id"] else []


def aging_excerpt(question: str, passages: list[Passage]) -> list[Passage]:
    """Keep the actual delinquency explanation separate from stored label counts.

    Trimming at the sentence boundary leaves the original citation offsets intact.
    """
    if not _AGE.search(question) or _LABEL.search(question):
        return passages
    result = []
    for p in passages:
        span = p["span_text"]
        if p.get("dataset_bound") and "unpaid invoices were due before" in span:
            prefix, marker, _ = span.partition("The stored OVERDUE count")
            if marker:
                result.append({**p, "span_text": prefix, "char_end": p["char_start"] + len(prefix)})
                continue
        result.append(p)
    return result
