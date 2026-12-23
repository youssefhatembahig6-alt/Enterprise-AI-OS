"""A large, mixed document corpus for the Files listing (audit BUG-005), written straight
to PostgreSQL: no object storage, parsing or index is involved, because the listing reads
none of them.

``seed_files`` is deterministic for a given ``seed``. It draws every property that the
listing or an access decision reads independently, so a few hundred records cover the
combinations: classifications, department and country rules, allow and deny grants to users
and groups, unset sharing, dataset-derived documents, connector sources in every state,
several versions, each ingestion status, imported orders, and deleted records.

``python -m tests.integration.files_listing_support`` measures ``GET /api/v1/documents`` with
this corpus on a disposable database, with the same environment variables as the integration
tests. It calls only the public API, so the same file measures an older revision too."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import random
import statistics
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, event, text

from app.main import create_app
from app.security.policy import CLASSIFICATIONS
from tests.integration.conftest import (
    DbHarness,
    disposable_database,
    document_settings,
    login,
)

START = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
PENDING = ("queued", "parsing", "indexing")


@dataclass
class SeededFiles:
    """What was written, by kind, so a test can show that each kind is present."""

    ids: list[UUID] = field(default_factory=list)
    deleted: set[UUID] = field(default_factory=set)
    inactive_resource: set[UUID] = field(default_factory=set)
    unshared: set[UUID] = field(default_factory=set)
    pending: set[UUID] = field(default_factory=set)
    failed: set[UUID] = field(default_factory=set)
    dataset: set[UUID] = field(default_factory=set)
    orders: set[UUID] = field(default_factory=set)
    connector: set[UUID] = field(default_factory=set)
    several_versions: set[UUID] = field(default_factory=set)


def _sources(conn: Connection, db: DbHarness, slug: str, rng: random.Random) -> dict[str, UUID]:
    """One connector source per state that changes whether its permissions are current."""

    tenant = db.foundation.tenants[slug]
    users = {u.key: u.id for u in tenant.users.values()}
    groups = {g.key: g.id for g in tenant.groups.values()}
    now = datetime.now(UTC)
    fresh, stale = now - timedelta(minutes=5), now - timedelta(days=400)
    wanted = {
        "drive_current": ("google_drive", "active", True, fresh, "operator", None),
        "drive_stale": ("google_drive", "active", True, stale, "operator", None),
        "drive_paused": ("google_drive", "paused", True, fresh, "operator", None),
        "drive_unverified": ("google_drive", "active", False, fresh, "operator", None),
        "drive_disconnected": ("google_drive", "active", True, fresh, "google_oauth", 1),
        "github_current": ("github", "active", True, fresh, "operator", None),
        "folder_current": ("local_folder", "active", True, None, "operator", None),
        "folder_paused": ("local_folder", "paused", True, None, "operator", None),
    }
    out: dict[str, UUID] = {}
    for key, (kind, status, current, verified, auth_mode, generation) in wanted.items():
        out[key] = UUID(int=rng.getrandbits(128), version=4)
        conn.execute(
            text(
                "INSERT INTO connector_sources (id, tenant_id, kind, name, external_root,"
                " department, classification, allowed_countries, status, permissions_current,"
                " last_verified_sync_at, auth_mode, connection_generation, owner_user_id)"
                " VALUES (:id, :t, :kind, :name, :root, 'finance', 'internal', ARRAY['*'],"
                " :status, :current, :verified, :auth, :gen, :owner)"
            ),
            {
                "id": out[key],
                "t": tenant.id,
                "kind": kind,
                "name": key,
                "root": f"files-listing/{key.replace('_', '-')}"
                if kind == "github"
                else str(out[key]),
                "status": status,
                "current": current,
                "verified": verified,
                "auth": auth_mode,
                "gen": generation,
                "owner": users["finance-reader"] if kind == "local_folder" else None,
            },
        )
    conn.execute(
        text(
            "INSERT INTO external_accounts (tenant_id, provider, login, user_id)"
            " VALUES (:t, 'github', 'files-listing-reader', :u)"
        ),
        {"t": tenant.id, "u": users["sales-reader"]},
    )
    conn.execute(
        text(
            "INSERT INTO github_collaborators (tenant_id, source_id, login, permission)"
            " VALUES (:t, :s, 'files-listing-reader', 'pull')"
        ),
        {"t": tenant.id, "s": out["github_current"]},
    )
    for key in ("folder_current", "folder_paused"):
        conn.execute(
            text("INSERT INTO source_grants (tenant_id, source_id, group_id) VALUES (:t, :s, :g)"),
            {"t": tenant.id, "s": out[key], "g": groups["finance-team"]},
        )
    conn.execute(
        text(
            "INSERT INTO external_group_links (tenant_id, provider, external_email, group_id)"
            " VALUES (:t, 'google', 'files-listing@example.test', :g)"
        ),
        {"t": tenant.id, "g": groups["finance-team"]},
    )
    return out


def seed_files(
    db: DbHarness, slug: str, count: int, *, deleted: int = 0, seed: int = 5, text_kb: int = 4
) -> SeededFiles:
    """Write ``count`` live and ``deleted`` deleted documents for one tenant."""

    rng = random.Random(f"{slug}:{seed}")
    tenant = db.foundation.tenants[slug]
    users = [u.id for u in tenant.users.values()]
    groups = {g.key: g.id for g in tenant.groups.values()}
    departments = sorted({u.department for u in tenant.users.values() if u.department})
    dataset = tenant.resources["sales-reporting"].id if slug == "niletech" else None
    made = SeededFiles()
    rows: dict[str, list[dict[str, Any]]] = {
        k: [] for k in ("resources", "grants", "documents", "versions", "generations")
    }
    orders: list[dict[str, Any]] = []
    group_grants: list[dict[str, Any]] = []
    body = "مرحبا The quarterly review was approved by the owner of the process. " * (15 * text_kb)
    elements = json.dumps(
        [{"type": "text", "text": body[i : i + 400]} for i in range(0, 4000, 400)]
    )

    with db.owner_engine.begin() as conn:
        sources = _sources(conn, db, slug, rng) if slug == "niletech" else {}
        for i in range(count + deleted):
            doc = UUID(int=rng.getrandbits(128), version=4)
            gone = i >= count
            made.ids.append(doc)
            department = rng.choice(departments)
            derived = dataset is not None and rng.random() < 0.12
            # A derived document needs its own grant and the dataset's. Half of them pass
            # the first check for finance, so the second one decides.
            finance = derived and rng.random() < 0.5
            unshared = not finance and rng.random() < 0.06
            inactive = not gone and i % 40 == 7
            source_key = (
                rng.choice(sorted(sources))
                if sources and not finance and rng.random() < 0.2
                else None
            )
            # Batches share a time, as one bulk import does, so the id decides their order.
            created = START + timedelta(minutes=i // 4)
            if gone:
                made.deleted.add(doc)
            if inactive:
                made.inactive_resource.add(doc)
            if unshared:
                made.unshared.add(doc)
            if source_key:
                made.connector.add(doc)
            rows["resources"].append(
                {
                    "id": doc,
                    "t": tenant.id,
                    "ref": f"upload:{doc}",
                    "title": f"File {i:04d} ملف",
                    "cls": rng.choice(CLASSIFICATIONS),
                    "dept": department,
                    "restricted": rng.random() < 0.3,
                    "countries": rng.choice([["*"], ["*"], ["*"], ["EG"], ["SA", "EG"], ["SA"]]),
                    "state": "unknown" if unshared else "verified",
                    "status": "deleted" if gone or inactive else "active",
                    "source": sources[source_key] if source_key else None,
                }
            )
            team = groups.get(f"{department}-team")
            seen: set[tuple[Any, ...]] = set()
            for _ in range(rng.choice([0, 1, 1, 2, 3])):
                kind = rng.random()
                grant: tuple[str, UUID | None, UUID | None]
                if kind < 0.45:
                    grant = ("allow", None, groups["all-staff"])
                elif kind < 0.7 and team is not None:
                    grant = ("allow", None, team)
                elif kind < 0.85:
                    grant = ("allow", rng.choice(users), None)
                elif kind < 0.95:
                    grant = ("deny", rng.choice(users), None)
                else:
                    grant = ("deny", None, rng.choice(sorted(groups.values())))
                action = "dataset.query" if rng.random() < 0.05 else "resource.read"
                if (*grant, action) not in seen:
                    seen.add((*grant, action))
                    rows["grants"].append(
                        {
                            "t": tenant.id,
                            "r": doc,
                            "e": grant[0],
                            "u": grant[1],
                            "g": grant[2],
                            "a": action,
                        }
                    )
            if source_key and source_key.startswith("drive") and rng.random() < 0.6:
                member = rng.choice(users)
                group_grants.append(
                    {"t": tenant.id, "r": doc, "u": member, "g": groups["finance-team"]}
                )
            if finance:
                rows["resources"][-1].update(
                    dept="finance", cls="internal", restricted=False, countries=["*"]
                )
                rows["grants"] = [g for g in rows["grants"] if g["r"] != doc]
                rows["grants"].append(
                    {
                        "t": tenant.id,
                        "r": doc,
                        "e": "allow",
                        "u": None,
                        "g": groups["finance-team"],
                        "a": "resource.read",
                    }
                )
            if derived:
                made.dataset.add(doc)
            latest = rng.choice([1, 1, 1, 2, 3])
            if latest > 1:
                made.several_versions.add(doc)
            status = rng.choice(["ready"] * 8 + [*PENDING, "failed", "needs_ocr"])
            # The last complete generation keeps serving while a newer version is processed.
            serving = latest if status == "ready" else (latest - 1 or None)
            if status in PENDING:
                made.pending.add(doc)
            elif status != "ready":
                made.failed.add(doc)
            rows["documents"].append(
                {
                    "t": tenant.id,
                    "id": doc,
                    "source": source_key.split("_")[0] if source_key else "upload",
                    "title": f"File {i:04d} ملف",
                    "v": latest,
                    "active": serving,
                    "at": created,
                    "gone": created + timedelta(days=1) if gone else None,
                    "dataset": dataset if derived else None,
                }
            )
            # Newest first, so the order of the reply cannot come from the insert order.
            for version in range(latest, 0, -1):
                current = version == latest
                state = status if current else "ready"
                parsed = state in ("ready", "indexing")
                digest = hashlib.sha256(f"{doc}:{version}".encode()).hexdigest()
                rows["versions"].append(
                    {
                        "t": tenant.id,
                        "d": doc,
                        "v": version,
                        "f": f"file-{i:04d}-v{version}.md",
                        "n": 1000 + i,
                        "sha": digest,
                        "key": f"{tenant.id}/{doc}/{version}",
                        "status": state,
                        "code": {"failed": "empty_document", "needs_ocr": "needs_ocr"}.get(state),
                        "message": "The file has no readable text."
                        if state in ("failed", "needs_ocr")
                        else None,
                        "text": body if parsed else None,
                        "tsha": digest if parsed else None,
                        "elements": elements if parsed else None,
                        "parser": "markdown" if parsed else None,
                        "notes": json.dumps({"pages": version} if parsed else {}),
                        "at": created + timedelta(minutes=version),
                    }
                )
            if serving is not None:
                rows["generations"].append({"t": tenant.id, "d": doc, "g": serving, "v": serving})
            if slug == "niletech" and rng.random() < 0.08:
                made.orders.add(doc)
                imported = rng.choice(["imported", "conflict", "invalid"])
                orders.append(
                    {
                        "t": tenant.id,
                        "d": doc,
                        "v": latest,
                        "status": imported,
                        "n": 12 if imported == "imported" else 0,
                        "s": START.date() if imported == "imported" else None,
                        "e": (START + timedelta(days=30)).date()
                        if imported == "imported"
                        else None,
                        "c": "USD" if imported == "imported" else None,
                        "m": None if imported == "imported" else "Order numbers already exist.",
                    }
                )

        conn.execute(
            text(
                "INSERT INTO resources (id, tenant_id, kind, external_ref, title, classification,"
                " department, department_restricted, allowed_countries, permission_state, status,"
                " source_id) VALUES (:id, :t, 'document', :ref, :title, :cls, :dept, :restricted,"
                " :countries, :state, :status, :source)"
            ),
            rows["resources"],
        )
        conn.execute(
            text(
                "INSERT INTO resource_grants (tenant_id, resource_id, user_id, group_id, effect,"
                " action) VALUES (:t, :r, :u, :g, :e, :a)"
            ),
            rows["grants"],
        )
        if group_grants:
            conn.execute(
                text(
                    "INSERT INTO drive_group_grants (tenant_id, resource_id, user_id, group_id,"
                    " external_email) VALUES (:t, :r, :u, :g, 'files-listing@example.test')"
                ),
                group_grants,
            )
        conn.execute(
            text(
                "INSERT INTO documents (tenant_id, id, source, title, current_version,"
                " active_generation, created_at, deleted_at, required_dataset_id) VALUES (:t, :id,"
                " CASE :source WHEN 'drive' THEN 'google_drive' WHEN 'folder' THEN 'local_folder'"
                " ELSE :source END, :title, :v, :active, :at, :gone, :dataset)"
            ),
            rows["documents"],
        )
        conn.execute(
            text(
                "INSERT INTO document_versions (tenant_id, document_id, version, filename,"
                " media_type, byte_size, byte_sha256, storage_key, status, error_code,"
                " error_message, canonical_text, text_sha256, elements, parser, parse_notes,"
                " created_at) VALUES (:t, :d, :v, :f, 'text/markdown', :n, :sha, :key, :status,"
                " :code, :message, :text, :tsha, CAST(:elements AS jsonb), :parser,"
                " CAST(:notes AS jsonb), :at)"
            ),
            rows["versions"],
        )
        conn.execute(
            text(
                "INSERT INTO document_generations (tenant_id, document_id, generation, version,"
                " status, chunker, embed_model, collection, chunk_count, activated_at)"
                " VALUES (:t, :d, :g, :v, 'active', 'test', 'fake', 'none', 1, now())"
            ),
            rows["generations"],
        )
        if orders:
            conn.execute(
                text(
                    "INSERT INTO sales_upload_imports (tenant_id, document_id, version, status,"
                    " order_count, period_start, period_end, currency, message)"
                    " VALUES (:t, :d, :v, :status, :n, :s, :e, :c, :m)"
                ),
                orders,
            )
    with db.owner_engine.begin() as conn:
        for table in ("resources", "resource_grants", "documents", "document_versions"):
            conn.exec_driver_sql(f"ANALYZE {table}")
    return made


def reset_files(db: DbHarness, slug: str) -> None:
    """Remove the documents and sources of a tenant of this disposable database."""

    tenant = {"t": db.foundation.tenants[slug].id}
    with db.owner_engine.begin() as conn:
        for statement in (
            "DELETE FROM sales_upload_imports WHERE tenant_id = :t",
            "DELETE FROM resources WHERE tenant_id = :t AND kind = 'document'",
            "DELETE FROM connector_sources WHERE tenant_id = :t",
            "DELETE FROM external_accounts WHERE tenant_id = :t",
            "DELETE FROM external_group_links WHERE tenant_id = :t",
        ):
            conn.execute(text(statement), tenant)


@contextmanager
def counted_statements() -> Iterator[list[str]]:
    """Every SQL statement any engine of this process sends while the block runs."""

    sent: list[str] = []

    def note(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        sent.append(statement)

    event.listen(Engine, "before_cursor_execute", note)
    try:
        yield sent
    finally:
        event.remove(Engine, "before_cursor_execute", note)


def main() -> None:
    options = argparse.ArgumentParser(description="Measure the Files listing.")
    options.add_argument("--documents", type=int, default=440)
    options.add_argument("--repeat", type=int, default=20)
    options.add_argument("--users", default="finance-reader,hr-reader,finance-admin,access-admin")
    args = options.parse_args()
    logging.disable(logging.INFO)
    unused = "http://127.0.0.1:9"  # the listing uses neither the index nor file storage
    with disposable_database() as db, TemporaryDirectory() as folder:
        seed_files(db, "niletech", args.documents, deleted=args.documents // 10)
        seed_files(db, "isolation-test", args.documents // 8, deleted=5)
        settings = document_settings(db, unused, unused, folder, "files_listing")
        with TestClient(create_app(settings)) as client:
            for user in args.users.split(","):
                headers = {
                    "Authorization": f"Bearer {login(client, db, f'niletech/{user}')}",
                }
                took: list[float] = []
                for attempt in range(args.repeat + 1):
                    with counted_statements() as sent:
                        started = time.perf_counter()
                        response = client.get("/api/v1/documents", headers=headers)
                        elapsed = time.perf_counter() - started
                    assert response.status_code == 200, response.text
                    if attempt:  # the first request opens the connection
                        took.append(elapsed)
                with counted_statements() as signed_in:
                    client.get("/api/v1/me", headers=headers)
                took.sort()
                result = {
                    "user": user,
                    "stored": args.documents,
                    "listed": len(response.json()),
                    "bytes": len(response.content),
                    # The corpus is the same in every run, so equal hashes are equal replies.
                    "sha256": hashlib.sha256(response.content).hexdigest()[:16],
                    "statements": len(sent) - len(signed_in),
                    "sign_in_statements": len(signed_in),
                    "requests": len(took),
                    "median_s": round(statistics.median(took), 3),
                    "p95_s": round(took[math.ceil(0.95 * len(took)) - 1], 3),
                    "min_s": round(took[0], 3),
                    "max_s": round(took[-1], 3),
                }
                print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
