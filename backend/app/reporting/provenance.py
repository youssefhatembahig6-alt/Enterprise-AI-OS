"""The reporting engine reads register rows. It cannot certify outside sources."""

import re

_EXTERNAL = re.compile(
    r"\b(?:reports?|spreadsheets?|workbooks?|files?|documents?|dashboards?|"
    r"presentations?|memos?|statements?|pdf|xlsx?|csv|odoo|slack|jira|google sheets?|crm|erp)\b"
    r"|تقرير|ملف|مستند",
    re.I,
)
_ATTRIBUTION = re.compile(
    r"\b(?:according to|as (?:reported|stated|shown|recorded) (?:by|in)|"
    r"per the|confirmed by|sources?|registers?|ledgers?|matches?|agrees? with|"
    r"based on|corroborat(?:ed|es)|confirmed in|aligns? with|"
    r"consistent with|reconciles? with|both show)\b|وفقًا|بحسب|يتطابق",
    re.I,
)


def unsupported_source(sentence: str) -> bool:
    # Drafts may describe the calculated figures only. Source names belong
    # in the evidence citations, where they are supplied by the application.
    return bool(_EXTERNAL.search(sentence) or _ATTRIBUTION.search(sentence))


def needs_other_source(question: str) -> bool:
    # "Generate a report" requests output, not evidence from an existing file.
    question = re.sub(
        r"\b(?:write|make|show|create|generate|prepare|give me) (?:a |an )?(?:sales )?report\b",
        "",
        question,
        flags=re.I,
    )
    return bool(
        _EXTERNAL.search(question)
        and re.search(
            r"\b(?:according to|per|based on|from|in the|as shown|compare|versus|vs|"
            r"against|matches?|agrees?|reconcile|consistent|says?|shows?|confirms?|register)\b"
            r"|بحسب|وفق|يتطابق",
            question,
            re.I,
        )
    )
