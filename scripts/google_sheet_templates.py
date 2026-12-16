"""Write importable, read-only demo inputs without touching Google or the originals."""

import argparse
import csv
import json
from pathlib import Path


def export(tables: Path, output: Path) -> None:
    output.mkdir(exist_ok=True, parents=True)
    departments = {}
    for line in (tables / "departments.jsonl").read_text().splitlines():
        dept = json.loads(line)
        departments[dept["id"]] = dept["name"]
    for tab, table, amount, basis in (
        ("Targets", "sales_targets", "target_amount", "unverified"),
        ("Budgets", "budgets", "allocated_amount", "allocated"),
    ):
        with (output / f"{tab}.csv").open("x", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(
                ["record_id", "period_start", "period_end", "group", "amount", "currency", "basis"]
            )
            for line in (tables / f"{table}.jsonl").read_text().splitlines():
                row = json.loads(line)
                group = row["region"] if tab == "Targets" else departments[row["department_id"]]
                writer.writerow(
                    [
                        row["id"],
                        row["period_start"],
                        row["period_end"],
                        group,
                        row[amount],
                        row["currency"],
                        basis,
                    ]
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("tables", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.tables, args.output)
