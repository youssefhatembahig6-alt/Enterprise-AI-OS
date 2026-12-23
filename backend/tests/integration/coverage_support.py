"""The controlled documents for plan PR 7: named reports, budget coverage, procedures and
conflicting role assignments, on real PostgreSQL and Qdrant with the fake model.

Synthetic text in the formats of the demo corpus. ``finance-reader`` opens the documents of
``FINANCE`` and ``EVERYONE``; ``HIDDEN`` ones belong to one board member, so every test can
also assert that nothing about them, not even a title, reaches anyone else."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.integration.conftest import DbHarness, login
from tests.integration.document_support import (
    UPLOADER,
    auth,
    corpus_doc,
    upload_body,
    wait_status,
)

EVERYONE, FINANCE, HIDDEN = "hr-leave-policy", "finance-q1-commentary", "board-minutes"
QUARTERS = ("2025-Q3", "2025-Q4", "2026-Q1", "2026-Q2")
Pair = tuple[int, int]


def budget(
    department: str, pairs: list[Pair], *, year: int = 2026, currency: str = "USD", head: str = ""
) -> str:
    """A department's budget record as the corpus writes it. ``pairs``: (allocated, spent)
    for each quarter of the fiscal year."""

    quarters = [q.replace("2026", str(year)).replace("2025", str(year - 1)) for q in QUARTERS]
    allocated, spent = sum(a for a, _ in pairs), sum(s for _, s in pairs)
    listed = "; ".join(
        f"{q} {currency} {a:,}.00 / {currency} {s:,}.00"
        for q, (a, s) in zip(quarters, pairs, strict=True)
    )
    return (
        f"# {department} budget and spend FY{year}\n\n{head}"
        f"FY{year} runs from {year - 1}-07-01 to {year}-06-30. Allocated budget {currency}"
        f" {allocated:,}.00. Approved expenses {currency} {spent:,}.00,"
        f" {100 * spent / allocated:.1f}% of the allocation. Rejected {currency} 11,250.00.\n\n"
        f"By quarter, allocated then approved: {listed}.\n\n"
        "Spend is counted by expense date. Allocations are budgets, not cash.\n"
    )


# Nine departments: more than one ordinary search returns. Engineering has the audited
# figures; the others are changed, and no department is over for the whole year.
WITHIN = [(200_000, 150_000), (210_000, 160_000), (190_000, 120_000), (205_000, 170_000)]
DEPARTMENTS: dict[str, list[Pair]] = {
    "Engineering": [(229_350, 118_271), (138_968, 111_963), (270_237, 155_176), (41_873, 96_094)],
    "Finance": [(90_000, 40_000), (80_000, 60_000), (31_400, 52_650), (99_000, 70_000)],
    "HR": [(20_150, 61_730), (120_000, 50_000), (90_000, 45_000), (85_000, 30_000)],
    "Operations": [(150_000, 90_000), (44_100, 73_900), (52_300, 88_450), (160_000, 70_000)],
    "Sales": [(61_000, 84_500), (190_000, 100_000), (170_000, 90_000), (150_000, 65_000)],
    "Customer Support": [(33_000, 47_800), (95_000, 40_000), (88_000, 35_000), (29_500, 41_250)],
    "Legal": WITHIN,
    "Executive Management": [(a + 7_000, s) for a, s in WITHIN],
    # Exactly on its allocation in 2025-Q4: not over it.
    "Marketing": [(75_000, 74_999), (68_000, 68_000), (71_000, 40_000), (90_000, 55_000)],
}
OVER = {
    "Engineering": ["2026-Q2"],
    "Finance": ["2026-Q1"],
    "HR": ["2025-Q3"],
    "Operations": ["2025-Q4", "2026-Q1"],
    "Sales": ["2025-Q3"],
    "Customer Support": ["2025-Q3", "2026-Q2"],
}

Q3_REPORT = """# NileTech — Quarterly Sales Report, Q3 2026

Period: 1 July 2026 \u2013 30 September 2026 · Prepared by: Sales Operations · Currency: USD

## 1. Executive summary

NileTech closed Q3 2026 with total revenue of $119,354,905.00 from 220 orders, reaching 101.6% of the combined quarterly target of $117,500,000.00. Revenue grew +25.6% compared with Q3 2025 but was -8.0% against the very strong Q2 2026.

## 2. Revenue by region

| Region | Q3 total | Q3 target |
|---|---|---|
| EMEA | $36,434,372.00 | $34,500,000.00 |
| Gulf | $31,244,510.00 | $29,000,000.00 |
"""
Q2_REPORT = Q3_REPORT.replace("Q3 2026", "Q2 2026").replace("$119,354,905.00", "$88,410,377.00")
JUNE_REPORT = """# June 2026 management report

Prepared for the management meeting. Period: June 2026. Currency: USD.

Total sales in June 2026 were $41,208,615.00 from 97 orders. The meeting asked for a forecast.
"""
FORECAST = """# Q3 2026 sales forecast report

Forecast revenue for Q3 2026 is $131,000,000.00. It is a projection, not a result.
"""

ACCESS_PROCEDURE = """# Data Room and Site Access Procedure

**Owner:** Operations Manager
**Version:** 1.0, effective 2026-08-01

## Requests

- Staff request access in the Operations portal at least **48 hours** in advance.
  The Operations Manager approves or rejects the request.
- Vendor engineers need a NileTech sponsor, a signed confidentiality agreement and an
  approved request. They are escorted at all times.
- Emergency access (Severity 1 incidents only) may be granted by the on-duty shift lead.

## On site

- Badge in and out individually; no tailgating.
- Visitors sign the paper log at the entrance as well as badging in.
"""
DOOR_PROCEDURE = """# Data room door procedure

The data room door opens with a badge. Badge in and out individually. Nobody may hold the
data room door open. Photos inside the data room need written approval.
"""

LEADERSHIP = """# NileTech leadership team

The leadership team as published on 2026-06-30:

- Chief Executive Officer: Sultan AlHammadi, Dubai office. Sultan AlHammadi leads the function from the DXB office.
- Chief Financial Officer: Hamdan AlMansoori, Dubai office. Hamdan AlMansoori leads the function from the DXB office.
- Chief Financial Officer: Ziad Bakr, Alexandria office. Ziad Bakr leads the function from the ALX office.
- Chief Operating Officer: Yasmin Hafez, Cairo office. Yasmin Hafez leads the function from the CAI office.
"""
HIDDEN_CFO = """# Confidential succession note

Chief Financial Officer: Karim Shaheen, appointed by the board. The CFO change is not public.
"""

DOCS: dict[str, tuple[str, str, str]] = {
    **{
        f"budget-{name}": (FINANCE, f"{name} budget and spend FY2026", budget(name, pairs))
        for name, pairs in DEPARTMENTS.items()
    },
    # Another fiscal year, over in one of its quarters: outside an FY2026 question.
    "budget-2025": (
        FINANCE,
        "Legal budget and spend FY2025",
        budget("Legal", [(50_000, 71_111), *WITHIN[1:]], year=2025),
    ),
    # Over its allocation, and readable by one board member only.
    "budget-hidden": (
        HIDDEN,
        "Treasury budget and spend FY2026",
        budget("Treasury", [(13_000, 77_777), *WITHIN[1:]]),
    ),
    "q3-report": (FINANCE, "NileTech Sales Report Q3 2026", Q3_REPORT),
    "q2-report": (FINANCE, "NileTech Sales Report Q2 2026", Q2_REPORT),
    "june-report": (FINANCE, "June 2026 management report", JUNE_REPORT),
    "forecast": (FINANCE, "Q3 2026 sales forecast report", FORECAST),
    "access": (EVERYONE, "Data Room and Site Access Procedure", ACCESS_PROCEDURE),
    "door": (EVERYONE, "Data room door procedure", DOOR_PROCEDURE),
    "leadership": (EVERYONE, "NileTech leadership team", LEADERSHIP),
    "hidden-cfo": (HIDDEN, "Confidential succession note", HIDDEN_CFO),
}
# Never shown to anyone but the board member: titles, names and figures of HIDDEN documents.
SECRETS = ("Treasury", "77,777", "succession", "Karim Shaheen")


def add(
    client: TestClient, db: DbHarness, who: str, title: str, body: str, token: str | None = None
) -> str:
    """Uploads one document with the permissions of the corpus document ``who``."""

    file = "".join(c if c.isalnum() else "-" for c in title.lower()) + ".md"
    doc: dict[str, Any] = {**corpus_doc(who), "title": title, "file": file}
    response = client.post(
        "/api/v1/documents",
        json=upload_body(db, doc, data=body.encode()),
        headers=auth(token or login(client, db, UPLOADER[doc["tenant"]])),
    )
    assert response.status_code == 202, response.text
    return str(response.json()["document_id"])


def seed(
    client: TestClient, db: DbHarness, docs: dict[str, tuple[str, str, str]]
) -> dict[str, str]:
    token = login(client, db, UPLOADER["niletech"])  # once: signing in is slow on purpose
    ids = {key: add(client, db, *doc, token=token) for key, doc in docs.items()}
    for document_id in ids.values():
        wait_status(db, document_id, {"ready"})
    return ids
