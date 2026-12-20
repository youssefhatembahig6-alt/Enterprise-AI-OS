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
