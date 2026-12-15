"""Two synthetic documents with independently revocable grants, real storage and replay."""

import json
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.reporting.model_client import FakeModelClient
from tests.integration.conftest import disposable_database, document_settings, login, owner_exec
from tests.integration.document_support import auth, corpus_doc, upload, wait_status
from tests.integration.report_support import ask, replay

NORTH = "Northern shipment count was 11."
TOTAL = "Company shipment count was 40."


def draft(messages: list[dict[str, str]]) -> str:
    ids = dict(
        re.findall(r'<source id="([^"]+)"[^>]*>\n(.*?)\n</source>', messages[1]["content"], re.S)
    )
    first, second = [
        next(k for k, body in ids.items() if quote in body) for quote in (NORTH, TOTAL)
    ]
    return json.dumps(
        {
            "answerable": True,
            "sentences": [
                {
                    "text": "11 divided by 40 is 27.5%.",
                    "cites": [first, second],
                    "quote": NORTH,
                    "calc": {
                        "op": "divide",
                        "args": ["11", "40"],
                        "result": "27.5%",
                        "support": {second: TOTAL},
                    },
                }
            ],
        }
    )


@pytest.mark.parametrize("stage", ["publication", "replay"])
def test_denominator_access_required(
    stage: str, stub_http_url: str, qdrant_url: str, tmp_path: Path
) -> None:
    with disposable_database(seed=True) as db:
        settings = document_settings(
            db, stub_http_url, qdrant_url, str(tmp_path), "calc" + uuid.uuid4().hex[:8]
        )
        with TestClient(create_app(settings)) as client:
            state = client.app.state  # type: ignore[attr-defined]
            wf = state.report_runner.documents_workflow
            try:
                first, second = [
                    upload(
                        client,
                        db,
                        {**corpus_doc(template), "title": title, "file": title + ".md"},
                        data=body.encode(),
                    )
                    for template, title, body in [
                        ("hr-leave-policy", "Northern shipments", NORTH),
                        (
                            "finance-q1-commentary",
                            "Company shipments",
                            TOTAL + " Other records are pending.",
                        ),
                    ]
                ]
                for doc in (first, second):
                    wait_status(db, doc, {"ready"})
                tenant = db.foundation.tenants["niletech"]

                def revoke() -> None:
                    owner_exec(
                        db,
                        "DELETE FROM group_memberships WHERE group_id = :g AND user_id = :u",
                        {
                            "g": tenant.groups["finance-team"].id,
                            "u": tenant.users["finance-reader"].id,
                        },
                    )

                def before(name: str, _state: Any) -> None:
                    if stage == "publication" and name == "publish":
                        revoke()

                wf.deps.before_node = before
                wf.deps.model = FakeModelClient({"answer": [draft]})
                token = login(client, db, "niletech/finance-reader")
                stream = ask(
                    client,
                    token,
                    "What share of the company shipment count was the northern shipment count?",
                    mode="documents",
                )
                if stage == "replay":
                    assert stream.done["outcome"] == "published", stream.raw[-800:]
                    citations = stream.of("citation")
                    assert [c.data["document_id"] for c in citations] == [first, second]
                    assert [c.data["quote"] for c in citations] == [NORTH, TOTAL]
                    assert stream.of("token")[0].data["citations"] == ["c1", "c2"]
                    path = f"/api/v1/runs/{stream.run_id}"
                    for cid in ("c1", "c2"):
                        assert (
                            client.get(f"{path}/citations/{cid}", headers=auth(token)).status_code
                            == 200
                        )
                    revoke()
                    assert client.get(path, headers=auth(token)).json()["result"] is None
                    assert (
                        client.get(f"{path}/citations/c2", headers=auth(token)).status_code == 404
                    )
                    stream = replay(client, token, str(stream.run_id))
                assert not stream.of("token") and not stream.of("citation")
                assert "27.5%" not in stream.raw
                assert [e.data["code"] for e in stream.of("error")] == ["access_revoked"], (
                    stream.raw[-800:]
                )
            finally:
                state.documents._qdrant.delete_collection(wf.collection())
