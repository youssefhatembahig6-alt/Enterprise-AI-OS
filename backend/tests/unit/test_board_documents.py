"""Small synthetic source excerpts, independent of tenant document contents."""

from app.reporting.board_documents import department_sections


def test_staffing_and_attendance_reconcile_and_omit_private_text() -> None:
    docs = {
        "staffing-a": (
            "A profile",
            "As of 2026-06-30 A has 4 employees: 2 full-time, 1 part-time and 1 contract. Private name.",
        ),
        "staffing-b": (
            "B profile",
            "As of 2026-06-30 B has 5 employees: 2 full-time, 1 part-time and 1 contract.",
        ),
        "attendance-h1": (
            "Days",
            "6 attendance records: 3 present, 2 remote and 1 leave days. A 3 / 2 / 1, 40 hours",
        ),
        "leave-a": (
            "Requests",
            "A leave summary\nFY2026: 3 requests, approved annual leave 4 days and approved sick leave 1 days. 1 pending",
        ),
        "office-a": (
            "Office profile",
            "4 employees are based here: Private name. Open vacancies in Cairo: 2",
        ),
    }
    staff, attendance, leave, office = department_sections(docs)
    assert staff.metrics["Employees"] == "4"
    assert staff.sources == ["A profile"]
    assert attendance.rows == [["A", "3", "2", "1"]]
    assert leave.rows == [["A", "3", "4", "1", "1"]]
    assert office.rows == [["Cairo", "4", "2"]]
    assert "Private name" not in str([staff, attendance, leave, office])
    assert not department_sections(
        {
            "attendance-h1": (
                "Days",
                docs["attendance-h1"][1].replace("6 attendance", "7 attendance"),
            )
        }
    )


def test_committee_measures_are_plans() -> None:
    (priorities,) = department_sections(
        {"priorities": ("Committee", "| 1 | Expansion | Lead | Hire two |")}
    )
    assert priorities.rows == [["Expansion", "Lead", "Hire two"]]
    assert priorities.metrics == {"Priorities": "1", "Accountable leads": "1"}
    assert not priorities.chart


def test_engineering_support_and_legal_counts_name_no_customer_or_contract() -> None:
    docs = {
        "line-a": (
            "Line A register",
            "Alpha product line register. It records 2 generations: NIL-0001 Enterprise, "
            "NIL-0002 Standard, NIL-0003 Enterprise.",
        ),
        "support-gulf": (
            "Gulf summary",
            "5 accounts are recorded in sales region GULF. Countries: AE 3, EG 2. 1 of them "
            "are outside the region. Acme Trading is the largest.",
        ),
        "support-bad": (
            "Broken summary",
            "6 accounts are recorded in sales region EUROPE. Countries: AE 3, EG 2. 1 of them",
        ),
        "contract-1": (
            "Agreement with Acme",
            "Customer Agreement — Acme Trading. Liability is uncapped. 30 days' written notice. "
            "Payment NET_60.",
        ),
        "contract-2": (
            "NDA with Beta",
            "Nda — Beta LLC. Liability capped at 100,000. 90 days' written notice. NET_30.",
        ),
    }
    portfolio, coverage, review = department_sections(docs)
    assert (portfolio.board, portfolio.rows) == ("engineering", [["Alpha", "3", "2", "2"]])
    # The second summary does not add up (6 accounts, 5 by country), so it is left out.
    assert (coverage.board, coverage.rows) == ("support", [["GULF", "5", "3", "2", "1"]])
    assert review.board == "legal"
    assert review.rows == [["Customer", "1", "1", "1", "1"], ["NDA", "1", "0", "0", "0"]]
    assert review.metrics["Documents"] == "2"
    shown = str([portfolio.rows, coverage.rows, review.rows, review.metrics, coverage.metrics])
    assert "Acme" not in shown and "Beta" not in shown
