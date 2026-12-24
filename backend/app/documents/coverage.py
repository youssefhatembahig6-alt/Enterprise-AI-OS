"""Which questions the documents workflow answers from whole records, and how (plan PR 7).

Five kinds of question need every readable record, or one exact record, and not the five
best passages. ``recognised`` names the kind for the chat's routing, only when the rules
understood the whole question. ``plan`` reads the records and returns the checked answer,
a refusal, the documents to search instead, or None: then nothing changes for the question.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

from sqlalchemy import Connection, text

from app.documents import (
    access,
    access_steps,
    budget_variance,
    checked,
    named_report,
    role_holders,
    table_rows,
)

# The reasons the chat records for these questions. The rules decide them, not the model's
# reading of the question.
REASONS = frozenset(
    {"named_source", "budget_variance", "role_holder", "access_request", "table_file"}
)


def recognised(question: str) -> str | None:
    named = named_report.asked(question)
    if named is not None and named.sales:
        return "named_source"
    budgets = budget_variance.asked(question)
    if budgets is not None and budget_variance.certain(budgets):
        return "budget_variance"
    if role_holders.asked(question) is not None:
        return "role_holder"
    steps = access_steps.asked(question)
    if steps is not None and steps.complete:
        return "access_request"
    if table_rows.recognised(question):
        return "table_file"
    return None


def is_whole(question: str) -> bool:
    """Whether the rules understood all of the message, so no model needs to read it."""

    reason = recognised(question)
    if reason != "named_source":
        return reason is not None
    named = named_report.asked(question)
    return named is not None and named.single


def plan(
    conn: Connection,
    user_id: UUID,
    elig: access.Eligibility,
    question: str,
    today: date,
    original: str | None = None,
    rows: bool = False,
) -> checked.Plan | None:
    """What the readable records answer. Only documents in ``elig`` are looked at, and
    access to them is decided again before their text is read. ``rows``: also look the
    question up in the rows of table files, in ``original`` words when it was Arabic."""

    asked_both = named_report.split_register(question)
    of_report = asked_both[0] if asked_both else question
    found: checked.Plan | None = None
    scan = checked.Scan()
    if (named := named_report.asked(of_report)) is not None:
        company = str(conn.execute(text("SELECT name FROM tenants")).scalar_one())
        titles = {i: d.title for i, d in elig.candidates.items()}
        wanted = named_report.candidates(named, titles, company)
        scan = checked.read(conn, user_id, tuple(wanted))
        found = named_report.plan(
            named, scan, today, of_report, company, compare=asked_both is not None
        )
    elif (budgets := budget_variance.asked(question)) is not None:
        scan = checked.read(conn, user_id, elig.document_ids, budget_variance.PATTERNS)
        found = budget_variance.plan(budgets, scan, today)
    elif (role := role_holders.asked(question)) is not None:
        scan = checked.read(conn, user_id, elig.document_ids, role_holders.patterns(role))
        found = role_holders.plan(role, scan, today)
    elif (steps := access_steps.asked(question)) is not None:
        scan = checked.read(conn, user_id, elig.document_ids, access_steps.PATTERNS)
        found = access_steps.plan(steps, scan, today)
    if found is None and rows:
        looked = table_rows.plan(conn, user_id, elig, question, original)
        found, scan = looked if looked is not None else (None, scan)
    return checked.with_named(found, scan) if found is not None else None
