from datetime import date

from app.documents.reconciliations import (
    aging_excerpt,
    bookends,
    cash_question,
    compares_bounds,
    wrong_measure,
)


def test_only_authorized_boundary_quarters_can_support_comparison() -> None:
    assert compares_bounds("Earliest and latest quarters of the dataset")
    rows = [
        {"document_id": q, "dataset_bound": True, "title": q, "span_text": "50 fulfilled orders"}
        for q in ("2025-Q2", "2025-Q4", "2025-Q1")
    ]
    days = (date(2025, 2, 3), date(2025, 12, 31))
    assert bookends(rows, *days) == [rows[2], rows[1]]
    assert not bookends(rows[:2], *days)
    assert not bookends([*rows, rows[1]], *days)
    rows[1]["dataset_bound"] = False
    assert not bookends(rows, *days)


def test_measure_is_not_established_by_a_matching_number() -> None:
    assert cash_question("What cash reached the treasury in March?")
    assert not cash_question("What was invoiced in March?")
    statement = "12 unpaid invoices were due before May. "
    label = "The stored OVERDUE count is 42."
    passage = {"span_text": statement + label, "char_start": 16, "dataset_bound": True}
    assert wrong_measure("Past due invoices?", "42 were past due.", label)
    assert not wrong_measure("Invoices marked overdue?", "42", label)
    assert aging_excerpt("Past due invoices?", [passage]) == [
        {**passage, "span_text": statement, "char_end": 16 + len(statement)}
    ]
    assert aging_excerpt("Stored overdue count?", [passage]) == [passage]


def test_a_count_by_stored_status_is_not_the_past_due_total() -> None:
    quote = (
        "548 unpaid invoices were due before 2026-06-30. Of these 370 were OPEN and 178 OVERDUE."
    )
    late = "How many unpaid bills had missed their payment deadline?"
    assert wrong_measure(late, "178 overdue unpaid bills.", quote)
    assert wrong_measure(late, "370 bills were late.", quote)
    assert not wrong_measure(late, "548 unpaid bills.", quote)
    # Asking for the status subset is answered by it.
    assert not wrong_measure("How many OPEN invoices are past due?", "370 OPEN invoices.", quote)
    assert not wrong_measure("Invoices with status OVERDUE past due?", "178", quote)
    # Lowercase "overdue" in a source is plain English, not a stored label.
    assert not wrong_measure(late, "12 were overdue.", "12 invoices were overdue by date.")


def test_amount_keeps_the_quoted_tax_basis() -> None:
    from app.documents.reconciliations import tax_mismatch

    assert tax_mismatch("Gross sales 500", "500 before tax")
    assert tax_mismatch("USD 50 net", "USD 50 including tax")
    assert not tax_mismatch("USD 50 gross", "USD 45 net, USD 50 gross")


def test_aging_extraction_is_unique_scoped_and_verbatim() -> None:
    from app.documents.reconciliations import aging_fact

    quote = (
        "Across all order statuses, 23 unpaid invoices were due before 2030-02-28, "
        "totaling USD 45.50."
    )
    p = {"dataset_bound": True, "span_text": quote + " Of these 3 were OPEN.", "source_id": "s4"}
    q = "How many unpaid invoices were late at the end of February 2030?"
    assert aging_fact(q, [p]) == [{"quote": quote, "text": quote, "cites": ["s4"]}]
    assert not aging_fact(q, [p, p])
    assert not aging_fact(q.replace("2030", "2029"), [p])
    assert not aging_fact(q.replace("unpaid", "retail"), [p])
    assert not aging_fact(q, [{**p, "dataset_bound": False}])
    assert not aging_fact("How many OPEN invoices were late?", [p])
