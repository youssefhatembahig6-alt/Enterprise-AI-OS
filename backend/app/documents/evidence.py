"""Do not substitute a related record for the requested field or instrument."""

import re

from app.documents.reconciliations import cash_question

# Broad categories rather than individual products, documents or amounts. A
# question can mention several fields. Keep complementary evidence for unions.
_FIELDS = (
    r"penalt(?:y|ies)|fines?|liquidated damages",
    r"earn(?:s|ings)?|wages?|salary|salaries|stipends?|remuneration|pay rate|compensation",
    r"certificates?|certification",
    r"receipts?|proof of purchase",
    r"refunds?|reimbursements?",
    r"dividends?|distributions to shareholders",
    r"interest rates?|annual percentage rates?|apr",
    r"warrant(?:y|ies)|guarantee period",
    r"purchase order|po number",
    r"tracking (?:number|code)|shipment id",
    r"invoice ag(?:e?ing)|ag(?:e?ing) (?:report|document|summary|schedule|figures)|aged debt",
    r"commit (?:hash|id|sha)|revision hash|git sha",
    r"renewal (?:price|charge|fee|cost|rate)s?|price (?:at|on|for) renewal",
    r"bank (?:statement|deposit|credit)s?|"
    r"cash (?:collected|received|receipts?|deposits?|inflows?)|payments? received",
)
_FIELDS_RE = tuple(re.compile(rf"\b(?:{field})\b", re.I) for field in _FIELDS)


def matches_field(question: str, context: str) -> bool:
    """A related topic alone cannot support a field-specific lookup."""
    requested = [field for field in _FIELDS_RE if field.search(question)]
    if cash_question(question):
        return bool(_FIELDS_RE[-1].search(context) or cash_question(context))
    return not requested or any(field.search(context) for field in requested)


def same_field(question: str, one: str, other: str) -> bool:
    """Whether the question and both passages are about one field ("receipts")."""

    return any(f.search(question) and f.search(one) and f.search(other) for f in _FIELDS_RE)


_UNSPECIFIC = frozenset(
    [
        "the",
        "our",
        "your",
        "my",
        "this",
        "that",
        "a",
        "an",
        "of",
        "latest",
        "last",
        "current",
        "new",
        "company",
    ]
)


def requested_source(question: str, title: str) -> bool:
    """A named report cannot be replaced by a similar register or a different issue.

    Only examine a candidate the user can read. An absent title and a hidden
    title have identical behavior. General topic requests do not require a title.
    """
    named = re.search(
        r"\b(?:according to|(?:stated|reported|listed|shown|published) in|from) "
        r"(?:the )?((?:[\w-]+ ){0,5}?(?:report|register|statement|checklist|handbook|"
        r"spreadsheet|workbook|memo|dashboard))\b",
        question,
        re.I,
    )
    if not named:
        return True
    normalized = re.sub(r"[^\w]+", " ", title.casefold())
    # "our handbook" names no particular one, so any handbook the user can read will do.
    wanted = set(re.findall(r"\w+", named[1].casefold())) - _UNSPECIFIC
    if not wanted <= set(normalized.split()):
        return False
    asked = set(re.findall(r"\b(?:q[1-4]|20\d\d)\b", question.casefold()))
    dated = set(re.findall(r"\b(?:q[1-4]|20\d\d)\b", normalized))
    return not dated or not asked or asked <= dated
