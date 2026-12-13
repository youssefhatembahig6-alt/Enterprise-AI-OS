"""Check every draft case against the live sources and access, fill SQL expectations, and
write questions.tsv and review.md. Read-only: no question is asked of the application."""

import csv
import json
import re
import subprocess
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

from cases import CASES

HERE = Path(__file__).parent
texts = {}
for line in (HERE / "corpus-text.txt").read_text(encoding="utf-8").splitlines():
    head, _, body = line.partition(" :: ")
    title = re.sub(r" \{[^}]*\}$", "", head)
    texts[title] = body
access = json.loads((HERE / "access.json").read_text())
SQL_READERS = {"finance.reader"}  # readers holding the Sales report reader role, minus denied
MONTHS = "January February March April May June July August September October November December".split()


def sql(query: str) -> list[str]:
    out = subprocess.run(
        ["docker", "exec", "eaios-postgres-1", "psql", "-U", "postgres", "-d", "eaios", "-tA",
         "-F", "\t", "-c", f"BEGIN READ ONLY; {query}; COMMIT;"],
        capture_output=True, text=True, check=True, env={"DOCKER_CONTEXT": "default", "PATH": "/usr/bin:/bin"},
    ).stdout
    rows = [r for r in out.splitlines() if r and r not in ("BEGIN", "COMMIT")]
    return rows[0].split("\t")


def money(value: str) -> str:
    d = Decimal(value).quantize(Decimal("0.01"))
    whole = f"{int(d):,}"
    return re.escape(whole) + r"(?:\.\d\d)?|" + re.escape(f"{d / Decimal(1_000_000):.1f}") + r"\s?M"


def fill(pattern: str, values: list[str]) -> str:
    def one(m: re.Match[str]) -> str:
        v = values[int(m.group(1))]
        kind = m.group(2)
        if kind == "int":
            return v
        if kind == "text":
            return re.escape(v)
        if kind == "month":
            return MONTHS[int(v) - 1]
        if kind == "pct":
            p = Decimal(v)
            return rf"{p:.1f}\s?%|{p:.0f}\s?%"
        return f"(?:{money(v)})"

    return re.sub(r"\{v(\d+)(?::(\w+))?\}", one, pattern)


problems, rows = [], []
for cid, cat, lang, reader, question, expect, patterns, sources, ground in CASES:
    visible = set(access.get(reader, []))
    if sources == ["SQL"]:
        if expect == "answer":
            if reader not in SQL_READERS:
                problems.append(f"{cid}: {reader} cannot run sales reports")
            values = sql(ground)
            patterns = [fill(p, values) for p in patterns]
            truth = " | ".join(values)
        else:
            truth = "-"
            if reader in SQL_READERS:
                problems.append(f"{cid}: {reader} CAN run sales reports, so refusal is wrong")
    else:
        for s in sources:
            if s not in texts:
                problems.append(f"{cid}: no document titled {s!r}")
        if expect in ("answer", "absent"):
            hidden = [s for s in sources if s not in visible]
            if hidden:
                problems.append(f"{cid}: {reader} cannot open {hidden}")
            union = " ".join(texts.get(s, "") for s in sources)
            for g in ground:
                if not re.search(g, union):
                    problems.append(f"{cid}: ground {g!r} not in sources")
            truth = " / ".join(ground)
        else:
            shown = [s for s in sources if s in visible]
            if shown:
                problems.append(f"{cid}: {reader} CAN open {shown}, so refusal is wrong")
            truth = "-"
    for p in patterns:
        re.compile(p)
    rows.append(dict(id=cid, category=cat, language=lang, reader=reader, expect=expect,
                     question=question, answer_patterns=" && ".join(patterns),
                     sources=" ; ".join(sources), ground=truth))

if problems:
    print("\n".join(problems))
    sys.exit(1)
with (HERE / "questions.tsv").open("w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter="\t")
    w.writeheader()
    w.writerows(rows)
print(len(rows), "cases;", dict(Counter(r["category"] for r in rows)), dict(Counter(r["language"] for r in rows)),
      dict(Counter(r["reader"] for r in rows)), dict(Counter(r["expect"] for r in rows)))
