"""The reporting engine reads register rows. It cannot certify outside sources."""

import re

_NOUN = (
    r"(?:reports?|spreadsheets?|workbooks?|files?|documents?|presentations?|memos?|statements?|"
    r"pdf|xlsx?|csv|odoo|slack|jira|google sheets?|crm|erp)"
)
_EXTERNAL = re.compile(rf"\b(?:{_NOUN}|dashboards?)\b|تقرير|ملف|مستند", re.I)
_ATTRIBUTION = re.compile(
    r"\b(?:according to|as (?:reported|stated|shown|recorded) (?:by|in)|per the|"
    r"confirmed (?:by|in)|match(?:es|ed)?|agrees? with|corroborat(?:ed|es)|aligns? with|"
    r"consistent with|reconciles? with|both show)\b|وفقًا|بحسب|يتطابق",
    re.I,
)
# Up to five words naming the source, none of which starts another phrase.
_NAME = (
    r"(?:(?!(?:a|an|in|into|by|from|to|and|or|with|for|as|put|make|write|sales? from)\b)"
    r"[\w'\u2019-]+ ){0,5}?"
)
_ASKED = re.compile(
    rf"\b(?:according to|per|based on|shown in|stated in|reported in|from|in|against|versus|vs\.?|"
    rf"compare|with|to|match(?:es)?|agrees? with) {_NAME}{_NOUN}\b"
    rf"|\b{_NOUN} (?:says?|states?|shows?|reports?|confirms?|match(?:es)?|agrees?|reconciles?)\b"
    rf"|\b(?:does|do|did|what does) {_NAME}{_NOUN} "
    r"(?:say|state|show|report|confirm|match|agree|reconcile)\b"
    r"|(?:بحسب|حسب|وفق\w*|يتطابق\w* مع|مع) (?:\w+ ){0,2}?\w*(?:تقرير|ملف|مستند)"
    r"|في (?:ال|هذا )\w*(?:تقرير|ملف|مستند)",
    re.I,
)


def unsupported_source(sentence: str) -> bool:
    # Drafts may describe the calculated figures only. Source names belong
    # in the evidence citations, where they are supplied by the application.
    return bool(_EXTERNAL.search(sentence) or _ATTRIBUTION.search(sentence))


def needs_other_source(question: str) -> bool:
    """Whether the question takes its figure from a named report or file. "Give me a report
    from Q1 to Q3" and "put it in a document" ask for output, not for a source."""

    return bool(_ASKED.search(question))
