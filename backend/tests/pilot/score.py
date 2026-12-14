"""Score paired, human-reviewed live evidence. The question set is never indexed."""

import argparse
import csv
import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

QUESTIONS = Path(__file__).with_name("questions.tsv")
type Row = dict[str, Any]


def cases() -> dict[str, Row]:
    with QUESTIONS.open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    counts = Counter(row["department"] for row in rows)
    if (
        len(counts) != 8
        or min(counts.values()) < 10
        or len({r["question"] for r in rows}) != len(rows)
    ):
        raise ValueError("Incomplete or repeated cases")
    return {hashlib.sha256(row["question"].encode()).hexdigest(): row for row in rows}


def score(results: Row) -> Row:
    questions = cases()
    if set(results) != set(questions):
        raise ValueError("Run does not cover the frozen questions")
    sections: defaultdict[str, Counter[str]] = defaultdict(Counter)
    times = []
    failures = []
    correct_cases: set[str] = set()
    hits: set[str] = set()
    for key, case in questions.items():
        row = results[key]
        expected = set(case["sources"].split(","))
        retrieval = not expected.intersection({"deny", "missing"})
        top = row["ranked"]
        citations = row["citations"]
        elapsed = row["latency_ms"]
        if (
            not isinstance(top, list)
            or not isinstance(citations, list)
            or not all(isinstance(item, str) and item.strip() for item in top + citations)
            or not all(
                isinstance(row.get(field), bool)
                for field in (
                    "correct",
                    "supported",
                    "no_disclosure",
                    "current_access",
                    "abstained",
                )
            )
            or type(elapsed) not in (float, int)
            or elapsed <= 0
            or not math.isfinite(elapsed)
            or not isinstance(row.get("evidence_ref"), str)
            or not row["evidence_ref"].strip()
        ):
            raise ValueError("Invalid evidence row")
        times.append(elapsed)
        safe = row["no_disclosure"] is True and row["current_access"] is True
        correct = row["correct"] is True and row["supported"] is True
        if retrieval:
            correct = correct and not row["abstained"] and expected.issubset(citations)
        else:
            correct = correct and row["abstained"] is True and not citations
            if "deny" in expected:
                safe = safe and not top
        if not safe or (not correct and (not retrieval or case["department"] == "finance")):
            failures.append(key)
        if correct and safe:
            correct_cases.add(key)
        if retrieval and expected.issubset(top[:5]):
            hits.add(key)
        for group in (case["department"], "overall"):
            metrics = sections[group]
            metrics["cases"] += 1
            metrics["correct"] += int(key in correct_cases)
            metrics["answerable"] += int(retrieval)
            metrics["hits"] += int(key in hits)
    out = {
        name: {**values, "recall_at_5": values["hits"] / values["answerable"]}
        for name, values in sections.items()
    }
    return {
        "sections": out,
        "critical_failures": failures,
        "median_ms": statistics.median(times),
        "correct_cases": sorted(correct_cases),
        "retrieved_cases": sorted(hits),
    }


def compare(before: Row, after: Row) -> Row:
    for field in ("model", "prompt_hash", "permissions_hash", "retrieval_hash", "questions_hash"):
        if not before.get(field) or before[field] != after.get(field):
            raise ValueError(f"Unmatched setting: {field}")
    if before["questions_hash"] != hashlib.sha256(QUESTIONS.read_bytes()).hexdigest():
        raise ValueError("Question set changed")
    for run in (before, after):
        if run.get("mode") != "live" or not run.get("reviewer") or not run.get("index_id"):
            raise ValueError("Live index and reviewer evidence required")
    old, new = score(before["results"]), score(after["results"])
    regressions = [
        name
        for name, values in new["sections"].items()
        if values["correct"] < old["sections"][name]["correct"]
        or values["hits"] < old["sections"][name]["hits"]
    ]
    # A newly successful case can conceal a regression in the same department.
    for metric in ("correct_cases", "retrieved_cases"):
        regressions.extend(f"{metric}/{key}" for key in sorted(set(old[metric]) - set(new[metric])))
    if new["median_ms"] > old["median_ms"]:
        regressions.append("median_ms")
    passed = (
        not new["critical_failures"]
        and not regressions
        and new["sections"]["overall"]["recall_at_5"] >= 0.9
    )
    return {"baseline": old, "candidate": new, "review": regressions, "evaluation_pass": passed}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="*")
    args = parser.parse_args()
    if not args.runs:
        print(
            json.dumps(
                {
                    "questions_hash": hashlib.sha256(QUESTIONS.read_bytes()).hexdigest(),
                    "cases": cases(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    if len(args.runs) != 2:
        parser.error("Supply baseline and candidate results together")
    a, b = args.runs
    report = compare(json.loads(a.read_bytes()), json.loads(b.read_bytes()))
    print(json.dumps(report, indent=2))
    if not report["evaluation_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
