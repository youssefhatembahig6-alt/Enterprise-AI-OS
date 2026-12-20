"""Read approved department summaries through current document permissions."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, text

from app.documents.access import eligible
from app.reporting.approved_editions import EDITIONS
from app.schemas.boards import BoardName, BoardSection
from app.tenancy.config import pack_enabled

type Edition = tuple[str, str]  # source label and canonical text
type Editions = dict[str, Edition]


def readable(conn: Connection, user: UUID, department: str | None) -> Editions:
    if not pack_enabled(conn, "documents"):
        return {}
    allowed = eligible(conn, user).candidates
    ids = [
        d.id
        for d in allowed.values()
        if d.source == "upload"
        and d.department in ("sales", "hr", "executive-management", "operations")
        and (d.department != "operations" or department == "operations")
    ]
    if not ids:
        return {}
    # No raw HR records or arbitrary uploads. The current, searchable version must
    # match an approved edition. A duplicate copy counts once.
    rows = conn.execute(
        text("""
        SELECT d.id, d.current_version, v.text_sha256, v.canonical_text
        FROM documents d JOIN document_versions v ON v.document_id=d.id
          AND v.version=d.current_version
        WHERE d.id=ANY(:ids) AND v.status='ready' AND v.text_sha256=ANY(:hashes)
        ORDER BY d.id
    """),
        {"ids": ids, "hashes": list(EDITIONS)},
    )
    result: Editions = {}
    for row in rows:
        doc = allowed[row.id]
        dept, key = EDITIONS[row.text_sha256]
        if doc.department != dept or doc.current_version != row.current_version:
            continue
        if hashlib.sha256(row.canonical_text.encode()).hexdigest() != row.text_sha256:
            continue
        result[key] = (f"{doc.title} · v{doc.current_version}", row.canonical_text)
    return result


def _matrix(
    board: BoardName,
    title: str,
    period: str,
    note: str,
    columns: list[str],
    entries: list[tuple[str, list[int], str]],
) -> BoardSection:
    ordered = sorted(entries, key=lambda e: (-e[1][0], e[0]))
    return BoardSection(
        board=board,
        title=title,
        period=period,
        note=note,
        metrics={
            key: str(sum(vals[i] for _, vals, _ in ordered)) for i, key in enumerate(columns[1:])
        },
        columns=columns,
        rows=[[label, *map(str, vals)] for label, vals, _ in ordered],
        sources=list(dict.fromkeys(src for _, _, src in ordered)),
        chart=list(range(1, len(columns))),
    )


def department_sections(docs: Editions) -> list[BoardSection]:
    groups: dict[str, list[tuple[str, list[int], str]]] = defaultdict(list)
    sections: list[BoardSection] = []
    for key, (source, body) in sorted(docs.items()):
        if key.startswith("staffing-"):
            m = re.search(
                r"As of 2026-06-30 (.+?) has (\d+) employees: (\d+) full-time, (\d+) "
                r"part-time and (\d+) contract",
                body,
            )
            if m:
                values = list(map(int, m.groups()[1:]))
                if values[0] == sum(values[1:]):
                    groups["staff"].append((m[1], values, source))
        elif key.startswith("leave-"):
            dept = body.split(" leave summary")[0]
            for fy, requests, annual, sick, pending in re.findall(
                r"(FY\d{4}): (\d+) requests, approved annual leave (\d+) days and "
                r"approved sick leave (\d+) days\. (\d+) pending",
                body,
            ):
                groups[fy].append((dept, list(map(int, [requests, annual, sick, pending])), source))
        elif key.startswith("attendance-"):
            rows = re.findall(r"([A-Za-z ]+) (\d+) / (\d+) / (\d+), [\d.]+ hours", body)
            check = re.search(
                r"(\d+) attendance records.*?: (\d+) present, (\d+) remote and (\d+) leave days",
                body,
            )
            vals = [(name.strip(), [int(a), int(b), int(c)], source) for name, a, b, c in rows]
            totals = [sum(numbers[i] for _, numbers, _ in vals) for i in range(3)]
            if check and vals and [sum(totals), *totals] == list(map(int, check.groups())):
                groups["attendance"] = vals
        elif key.startswith("office-"):
            office = re.search(
                r"(\d+) employees are based here:.*?Open vacancies in ([^:]+): (\d+)", body, re.S
            )
            if office:
                groups["offices"].append((office[2], [int(office[1]), int(office[3])], source))
        elif key.startswith("targets-"):
            target = _targets(source, body)
            if target:
                sections.append(target)
        elif key == "priorities":
            priorities = [
                list(row)
                for row in re.findall(
                    r"^\| \d+ \| ([^|]+) \| ([^|]+) \| ([^|]+) \|",
                    body.replace("**", "").replace("`", ""),
                    re.M,
                )
            ]
            if priorities:
                sections.append(
                    BoardSection(
                        board="executive",
                        title="Strategic priorities",
                        period="H1 2027",
                        note="Committee targets only. Actual progress is not recorded "
                        "in this brief.",
                        metrics={
                            "Priorities": str(len(priorities)),
                            "Accountable leads": str(len({r[1] for r in priorities})),
                        },
                        columns=["Priority", "Owner", "Measure by June 30"],
                        rows=priorities,
                        sources=[source],
                    )
                )
        elif key == "decision":
            decision = _decision(source, body)
            if decision:
                sections.append(decision)
    for group, title, period, columns, note in [
        (
            "staff",
            "Workforce",
            "2026-06-30",
            ["Department", "Employees", "Full-time", "Part-time", "Contract"],
            "Headcount across the staffing profiles you can read.",
        ),
        (
            "attendance",
            "Attendance",
            "H1 2026",
            ["Department", "Present days", "Remote days", "Leave days"],
            "Recorded employee days, January through June.",
        ),
        (
            "FY2026",
            "Leave requests",
            "FY2026",
            ["Department", "Requests", "Annual days", "Sick days", "Pending"],
            "Requests by start date. Days include approved leave only.",
        ),
        (
            "FY2025",
            "Leave requests",
            "FY2025",
            ["Department", "Requests", "Annual days", "Sick days", "Pending"],
            "Requests by start date. Days include approved leave only.",
        ),
        (
            "offices",
            "Office staffing",
            "2026-06-30",
            ["Office", "Employees", "Open vacancies"],
            "Staff and vacancies at the offices covered by your sources.",
        ),
    ]:
        if group in groups:
            sections.append(
                _matrix(
                    "operations" if group == "offices" else "hr",
                    title,
                    period,
                    note,
                    columns,
                    groups[group],
                )
            )
    return sections


def _decision(source: str, body: str) -> BoardSection | None:
    clean = body.replace("**", "")
    budget = re.search(r"Budget: USD ([\d.]+) million for the first (\d+) months", clean)
    seats = re.search(r"Open a (\d+)-person", clean)
    risks = re.search(r"Risks\s+([^\n]+)", clean)
    if not (budget and seats and risks):
        return None
    rows = [
        line[2:]
        for line in clean.splitlines()
        if line.startswith(("- First hires:", "- Review point:"))
    ]
    return BoardSection(
        board="executive",
        title="Riyadh expansion",
        period="Q2 2027",
        note=risks[1],
        metrics={
            "Approved budget": f"{Decimal(budget[1]) * 1000000:.2f}",
            "Months": budget[2],
            "Planned roles": seats[1],
        },
        currency="USD",
        columns=["Milestone", "Plan"],
        rows=[line.split(": ", 1) for line in rows],
        sources=[source],
    )


def _targets(source: str, body: str) -> BoardSection | None:
    m = re.search(
        r"(\d+) representative targets for (\d{4}-\d\d)-\d\d to [\d-]+, USD ([\d,.]+) in total",
        body,
    )
    rows = re.findall(r"([A-Z_]+) (\d+) targets, USD ([\d,.]+), largest USD ([\d,.]+)", body)
    if not m or not rows:
        return None
    amounts = [
        [name.replace("_", " "), amount.replace(",", ""), n, largest.rstrip(".").replace(",", "")]
        for name, n, amount, largest in rows
    ]
    if sum(Decimal(r[1]) for r in amounts) != Decimal(m[3].replace(",", "")) or sum(
        int(r[2]) for r in amounts
    ) != int(m[1]):
        return None
    return BoardSection(
        board="sales",
        title="Regional targets",
        period=body.split()[0],
        currency="USD",
        note="Targets only. Their accounting basis is unspecified, so attainment is unavailable.",
        metrics={
            "Target value": m[3].replace(",", ""),
            "Assignments": m[1],
            "Regions": str(len(rows)),
        },
        columns=["Region", "Target value", "Assignments", "Largest target"],
        chart=[1, 2, 3],
        rows=sorted(amounts, key=lambda r: Decimal(r[1]), reverse=True),
        sources=[source],
    )
