"""Ask every frozen v3 case once, as its reader, in the chat's normal (auto) mode; save the
stream, the reopened citations and the latency per case. Three cases run at a time.

Usage (from backend/): PYTHONPATH=. python ../docs/data/eval-v3/run.py OUT_DIR CREDENTIALS
A case is retried only when the model gateway was unavailable (logged); no other retry.
"""

import concurrent.futures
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
CASES = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))


def login(c: httpx.Client, who: str) -> str:
    e = f"{who}@niletech.example"
    body = dict(tenant="niletech", email=e, password=creds[e])
    return c.post("/api/v1/auth/login", json=body).raise_for_status().json()["access_token"]


def one(case: dict) -> None:
    target = out / f"{case['id']}.json"
    if target.exists():
        return
    with httpx.Client(base_url="http://127.0.0.1:8000/", timeout=600, trust_env=False) as c:
        for attempt in range(1, 4):
            token = login(c, case["reader"])
            start = time.monotonic()
            a = ask(c, token, case["question"])
            latency = round((time.monotonic() - start) * 1000)
            frames = [dict(event=f.event, data=f.data) for f in a.frames]
            if not any(f["data"].get("code") == "model_unavailable" for f in frames):
                break
            print(case["id"], "model unavailable, retry", attempt, flush=True)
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
        done = a.done if a.of("done") else {}
        result = dict(id=case["id"], reader=case["reader"], run=a.run_id, status=a.status_code,
                      handler=None, outcome=done.get("outcome"), abstention=done.get("abstention"),
                      latency_ms=latency, attempts=attempt, opened=opened, frames=frames)
        target.write_text(json.dumps(result, ensure_ascii=False, default=str))
        print(case["id"], case["reader"], a.status_code, done.get("outcome"), len(opened), latency, flush=True)


with concurrent.futures.ThreadPoolExecutor(3) as pool:
    list(pool.map(one, CASES))
