"""Ask every frozen case of questions.tsv once, as its reader, in the chat's normal (auto)
mode, and save the stream, the reopened citations and the latency per case.

Usage (from backend/): PYTHONPATH=. python ../docs/data/eval-v2/run.py OUT_DIR CREDENTIALS
A case is retried only when the model gateway was unavailable (logged); no other retry.
"""

import csv
import json
import sys
import time
from pathlib import Path

import httpx

from tests.integration.report_support import ask, auth

HERE = Path(__file__).parent
out = Path(sys.argv[1])
creds = json.loads(Path(sys.argv[2]).read_bytes())["niletech"]
out.mkdir(parents=True, exist_ok=True)


def login(c: httpx.Client, who: str) -> str:
    e = f"{who}@niletech.example"
    body = dict(tenant="niletech", email=e, password=creds[e])
    return c.post("/api/v1/auth/login", json=body).raise_for_status().json()["access_token"]


rows = list(csv.DictReader((HERE / "questions.tsv").open(encoding="utf-8"), delimiter="\t"))
with httpx.Client(base_url="http://127.0.0.1:8000/", timeout=600, trust_env=False) as c:
    for row in rows:
        target = out / f"{row['id']}.json"
        if target.exists():
            continue
        for attempt in range(1, 4):
            token = login(c, row["reader"])
            start = time.monotonic()
            a = ask(c, token, row["question"])
            latency = round((time.monotonic() - start) * 1000)
            frames = [dict(event=f.event, data=f.data) for f in a.frames]
            if not any(f["data"].get("code") == "model_unavailable" for f in frames):
                break
            print(row["id"], "model unavailable, retry", attempt, flush=True)
            time.sleep(30)
        opened = []
        for f in a.of("citation"):
            d = f.data
            if d.get("evidence_id"):
                r = c.get(f"/api/v1/evidence/{d['evidence_id']}", headers=auth(token))
                opened.append(dict(cid=d.get("citation_id"), kind="sql", status=r.status_code,
                                   sql=r.json().get("executed_sql") if r.status_code == 200 else None))
            else:
                r = c.get(f"/api/v1/runs/{a.run_id}/citations/{d['citation_id']}", headers=auth(token))
                j = r.json() if r.status_code == 200 else {}
                opened.append(dict(cid=d.get("citation_id"), kind="document", status=r.status_code,
                                   title=j.get("title") or d.get("title"), quote=j.get("quote")))
        result = dict(id=row["id"], reader=row["reader"], run=a.run_id, status=a.status_code,
                      outcome=a.done.get("outcome"), abstention=a.done.get("abstention"),
                      latency_ms=latency, attempts=attempt, opened=opened, frames=frames)
        target.write_text(json.dumps(result, ensure_ascii=False, default=str))
        print(row["id"], row["reader"], a.status_code, a.done.get("outcome"), len(opened), latency, flush=True)
