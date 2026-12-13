"""Read-only comparison on a disposable unified replica.

Pipe questions.tsv on stdin in the API container. This measures retrieval of the
original question (before any chat translation). It never sends the answer key
to the gateway. Keep the output private. No human acceptance is implied.
"""

import csv
import hashlib
import json
import sys
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.db.engine import create_app_engine, tenant_transaction
from app.documents import access, ranking, reconciliations, store
from app.documents.answers import significant_terms
from app.documents.ingest import collection_name
from app.documents.qdrant import Hit, QdrantClient, SparseVector
from app.fixtures import load_foundation
from app.reporting import store as runs
from app.reporting.model_client import build_model_client


def reader(row: dict[str, str]) -> str:
    department = row["department"]
    if department == "finance" and row["sources"] == "deny":
        return "denied-reader"
    short = "support" if department == "customer-support" else department.split("-")[0]
    return short + "-reader"


def compare(rows: list[dict[str, str]]) -> None:
    s = get_settings()
    if s.model_mode.value != "gateway":
        raise SystemExit("A real gateway is required")
    model = build_model_client(s)
    q = QdrantClient(s.qdrant_url)
    engine = create_app_engine(s.database_url.get_secret_value())
    tenant = load_foundation().tenants["niletech"]
    collection = collection_name(s, model)
    for i in range(0, len(rows), 8):
        batch = rows[i : i + 8]
        vectors = model.embed_text([row["question"] for row in batch])
        for row, v in zip(batch, vectors, strict=True):
            user = tenant.users[reader(row)].id
            question = row["question"]
            with tenant_transaction(engine, tenant.id, user) as conn:
                eligible = access.eligible(conn, user)
                info = (
                    runs.dataset_info(conn, user)
                    if reconciliations.compares_bounds(question)
                    else None
                )
            bounds = (
                (info["first_date"], info["invoice_snapshot"])
                if info and info["first_date"]
                else None
            )
            dense: list[Hit] = []
            hybrid: list[Hit] = []
            if eligible.point_ids:
                flt = access.search_filter(tenant.id, eligible.point_ids)
                dense = q.query_dense(collection, v.dense, flt, 60)
                hybrid = q.query_hybrid(
                    collection,
                    v.dense,
                    SparseVector(list(v.sparse), list(v.sparse.values())),
                    flt,
                    60,
                    80,
                )
            with tenant_transaction(engine, tenant.id, user) as conn:
                chunks = store.load_chunks(conn, [UUID(h.point_id) for h in dense + hybrid])
                variants = {
                    "dense": dense[:5],
                    "hybrid": hybrid[:5],
                    "lexical": ranking.select(
                        question, dense, chunks, eligible, significant_terms, bounds, 5, []
                    ),
                    "combined": ranking.select(
                        question, dense, chunks, eligible, significant_terms, bounds, 5, hybrid
                    ),
                }
                result: dict[str, Any] = {"id": hashlib.sha256(question.encode()).hexdigest()}
                for key, hits in variants.items():
                    labels = []
                    for hit in hits:
                        chunk = chunks[UUID(hit.point_id)]
                        doc = store.load_document(conn, chunk.document_id)
                        if (
                            doc is None
                            or chunk.point_id not in eligible.point_ids
                            or doc.active_generation != chunk.generation
                            or not access.can_read(conn, user, doc.id).allowed
                        ):
                            raise RuntimeError("permission or generation changed during replay")
                        label = doc.title.partition("]")[0].split("/")
                        labels.append(
                            label[1]
                            if doc.title.startswith("[") and len(label) == 3
                            else str(doc.id)
                        )
                    result[key] = labels
                print(json.dumps(result), flush=True)


if __name__ == "__main__":
    compare(list(csv.DictReader(sys.stdin, delimiter="\t")))
