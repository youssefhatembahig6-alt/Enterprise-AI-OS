"""M8 chat orchestrator: one handler per question, decided on the server by rules."""

from __future__ import annotations

import pytest

from app.chat.routing import HANDLER_LABELS, clarifying_question, route_chat

EVERY = frozenset({"documents", "sales_reports", "legal", "code", "general", "actions"})


@pytest.mark.parametrize(
    "question",
    [
        "hello",
        "Hi!",
        "Good morning",
        "thanks",
        "How are you?",
        "What can you do?",
    ],
)
def test_greetings_get_a_natural_general_reply(question: str) -> None:
    assert route_chat(question, EVERY).route == "general"


@pytest.mark.parametrize(
    "question",
    [
        "Explain in plain words what a confusion matrix is.",
        "Give me three tips for writing a clear project status email.",
        "Suggest a simple agenda for a 30-minute weekly team retrospective.",
        "What are two common causes of slow SQL queries and how can I spot them?",
        "Write a haiku about rivers",
        "What is a balance sheet?",
        "How do I write a for loop in Python?",
    ],
)
def test_ordinary_questions_go_to_general(question: str) -> None:
    route = route_chat(question, EVERY)
    assert route.route == "general", route


@pytest.mark.parametrize(
    "question",
    [
        "If I don't use all my vacation this year, how many days can I roll over, and until when?",
        "How many unused leave days can I carry into next year, and when do they expire?",
        "What is the annual leave allowance for staff in Egypt after ten years of service?",
        "Who do I contact in HR about family leave?",
        "Are public holidays that fall during my approved leave deducted from my allowance?",
        "What is the method for expense claims?",
        "What is the notice period for leave?",
        "What does the IT security handbook say about passwords?",
        # Company finance records (the finance commentary), not general knowledge.
        "How many invoices were overdue at the reference date?",
        # Explanations of figures come from commentary and memos, not the SQL report.
        "Why did collections lag revenue in Q1 2026?",
    ],
)
def test_company_policy_and_records_questions_go_to_documents(question: str) -> None:
    route = route_chat(question, EVERY)
    assert route.route == "documents", route


@pytest.mark.parametrize(
    "question",
    [
        "What were fulfilled sales in Q1 2026?",
        "What was total revenue in February 2026?",
        "How much did we sell in Q1 2026?",
        "What were the total figures for Q1 2026?",
        "Give me the numbers for Q1 2026",
        "What was the total in 2026?",
    ],
)
def test_sales_figures_go_to_the_verified_sql_report(question: str) -> None:
    assert route_chat(question, EVERY).route == "report"


def test_contract_and_code_questions_go_to_their_handlers() -> None:
    assert route_chat("Which contracts expire in 2027?", EVERY).route == "legal"
    assert route_chat("Compare the termination clauses", EVERY).route == "legal"
    assert route_chat("Where is the reserve function implemented?", EVERY).route == "code"
    assert route_chat("What does app/main.py configure?", EVERY).route == "code"
    assert route_chat("Which endpoints does the repository expose?", EVERY).route == "code"


@pytest.mark.parametrize("question", ["the numbers?", "Show me the report", "status", "budget"])
def test_vague_requests_get_a_clarifying_question(question: str) -> None:
    route = route_chat(question, EVERY)
    assert route.route == "clarify", route
    assert route.label == "Clarifying question"


def test_only_enabled_handlers_are_routed_and_never_general_for_company_questions() -> None:
    base = frozenset({"documents", "sales_reports"})
    # The named handler is disabled: the nearest company handler, never General.
    assert route_chat("Which contracts expire in 2027?", base).route == "documents"
    assert route_chat("What were fulfilled sales in Q1 2026?", frozenset({"documents"})).route == (
        "documents"
    )
    # Without the general pack, greetings ask for detail and ordinary questions go to
    # documents (whose own no-sources refusal applies).
    assert route_chat("hello", base).route == "clarify"
    assert route_chat("Explain what a confusion matrix is.", base).route == "documents"
    assert route_chat("What is the leave policy?", frozenset()).route == "clarify"


def test_the_clarifying_question_names_only_enabled_handlers() -> None:
    every = clarifying_question(EVERY)
    assert every == (
        "Could you say a little more? Is this about a company policy or document, sales figures "
        "for a period, a contract, company code or a general question?"
    )
    documents_only = clarifying_question(frozenset({"documents"}))
    assert "policy" in documents_only
    assert "sales" not in documents_only and "contract" not in documents_only
    assert clarifying_question(frozenset())


def test_every_route_has_a_label() -> None:
    assert set(HANDLER_LABELS) == {"general", "documents", "report", "legal", "code", "clarify"}
    assert HANDLER_LABELS["report"] == "Sales report (SQL)"


# --- Greetings in front of a request; ordinary questions that mention company words -----


@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("Hi, what is our leave policy?", "documents"),
        ("Hello! How many leave days can I carry over?", "documents"),
        ("Good morning, what were fulfilled sales in Q1 2026?", "report"),
        ("Hey there, sales Q1 2026?", "report"),
        ("hello, when do our contracts expire?", "legal"),
        ("Hi team. Where is the reserve function implemented?", "code"),
        ("Thanks! Who do I contact in HR about family leave?", "documents"),
    ],
)
def test_a_greeting_in_front_of_a_company_request_keeps_the_company_intent(
    question: str, route: str
) -> None:
    decision = route_chat(question, EVERY)
    assert decision.route == route, decision


@pytest.mark.parametrize(
    "question", ["hello", "Hello!", "hi there", "Good evening.", "thanks, that helped", "Hey!!"]
)
def test_a_standalone_greeting_goes_to_general(question: str) -> None:
    decision = route_chat(question, EVERY)
    assert decision.route == "general", decision
    assert decision.reason == "greeting"


@pytest.mark.parametrize(
    "question",
    [
        "What is a contract?",
        "What's an NDA?",
        "Define a termination clause.",
        "What does indemnity mean?",
        "How many days are in February 2026?",
        "What day of the week is 1 March 2026?",
        "Hi, what is a contract?",
    ],
)
def test_ordinary_questions_that_mention_company_words_go_to_general(question: str) -> None:
    decision = route_chat(question, EVERY)
    assert decision.route == "general", decision


def test_an_explicit_q1_sales_request_keeps_the_sql_route() -> None:
    decision = route_chat("What were fulfilled sales in Q1 2026?", EVERY)
    assert (decision.route, decision.reason) == ("report", "sales_terms")
    # Owned or specific contract questions still go to Contracts.
    assert route_chat("What is our contract with Red Sea Logistics?", EVERY).route == "documents"
    assert route_chat("What is the notice period in the Aswan contract?", EVERY).route == "legal"


# --- Requests that name a company record (PR #23 review) --------------------------------


@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("Help me find our board minutes", "documents"),
        ("What is a customer in the board memo?", "documents"),
        ("Help me find the IT security handbook", "documents"),
        ("Can you help me find the Aswan contract?", "documents"),
        ("What is a renewal notice in our contract with Aswan?", "legal"),
        ("What does churn mean in the Q1 2026 finance commentary?", "documents"),
        ("Hi, help me find our board minutes", "documents"),
    ],
)
def test_a_request_naming_a_company_record_goes_to_its_handler(question: str, route: str) -> None:
    decision = route_chat(question, EVERY)
    assert decision.route == route, decision


@pytest.mark.parametrize(
    "question",
    ["help", "Help me", "Can you help?", "hello", "What is a customer?", "What is a memo?"],
)
def test_standalone_help_greetings_and_plain_definitions_stay_general(question: str) -> None:
    decision = route_chat(question, EVERY)
    assert decision.route == "general", decision


# --- Requests for a report without a sales word ------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        # As typed by a user: "manager" is who it is for, not the subject.
        "send a report for the manager by the details of the transactions last montsh",
        "Send the manager a report of last month's transactions",
        "Show me our transactions for last month",
        "transactions in March 2026",
        "Please email a report to my manager for last quarter",
        "Hi, send a report to the manager for Q1 2026",
    ],
)
def test_a_report_request_goes_to_the_sales_report_not_documents(question: str) -> None:
    decision = route_chat(question, EVERY)
    assert (decision.route, decision.reason) == ("report", "report_request")


@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("Who is the manager of the finance department?", "documents"),
        ("Send the leave report to my manager for last month", "documents"),
        ("What does the expense policy say about reporting transactions?", "documents"),
        ("Why did transactions fall last month?", "general"),
        ("How do I report slow SQL transactions?", "general"),
        ("What is a transaction?", "general"),
        ("Write a report about the moon landing in 1969", "general"),
        ("Give me tips for sending a report", "general"),
        ("Show me the report", "clarify"),
    ],
)
def test_report_words_alone_do_not_take_other_questions(question: str, route: str) -> None:
    decision = route_chat(question, EVERY)
    assert decision.route == route, decision


def test_a_report_request_without_the_sales_pack_falls_back_to_documents() -> None:
    question = "Send the manager a report of last month's transactions"
    assert route_chat(question, frozenset({"documents", "general"})).route == "documents"


# --- Final hard test (Dec 2026): policy questions with sales words, other contract questions


@pytest.mark.parametrize(
    ("question", "route", "reason"),
    [
        (
            "A 12-month order has a 12% discount and one free month. Who must approve it?",
            "documents",
            "sales_policy",
        ),
        (
            "A USD 300,000 deal is in Stage 3 and its close date has slipped twice. "
            "What happens to it?",
            "documents",
            "sales_policy",
        ),
        ("Who approves a 25% discount?", "documents", "sales_policy"),
        ("Summarize the Riyadh decision brief.", "documents", "company_terms"),
        ("What triggers rollback for invoice-sync?", "documents", "company_terms"),
        (
            "List the agreements I can see and name the counterparty of one of them.",
            "documents",
            "contract_documents",
        ),
        ("Which contracts expire in 2027?", "legal", "contract_terms"),
        ("What were fulfilled sales in Q1 2026?", "report", "sales_terms"),
        ("How many orders did we have in March 2026?", "report", "sales_terms"),
        ("What are the rules of chess?", "general", "no_company_terms"),
        (
            "Translate the Finance Month-End Close Checklist into Arabic.",
            "documents",
            "company_terms",
        ),
    ],
)
def test_final_hard_test_routes(question: str, route: str, reason: str) -> None:
    decision = route_chat(question, EVERY)
    assert (decision.route, decision.reason) == (route, reason), decision


@pytest.mark.parametrize(
    "question",
    [
        "Who were our top 3 customers in 2025?",
        "How much was invoiced and overdue in 2025?",
        "Which product sold the most units in Q1 2026?",
        "Sales by region each quarter of 2025",
        "What share of 2025 sales came from each tier?",
    ],
)
def test_questions_about_sales_data_go_to_the_sales_analysis(question: str) -> None:
    assert route_chat(question, EVERY).route == "report"


@pytest.mark.parametrize(
    "question",
    [
        "What is the policy for overdue invoices?",
        "Why did customers in Egypt order less?",
    ],
)
def test_policy_and_why_questions_about_customers_are_not_analyses(question: str) -> None:
    assert route_chat(question, EVERY).route != "report"
