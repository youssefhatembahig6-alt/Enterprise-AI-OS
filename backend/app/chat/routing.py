"""Chat orchestrator (M8): picks the handler for a question typed in the chat.

The employee no longer chooses a source. For each question this module picks exactly one
of the existing handlers, or asks one short clarifying question:

* ``general``: greetings, small talk and ordinary questions that do not ask about the
  company (the model alone; no documents, data or actions);
* ``documents``: company policies, memos, handbooks, people and processes (authorized
  document answers with citations);
* ``report``: sales, revenue and order figures (the verified SQL report);
* ``legal``: contract clauses and expiry (exact contract passages);
* ``code``: the company's code repositories;
* ``clarify``: the question is too vague to route (a short reply asks for detail; no run).

The decision is made on the server, never by the client, and only among the handlers the
tenant has enabled. The model may have read the question first (``app.chat.understanding``),
because people ask for the same thing in many words. The fixed rules below still decide
greetings, definitions, contracts and explanations, keep a company question away from
General, and decide alone when the model gives no usable reading. Each handler then applies its
own permission checks, verification and citations unchanged, so routing can never widen
what an employee may see: a question routed to documents the employee cannot open still
ends with the documents handler's no-sources refusal.

Briefings and explicit API modes keep using ``app.api.reports.choose_kind``; General is
never a briefing or email source.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from app.documents import coverage
from app.legal.extract import question_clause_kinds
from app.reporting import snapshot
from app.reporting.provenance import needs_other_source
from app.reporting.requirements import OrderRequest, asks_margin, classify_order
from app.reporting.router import (
    _MONTH_RE,
    _TOPIC,
    _YEAR_ONLY,
    extract_periods,
    unsupported_reason,
)
from app.tenancy.config import RUN_KIND_PACK

if TYPE_CHECKING:
    from app.chat.understanding import Reading

Handler = Literal["general", "documents", "report", "legal", "code"]
Route = Literal["general", "documents", "report", "legal", "code", "clarify"]

HANDLER_LABELS: dict[str, str] = {
    "general": "General",
    "documents": "Documents",
    "report": "Sales report (SQL)",
    "legal": "Contracts",
    "code": "Code repositories",
    "consultant": "Business Consultant",
    "clarify": "Clarifying question",
}

# A greeting at the start ("Hi, ...", "Good morning! ..."). It is stripped before routing,
# so "Hi, what is our leave policy?" keeps its company intent; a greeting alone is General.
_GREETING_PREFIX = re.compile(
    r"^(?:\s*(?:hi|hello|hey|hiya|yo|salam|ahlan|good\s+(?:morning|afternoon|evening|day)|"
    r"thanks|thank\s+you|thx|cheers)(?:\s+(?:there|team|all|everyone|assistant|again))?"
    r"(?:\s*[,.!:;-]+|\s+|$))+",
    re.I,
)
# Small talk only when it is the whole message: "help" is General, "Help me find our board
# minutes" is a request for a company record.
_SMALL_TALK = re.compile(
    r"^(?:bye|goodbye|see\s+you(?:\s+later)?|how\s+are\s+you(?:\s+doing)?(?:\s+today)?|"
    r"who\s+are\s+you|what\s+can\s+you\s+do|what\s+do\s+you\s+do|help|help\s+me|"
    r"can\s+you\s+help(?:\s+me)?|please\s+help)[\s?!.]*$",
    re.I,
)
# Ordinary definitions ("What is a contract?", "Define a termination clause") ask about a
# concept, not about the company's records, unless they name the company's own ("our").
_DEFINITION = re.compile(
    r"^\s*(?:what\s+(?:is|are)\s+(?:a|an)\b|what'?s\s+(?:a|an)\b|define\b|"
    r"what\s+does\s+(?:the\s+(?:word|term)\s+)?[\w'-]+\s+mean\b|meaning\s+of\b|"
    r"(?:explain|describe)\s+(?:what|how)\s+(?:a|an)\b)",
    re.I,
)
_OWNED = re.compile(r"\b(our|my|we|us|niletech|the\s+company|company's|internal)\b", re.I)
# A definition asked about a specific company record ("What is a customer in the board
# memo?") is a question about that record, not a general definition.
_RECORD_REF = re.compile(
    r"\b(?:in|from|according\s+to|per|under)\s+(?:the|this|that|our)\s+[\w\s-]{0,40}?"
    r"\b(?:memos?|minutes|handbook|polic(?:y|ies)|contracts?|agreements?|licen[cs]es?|"
    r"reports?|commentary|catalogue|catalog|workbook|documents?|files?|notes|guidelines|"
    r"procedures?|repositor(?:y|ies)|codebase)\b",
    re.I,
)
_LEGAL = re.compile(
    r"\b(contracts?|agreements?|clauses?|licen[cs]es?|termination\s+terms?)\b", re.I
)
# What the Contracts handler can answer: a clause, or when a contract ends or renews. Other
# contract questions (its parties, which agreements there are) are read from the documents,
# which cite the same contracts; Contracts would only find no matching clause.
_CONTRACT_TERMS = re.compile(
    r"\b(expir\w*|renew\w*|end\s+date|ends?\b|ending|notice|valid\s+until|run\s+out|"
    r"term\s+end\w*|terms?)\b",
    re.I,
)
# Company code: a repository, a path, a function, an endpoint, or "our/the ... code".
# General programming questions ("how do I write a Python loop?") stay General.
_CODE = re.compile(
    r"\b(codebase|source\s+code|repositor(?:y|ies)|repos?|endpoints?)\b|"
    r"\b(our|the|this|in\s+the)\s+code\b|"
    r"\bfunction\s+`?\w+|\b\w+\(\)|`[^`]+`|"
    r"\b[\w/-]+\.(?:py|ts|tsx|js|jsx|go|java|rs|sql)\b|"
    r"\bwhere\s+is\s+[\w\s]{1,40}\bimplemented\b",
    re.I,
)
# Softer signs that a question is about source code, enough to trust the model's reading.
_CODE_HINT = re.compile(
    r"\b(?:code|coded|functions?|class(?:es)?|modules?|methods?|apis?|scripts?|bugs?|"
    r"implement\w*|librar(?:y|ies)|commits?|branch(?:es)?|unit\s+tests?|import\w*|"
    r"variables?|config\w*|schema|migrations?\s+files?|handlers?|services?\s+layer)\b",
    re.I,
)
# Company documents: policies, people, processes and the organisation's own records.
_DOCUMENTS = re.compile(
    r"\b(polic(?:y|ies)|handbook|guidelines?|procedures?|leave|vacation|holidays?|"
    r"annual\s+leave|sick|maternity|paternity|parental|allowance|carry\s*(?:over|forward)|"
    r"roll\s*over|benefits?|payroll|salar(?:y|ies)|bonus(?:es)?|overtime|working\s+hours|"
    r"remote\s+work|expenses?|reimburse\w*|travel|per\s+diem|onboarding|(?<!\d )(?<!\d)hr|"
    r"human\s+resources|employees?|staff|colleagues?|manager|department|team\s+lead|"
    r"memos?|minutes|board|strategy|commentary|catalogue|catalog|customers?|clients?|"
    r"suppliers?|deliver(?:y|ies)|security\s+handbook|it\s+security|passwords?|"
    r"invoices?|overdue|collections?|receivables?|payables?|reference\s+date|"
    r"discounts?|approv\w*|deals?|pipeline|close\s+plan|briefs?|decisions?|runbooks?|"
    r"playbooks?|checklists?|incidents?|escalat\w*|tickets?|rollbacks?|roll\s+back|"
    r"on-?call|shifts?|handovers?|probation|hiring|new\s+joiners?|accruals?|accrue\w*|"
    r"month[- ]end|priorities|churn|data\s+room|site\s+access|"
    r"company|organi[sz]ation|internal|niletech|our)\b",
    re.I,
)
# How the company sells rather than what it sold: who approves a discount, what a deal
# needs before a stage. A sales word ("a 12-month order with a 12% discount") does not make
# it a figures question; a named period ("discounts in Q1 2026") still can.
_SALES_POLICY = re.compile(
    r"\b(discounts?|approv\w*|quotes?|pipeline|stages?|deals?|close\s+plans?|commissions?|"
    r"quotas?|playbooks?|polic(?:y|ies)|rules?|who\s+(?:approves|signs|must|can))\b",
    re.I,
)
# Explanations ("why did collections lag revenue?") are answered from documents such as
# commentary and memos; the SQL report returns figures, not reasons.
_WHY = re.compile(r"^\s*(why|what\s+caused|what\s+explains|explain\s+why)\b", re.I)
# Business figures: with a named period ("the numbers for Q1 2026") they ask for the report.
# A period alone is not enough: "How many days are in February 2026?" is a calendar
# question for General.
_BUSINESS = re.compile(
    r"\b(totals?|numbers|figures?|results|performance|metrics|kpis?|amounts?|"
    r"how\s+did\s+we\s+do)\b",
    re.I,
)
# Requests for the figures themselves without a sales word: "send a report to the manager
# about last month's transactions". The report handler asks for a calendar period when none
# is named, so "last month" is enough to choose it; it is never guessed into a date.
_TRANSACTIONS = re.compile(r"\btransactions?\b", re.I)
_REPORT_WORD = re.compile(r"\breports?\b", re.I)
_SEND_REPORT = re.compile(
    r"\b(?:send|e-?mail|mail|forward|share)\b[\w\s,'\u2019-]{0,40}\breports?\b", re.I
)
_RELATIVE_PERIOD = re.compile(
    r"\b(?:last|previous|past|this|current)\s+(?:\w+\s+)?(?:weeks?|months?|quarters?|years?)\b",
    re.I,
)
# Who the report is for, and the company's own name, say nothing about its subject.
_AUDIENCE = re.compile(
    r"\b(?:(?:to|for)\s+)?(?:(?:the|my|our|a)\s+)?(?:managers?|team\s+lead|colleagues?|staff|"
    r"department)\b|\b(?:our|niletech|company)(?:['\u2019]s)?(?=\W|$)",
    re.I,
)
# Database transactions are a programming subject.
_DATABASE = re.compile(r"\b(?:sql|databases?|db|postgres\w*)\b", re.I)
# A question this long that refers to nothing earlier says what it is about.
_SPECIFIC_WORDS = 7
# Vague requests that name no subject the rules can route.
_VAGUE = re.compile(
    r"\b(it|that|this|those|these|them|the\s+(report|numbers|figures|data|results|file|"
    r"document|one)|numbers|figures|data|results|status|update|details|more|info)\b",
    re.I,
)


# "Write me a polite email to a colleague": a text to write, not a question about colleagues.
# Never when the text is to come from a company record or the sales figures.
_WRITING = re.compile(
    r"^\s*(?:(?:please|pls|can\s+you|could\s+you|help\s+me(?:\s+to)?|i\s+(?:want|need)\s+(?:you\s+)?to)"
    r"\s+)*(?:write|draft|compose|rewrite|rephrase|reword|proofread|translate|correct)\b",
    re.I,
)
_TEXT = re.compile(r"\b(?:e-?mails?|letters?|messages?|notes?|repl(?:y|ies)|texts?)\b", re.I)
_READER = re.compile(
    r"\b(?:managers?|colleagues?|staff|employees?|hr|team\s+lead|customers?|clients?|suppliers?)\b",
    re.I,
)
_RECORD = re.compile(
    r"\b(?:polic(?:y|ies)|handbook|memos?|minutes|guidelines?|procedures?|documents?|reports?|"
    r"contracts?|agreements?|catalogue|catalog|checklists?|runbooks?|playbooks?|briefs?|"
    r"guides?|kb-\d+)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class ChatRoute:
    route: Route
    reason: str

    @property
    def label(self) -> str:
        return HANDLER_LABELS[self.route]


def _words(text: str) -> list[str]:
    return re.findall(r"[\w'\u2019-]+", text)


def _asks_for_figures(text: str) -> bool:
    """A request for a transactions report, or to send a report for a period."""

    if _WHY.search(text) or _DATABASE.search(text):
        return False
    if _DOCUMENTS.search(_AUDIENCE.sub(" ", text)):
        return False  # It names a document subject too ("the leave report"): documents.
    period = bool(extract_periods(text) or _YEAR_ONLY.search(text) or _RELATIVE_PERIOD.search(text))
    if _TRANSACTIONS.search(text):
        return period or bool(_REPORT_WORD.search(text))
    return period and bool(_SEND_REPORT.search(text))


# Questions about the sales data beyond totals ("top 3 customers in 2025", "sales by
# region", "how much was overdue in 2025"): the sales report plans them. A policy, record or
# reason word keeps them with documents.
_DATA_SUBJECT = re.compile(
    r"\b(customers?|clients?|products?|regions?|countr(?:y|ies)|tiers?|units|invoices?|"
    r"invoiced|overdue)\b",
    re.I,
)
_DATA_ASK = re.compile(
    r"\b(top|bottom)\s+\d+\b|\bbest[- ]selling\b|\b(most|least|highest|lowest|biggest|"
    r"largest|smallest)\b|\b(by|per|each|every)\s+(region|country|customer|client|product|"
    r"tier|month|quarter|year)\b|\bshare\b",
    re.I,
)
_AMOUNT_ASK = re.compile(r"\b(how\s+much|how\s+many|total|amount|value|sum)\b", re.I)


def _asks_sales_data(text: str) -> bool:
    if not _DATA_SUBJECT.search(text) or _SALES_POLICY.search(text) or _WHY.search(text):
        return False
    if _RECORD.search(text):
        return False
    period = bool(extract_periods(text) or _YEAR_ONLY.search(text) or _RELATIVE_PERIOD.search(text))
    return bool(_DATA_ASK.search(text)) or (period and bool(_AMOUNT_ASK.search(text)))


# Catalogue and planning records describe facts outside the order totals.
_RECORD_FACT = re.compile(
    r"\b(?:list price|sales targets?|target attainment|(?:training|average) score|"
    r"(?:allocated|allocation of the) budget|budget allocated|"
    r"which skus? make up|product line|generations? of|"
    r"customer accounts? (?:are )?recorded in)\b|"
    r"\b(?:unit price|price|cost)\b[^?]{0,40}\b[a-z]{2,8}-\d+\b|"
    r"\b[a-z]{2,8}-\d+\b[^?]{0,40}\b(?:unit price|price|cost)\b|"
    r"\b(?:books|accounts) (?:are |be |do )?clos(?:e|ed)\b",
    re.I,
)


def _company_handler(text: str, order: OrderRequest) -> tuple[Handler, str] | None:
    """The company handler the question names, or None when it names none."""

    if reason := coverage.recognised(text):
        # A figure of a named report, budgets against spend, a role's holder, access to a
        # place: read from the records themselves, never answered from the sales register.
        return "documents", reason
    if _LEGAL.search(text):
        if question_clause_kinds(text) or _CONTRACT_TERMS.search(text):
            return "legal", "contract_terms"
        return "documents", "contract_documents"
    if _CODE.search(text):
        return "code", "repository_terms"
    if order.kind == "mixed":
        return "documents", "mixed_order_request"
    if order.kind == "record":
        return "documents", "order_record"
    if order.kind == "aggregate" and re.search(
        r"\b(?:commentary|memo|handbook|policy|guide|document)\b", text, re.I
    ):
        return "documents", "record_fact"
    if _RECORD_FACT.search(text) or snapshot.FAMILY_RANK.search(text):
        return "documents", "record_fact"
    if snapshot.FISCAL.search(text) and re.search(r"\b(?:fulfilled|net) sales\b", text, re.I):
        return "report", "fiscal_sales"
    sales = bool(_TOPIC.search(text))
    documents = bool(_DOCUMENTS.search(text))
    if _REP_FIGURES.search(text) and not _WHY.search(text):
        # "Which sales rep closed the most deals?": a figures question the sales data cannot
        # answer (it records no sales rep); the report says so instead of a document search.
        return "report", "sales_rep_figures"
    if sales and _WHY.search(text):
        return "documents", "explanation_of_figures"
    if asks_margin(text):
        # "Our gross margin on X in 2025": a figure the sales data cannot give (no costs);
        # the report says so instead of a document search that finds nothing.
        return "report", "margin_figures"
    if snapshot.month_extreme(text):
        return "report", "sales_data_terms"
    if snapshot.TERRITORY.fullmatch(text.strip()):
        return "report", "sales_data_terms"
    if (snapshot.receivables(text) or snapshot.limitation(text)) and not (
        _WHY.search(text)
        or _SALES_POLICY.search(text)
        or re.search(r"\b(policy|memo|guide|commentary|document)\b", text, re.I)
    ):
        return "report", "sales_data_terms"
    if _asks_sales_data(text):
        return "report", "sales_data_terms"
    if (
        (sales or documents)
        and _SALES_POLICY.search(text)
        and not (extract_periods(text) or _YEAR_ONLY.search(text))
    ):
        return "documents", "sales_policy"
    if order.kind == "aggregate" and not _WHY.search(text):
        return "report", "sales_terms"
    if sales:
        return "report", "sales_terms"
    if _asks_for_figures(text):
        return "report", "report_request"
    if documents:
        return "documents", "company_terms"
    # A named quarter, month or year with business-figure words ("the numbers for Q1
    # 2026", "the total in 2026").
    if (extract_periods(text) or _YEAR_ONLY.search(text)) and _BUSINESS.search(text):
        return "report", "figures_for_period"
    return None


# A ranking or count of sales reps' results (not their commission policy).
_REP_FIGURES = re.compile(
    r"(?=.*\b(?:sales\s*reps?|sales\s+representatives?|salespe(?:rson|ople)|account\s+executives?)\b)"
    r"(?=.*\b(?:most|top|best|highest|lowest|leading|rank\w*|closed|sold|how\s+many|"
    r"which|who)\b)(?!.*\b(?:commission|policy|polic(?:y|ies)|approv\w*|quota|playbook)\b)",
    re.I | re.S,
)
_READ_AS: dict[str, Handler] = {
    "sales": "report",
    "documents": "documents",
    "contracts": "legal",
    "code": "code",
}
# Where the rules know better than the model: exact contract passages, reasons for figures
# (the report has none), and "send my manager a report for March".
_RULES_DECIDE = frozenset(
    {
        "record_fact",
        "order_record",
        "mixed_order_request",
        "fiscal_sales",
        "contract_terms",
        "contract_documents",
        "explanation_of_figures",
        "report_request",
        "sales_policy",
        "sales_data_terms",
        "sales_rep_figures",
        "margin_figures",
    }
    | coverage.REASONS
)


def company_handler(text: str, reading: Reading | None) -> tuple[Handler, str] | None:
    """The rules' handler, corrected by the model's reading where that is safe."""

    order = classify_order(text)
    named = _company_handler(text, order)
    if named == ("report", "sales_terms") and order.kind == "aggregate":
        return named
    read = _READ_AS.get(reading.about) if reading else None
    if read is None or (named and (named[0] == read or named[1] in _RULES_DECIDE)):
        return named
    if reading and read == "report" and not reading.total and named:
        return named  # "our best customer in Q1": the report has totals only
    if read == "code" and not _CODE_HINT.search(text):
        # "do you do cloud migration and mobile apps?" asks what the company offers:
        # the code handler is for questions about its source, which name some of it.
        return named or ("documents", "model_documents")
    return read, f"model_{read}"


# A sales request in plain report words needs no reading.
_PLAIN = re.compile(
    r"\b(?:what|how|much|many|is|was|were|did|we|our|the|a|an|total|net|gross|fulfilled|sales|"
    r"sell|sold|revenue|niletech(?:['\u2019]s)?|tax[- ]exclusive|usd|"
    r"orders?|in|for|of|during|show|give|me|please|report|figures|numbers|and)\b",
    re.I,
)


_PERIOD_WORD = re.compile(
    rf"q?[1-4]|q|\d{{4}}|{_MONTH_RE}|quarter|first|second|third|fourth|1st|2nd|3rd|4th", re.I
)


def is_settled(question: str) -> bool:
    """Whether the rules alone are certain, so the model need not read the question."""

    route = route_chat(question, None)
    if route.reason in ("empty", "greeting", "small_talk", "definition", "fiscal_sales"):
        return True
    if route.reason in coverage.REASONS:
        return coverage.is_whole(question)
    if route.route == "report" and needs_other_source(question):
        return True  # keep both sources together through routing
    if route.reason == "sales_data_terms" and (
        snapshot.receivables(question) or snapshot.month_extreme(question)
    ):
        return True
    periods = extract_periods(question)
    if route.route != "report" or len(periods) != 1 or unsupported_reason(question):
        return False
    rest = _PLAIN.sub(" ", _GREETING_PREFIX.sub("", question, count=1))
    # What is left must be the period itself: "q1 2026", "february 2026", "fourth quarter 2025".
    return (
        bool(_TOPIC.search(question))
        and extract_periods(rest) == periods
        and all(_PERIOD_WORD.fullmatch(word) for word in _words(rest))
    )


def route_chat(
    question: str, enabled_packs: frozenset[str] | None, reading: Reading | None = None
) -> ChatRoute:
    """Choose the handler for one chat question among the tenant's enabled packs."""

    def on(handler: str) -> bool:
        return enabled_packs is None or RUN_KIND_PACK[handler] in enabled_packs

    text = " ".join(question.split())
    if not _words(text):
        return ChatRoute("clarify", "empty")
    rest = _GREETING_PREFIX.sub("", text, count=1).strip()
    greeted = rest != text
    text, words = rest, _words(rest)

    def general(reason: str) -> ChatRoute:
        if on("general"):
            return ChatRoute("general", reason)
        # Without the general pack: an ordinary question goes to documents (whose own
        # no-sources refusal applies); a greeting gets the clarifying question.
        if reason not in ("greeting", "small_talk") and on("documents"):
            return ChatRoute("documents", "general_disabled")
        return ChatRoute("clarify", f"{reason}_without_general")

    if not words or (_SMALL_TALK.match(text) and len(words) <= 6):
        return general("greeting" if greeted or not words else "small_talk")
    if _DEFINITION.match(text) and not (_OWNED.search(text) or _RECORD_REF.search(text)):
        return general("definition")
    if _WRITING.match(text) and not (_RECORD.search(text) or _TOPIC.search(text)):
        if reading and reading.about == "general":
            return general("model_writing")
        if _TEXT.search(text) and not _DOCUMENTS.search(_READER.sub(" ", text)):
            return general("writing")

    company = company_handler(text, reading)
    if company is not None:
        handler, reason = company
        if reason == "mixed_order_request":
            return ChatRoute("clarify", reason)
        if reason == "order_record" and not on(handler):
            return ChatRoute("clarify", "order_record_unavailable")
        if on(handler):
            return ChatRoute(handler, reason)
        # The named handler is not enabled for this tenant: fall back to the nearest
        # company handler that is, as the explicit router does; never to General.
        for other in ("documents", "report"):
            if on(other):
                return ChatRoute(other, f"{reason}_fallback")
        return ChatRoute("clarify", f"{reason}_disabled")

    if greeted:
        # "thanks, that helped": a greeting with no company request is small talk.
        return general("greeting")
    if reading and reading.about == "general":
        return general("model_general")
    if reading and reading.about == "unclear":
        if len(words) >= _SPECIFIC_WORDS and not _VAGUE.search(text) and on("documents"):
            # "Does the number after Analytics Workspace tell us its release date?": a full
            # question that refers to nothing earlier is searched for, not sent back; the
            # documents handler still abstains when no source answers it.
            return ChatRoute("documents", "model_unclear_specific")
        return ChatRoute("clarify", "model_unclear")
    if len(words) <= 4 and _VAGUE.search(text):
        return ChatRoute("clarify", "vague")
    if len(words) <= 2 and not text.rstrip().endswith("?"):
        # One or two words with no subject the rules know ("budget", "Q3"): ask.
        return ChatRoute("clarify", "too_short")
    return general("no_company_terms")


def clarifying_question(enabled_packs: frozenset[str] | None) -> str:
    """One short question naming only the handlers this tenant can use."""

    def on(handler: str) -> bool:
        return enabled_packs is None or RUN_KIND_PACK[handler] in enabled_packs

    options = []
    if on("documents"):
        options.append("a company policy or document")
    if on("report"):
        options.append("sales figures for a period")
    if on("legal"):
        options.append("a contract")
    if on("code"):
        options.append("company code")
    if on("general"):
        options.append("a general question")
    if not options:
        return "Could you say a little more about what you need?"
    if len(options) == 1:
        return f"Could you say a little more? I can help with {options[0]}."
    return f"Could you say a little more? Is this about {', '.join(options[:-1])} or {options[-1]}?"
