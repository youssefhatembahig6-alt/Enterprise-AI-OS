"""Document, version, generation, chunk, job and answer-source persistence.

All functions run inside ``tenant_transaction`` (row-level security). Callers decide
authorization before calling; this module only enforces data invariants.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text


@dataclass(frozen=True, slots=True)
class Permissions:
    classification: str
    department: str
    department_restricted: bool
    allowed_countries: tuple[str, ...]
    # (effect, user_id or None, group_id or None)
    grants: tuple[tuple[str, UUID | None, UUID | None], ...]


@dataclass(frozen=True, slots=True)
class VersionRow:
    tenant_id: UUID
    document_id: UUID
    version: int
    filename: str
    media_type: str
    byte_size: int
    byte_sha256: str
    storage_key: str
    status: str
    error_code: str | None
    error_message: str | None
    canonical_text: str | None
    text_sha256: str | None
    parser: str | None
    parse_notes: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    elements: list[dict[str, Any]] | None = None
    # M5: where the bytes came from (repository/commit/path/blob, or local path), immutable.
    source_revision: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class DocumentRow:
    id: UUID
    tenant_id: UUID
    title: str
    source: str
    current_version: int
    active_generation: int | None
    deleted_at: datetime | None
    created_by: UUID | None
    created_at: datetime
    department: str
    classification: str
    permission_state: str
    resource_status: str
    required_dataset_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ChunkRow:
    point_id: UUID
    document_id: UUID
    version: int
    generation: int
    ordinal: int
    text: str
    prefix: str
    char_start: int
    char_end: int
    page: int | None
    heading_path: list[str]
    element_type: str


_DOC_SELECT = """
    SELECT d.id, d.tenant_id, d.title, d.source, d.current_version, d.active_generation,
           d.deleted_at, d.created_by, d.created_at, r.department, r.classification,
           r.permission_state, r.status AS resource_status, d.required_dataset_id
      FROM documents d JOIN resources r ON r.tenant_id = d.tenant_id AND r.id = d.id
"""


def _doc(row: Any) -> DocumentRow:
    return DocumentRow(
        id=row.id,
        tenant_id=row.tenant_id,
        title=row.title,
        source=row.source,
        current_version=row.current_version,
        active_generation=row.active_generation,
        deleted_at=row.deleted_at,
        created_by=row.created_by,
        created_at=row.created_at,
        department=row.department,
        classification=row.classification,
        permission_state=row.permission_state,
        resource_status=row.resource_status,
        required_dataset_id=row.required_dataset_id,
    )


def _insert_job(
    conn: Connection, tenant_id: UUID, document_id: UUID, version: int, kind: str
) -> UUID:
    job_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO ingestion_jobs (id, tenant_id, document_id, version, kind, status)"
            " VALUES (:id, :t, :d, :v, :k, 'pending')"
        ),
        {"id": job_id, "t": tenant_id, "d": document_id, "v": version, "k": kind},
    )
    return job_id


def _write_grants(conn: Connection, tenant_id: UUID, resource_id: UUID, perms: Permissions) -> None:
    conn.execute(
        text("DELETE FROM resource_grants WHERE resource_id = :r AND action = 'resource.read'"),
        {"r": resource_id},
    )
    for effect, user_id, group_id in perms.grants:
        conn.execute(
            text(
                "INSERT INTO resource_grants"
                " (tenant_id, resource_id, user_id, group_id, effect, action)"
                " VALUES (:t, :r, :u, :g, :e, 'resource.read')"
            ),
            {"t": tenant_id, "r": resource_id, "u": user_id, "g": group_id, "e": effect},
        )


def create_document(
    conn: Connection,
    *,
    tenant_id: UUID,
    title: str,
    filename: str,
    media_type: str,
    byte_size: int,
    byte_sha256: str,
    storage_key_for: Any,
    permissions: Permissions | None,
    unknown_department: str,
    created_by: UUID | None,
    source: str = "upload",
    document_id: UUID | None = None,
    source_revision: dict[str, Any] | None = None,
    required_dataset_id: UUID | None = None,
) -> tuple[UUID, UUID, str]:
    """Create the protected resource, its grants, the document, version 1 and its
    ingestion job, all in the caller's transaction. Permissions are therefore saved
    before any job can be dispatched. ``permissions=None`` stores the resource with
    ``permission_state = 'unknown'`` (most restrictive values), which no content
    action can pass until permissions are set."""

    document_id = document_id or uuid.uuid4()
    p = permissions
    conn.execute(
        text(
            """
            INSERT INTO resources (id, tenant_id, kind, external_ref, title, classification,
                department, department_restricted, allowed_countries, permission_state)
            VALUES (:id, :t, 'document', :ref, :title, :cls, :dept, :restricted, :countries, :state)
            """
        ),
        {
            "id": document_id,
            "t": tenant_id,
            "ref": f"{source}:{document_id}",
            "title": title,
            "cls": p.classification if p else "restricted",
            "dept": p.department if p else unknown_department,
            "restricted": p.department_restricted if p else True,
            "countries": list(p.allowed_countries) if p else ["ZZ"],
            "state": "verified" if p else "unknown",
        },
    )
    if p:
        _write_grants(conn, tenant_id, document_id, p)
    conn.execute(
        text(
            "INSERT INTO documents (tenant_id, id, source, title, current_version, created_by,"
            " required_dataset_id) VALUES (:t, :id, :source, :title, 1, :u, :dataset)"
        ),
        {
            "t": tenant_id,
            "id": document_id,
            "source": source,
            "title": title,
            "u": created_by,
            "dataset": required_dataset_id,
        },
    )
    key = storage_key_for(document_id, 1)
    _insert_version(
        conn,
        tenant_id,
        document_id,
        1,
        filename,
        media_type,
        byte_size,
        byte_sha256,
        key,
        created_by,
        source_revision,
    )
    job_id = _insert_job(conn, tenant_id, document_id, 1, "ingest")
    return document_id, job_id, key


def _insert_version(
    conn: Connection,
    tenant_id: UUID,
    document_id: UUID,
    version: int,
    filename: str,
    media_type: str,
    byte_size: int,
    byte_sha256: str,
    key: str,
    created_by: UUID | None,
    source_revision: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        text(
            """
            INSERT INTO document_versions (tenant_id, document_id, version, filename, media_type,
                byte_size, byte_sha256, storage_key, status, created_by, source_revision)
            VALUES (:t, :d, :v, :f, :m, :n, :sha, :key, 'queued', :u, CAST(:rev AS jsonb))
            """
        ),
        {
            "t": tenant_id,
            "d": document_id,
            "v": version,
            "f": filename,
            "m": media_type,
            "n": byte_size,
            "sha": byte_sha256,
            "key": key,
            "u": created_by,
            "rev": json.dumps(source_revision, sort_keys=True) if source_revision else None,
        },
    )


def add_version(
    conn: Connection,
    *,
    tenant_id: UUID,
    document_id: UUID,
    filename: str,
    media_type: str,
    byte_size: int,
    byte_sha256: str,
    storage_key_for: Any,
    created_by: UUID | None,
    source_revision: dict[str, Any] | None = None,
) -> tuple[int, UUID, str]:
    row = conn.execute(
        text(
            "SELECT current_version FROM documents WHERE id = :d AND deleted_at IS NULL FOR UPDATE"
        ),
        {"d": document_id},
    ).one()
    version = int(row.current_version) + 1
    key = storage_key_for(document_id, version)
    _insert_version(
        conn,
        tenant_id,
        document_id,
        version,
        filename,
        media_type,
        byte_size,
        byte_sha256,
        key,
        created_by,
        source_revision,
    )
    conn.execute(
        text(
            "UPDATE documents SET current_version = :v, updated_at = clock_timestamp()"
            " WHERE id = :d"
        ),
        {"v": version, "d": document_id},
    )
    return version, _insert_job(conn, tenant_id, document_id, version, "ingest"), key


# How long failed-upload cleanup waits for an unsettled transaction on the same document.
OUTCOME_LOCK_TIMEOUT = "5s"


def storage_key_committed(conn: Connection, document_id: UUID, key: str) -> bool:
    """Whether a committed version uses ``key``, for an upload attempt that failed and
    cannot tell if its ``add_version`` transaction committed (a lost COMMIT reply).

    ``add_version`` holds the document row lock until its transaction ends, so once this
    function has that lock the attempt is settled and the answer is final. Needs READ
    COMMITTED: the second statement must see what the lock waited for. Raises on a lock
    timeout; the caller must then assume the key is in use."""

    conn.execute(
        text("SELECT set_config('lock_timeout', :timeout, true)"),
        {"timeout": OUTCOME_LOCK_TIMEOUT},
    )
    conn.execute(text("SELECT 1 FROM documents WHERE id = :d FOR UPDATE"), {"d": document_id})
    return bool(
        conn.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM document_versions"
                " WHERE document_id = :d AND storage_key = :k)"
            ),
            {"d": document_id, "k": key},
        ).scalar_one()
    )


def job_state(conn: Connection, document_id: UUID, job_id: UUID) -> dict[str, Any] | None:
    """M8: one ingestion job of a document with its generation, the version's status and
    the document's active generation (and that generation's collection)."""

    row = conn.execute(
        text(
            """
            SELECT j.id, j.version, j.generation, j.status, j.attempts, j.kind,
                   g.status AS generation_status, g.collection, g.chunk_count,
                   d.active_generation,
                   (SELECT a.collection FROM document_generations a
                     WHERE a.document_id = d.id AND a.generation = d.active_generation)
                       AS active_collection,
                   v.status AS version_status, v.error_code, v.error_message
              FROM ingestion_jobs j
              JOIN documents d ON d.id = j.document_id
              JOIN document_versions v ON v.document_id = j.document_id AND v.version = j.version
              LEFT JOIN document_generations g
                     ON g.document_id = j.document_id AND g.generation = j.generation
             WHERE j.id = :j AND j.document_id = :d AND d.deleted_at IS NULL
            """
        ),
        {"j": job_id, "d": document_id},
    ).one_or_none()
    return dict(row._mapping) if row is not None else None


class VersionChanged(Exception):
    """M8: the document's current version is not the one the caller expected."""


def reindex(
    conn: Connection,
    tenant_id: UUID,
    document_id: UUID,
    *,
    expected_version: int | None = None,
    expected_byte_sha256: str | None = None,
) -> UUID:
    """Queue re-ingestion of the current version. With expectations, the document row is
    locked and the current version's number and raw-byte hash must match first; the job
    is pinned to that version, so a later upload cannot change what it embeds."""

    row = conn.execute(
        text(
            "SELECT current_version FROM documents WHERE id = :d AND deleted_at IS NULL FOR UPDATE"
        ),
        {"d": document_id},
    ).one()
    current = int(row.current_version)
    if expected_version is not None and current != expected_version:
        raise VersionChanged(f"current version is {current}")
    if expected_byte_sha256 is not None:
        version = load_version(conn, document_id, current)
        if version is None or version.byte_sha256 != expected_byte_sha256:
            raise VersionChanged("current content differs")
    return _insert_job(conn, tenant_id, document_id, current, "reindex")


def set_permissions(
    conn: Connection, tenant_id: UUID, document_id: UUID, perms: Permissions
) -> None:
    conn.execute(
        text(
            """
            UPDATE resources SET classification = :cls, department = :dept,
                   department_restricted = :restricted, allowed_countries = :countries,
                   permission_state = 'verified', updated_at = now()
             WHERE id = :id
            """
        ),
        {
            "cls": perms.classification,
            "dept": perms.department,
            "restricted": perms.department_restricted,
            "countries": list(perms.allowed_countries),
            "id": document_id,
        },
    )
    _write_grants(conn, tenant_id, document_id, perms)


def delete_document(conn: Connection, document_id: UUID) -> None:
    """Tombstone: the resource is marked deleted (bumping the policy epoch) and the
    document keeps ``deleted_at`` so a late ingestion retry cannot reactivate it."""

    conn.execute(
        text("UPDATE resources SET status = 'deleted', updated_at = now() WHERE id = :d"),
        {"d": document_id},
    )
    conn.execute(
        text(
            "UPDATE documents SET deleted_at = clock_timestamp(), updated_at = clock_timestamp()"
            " WHERE id = :d"
        ),
        {"d": document_id},
    )
    conn.execute(
        text(
            "UPDATE document_generations SET status = 'retired'"
            " WHERE document_id = :d AND status IN ('active', 'staging')"
        ),
        {"d": document_id},
    )


def load_document(conn: Connection, document_id: UUID) -> DocumentRow | None:
    row = conn.execute(text(_DOC_SELECT + " WHERE d.id = :d"), {"d": document_id}).one_or_none()
    return _doc(row) if row else None


def lock_document(conn: Connection, document_id: UUID) -> DocumentRow | None:
    """Lock the document row, then read it: the result is current for as long as the
    transaction runs. Ingestion always locks its job row first, then the document."""

    conn.execute(text("SELECT 1 FROM documents WHERE id = :d FOR UPDATE"), {"d": document_id})
    return load_document(conn, document_id)


def lock_documents(conn: Connection, document_ids: list[UUID]) -> dict[UUID, DocumentRow]:
    rows = conn.execute(
        text(_DOC_SELECT + " WHERE d.id = ANY(:ids) ORDER BY d.id FOR SHARE OF d"),
        {"ids": document_ids},
    ).all()
    return {r.id: _doc(r) for r in rows}


def list_documents(conn: Connection) -> list[DocumentRow]:
    """Every document that is not deleted, oldest first."""

    rows = conn.execute(
        text(_DOC_SELECT + " WHERE d.deleted_at IS NULL ORDER BY d.created_at, d.id")
    ).all()
    return [_doc(r) for r in rows]


def searchable_documents(conn: Connection) -> list[DocumentRow]:
    rows = conn.execute(
        text(
            _DOC_SELECT + " WHERE d.deleted_at IS NULL AND d.active_generation IS NOT NULL"
            " AND r.status = 'active'"
        )
    ).all()
    return [_doc(r) for r in rows]


def load_version(conn: Connection, document_id: UUID, version: int) -> VersionRow | None:
    row = conn.execute(
        text("SELECT * FROM document_versions WHERE document_id = :d AND version = :v"),
        {"d": document_id, "v": version},
    ).one_or_none()
    if row is None:
        return None
    return VersionRow(
        tenant_id=row.tenant_id,
        document_id=row.document_id,
        version=row.version,
        filename=row.filename,
        media_type=row.media_type,
        byte_size=row.byte_size,
        byte_sha256=row.byte_sha256,
        storage_key=row.storage_key,
        status=row.status,
        error_code=row.error_code,
        error_message=row.error_message,
        canonical_text=row.canonical_text,
        text_sha256=row.text_sha256,
        parser=row.parser,
        parse_notes=row.parse_notes or {},
        created_at=row.created_at,
        updated_at=row.updated_at,
        elements=row.elements,
        source_revision=row.source_revision,
    )


@dataclass(frozen=True, slots=True)
class VersionSummary:
    """What a document listing shows of a version: never its text or elements, which can
    be megabytes for a long file."""

    version: int
    filename: str
    status: str
    error_code: str | None
    error_message: str | None
    byte_size: int
    byte_sha256: str
    created_at: datetime
    parser: str | None
    parse_notes: dict[str, Any]


def version_summaries(
    conn: Connection, document_ids: list[UUID]
) -> dict[UUID, list[VersionSummary]]:
    """The versions of several documents in one statement, oldest version first."""

    out: dict[UUID, list[VersionSummary]] = {}
    if not document_ids:
        return out
    for row in conn.execute(
        text(
            "SELECT document_id, version, filename, status, error_code, error_message,"
            " byte_size, byte_sha256, created_at, parser, parse_notes"
            " FROM document_versions WHERE document_id = ANY(:ids)"
            " ORDER BY document_id, version"
        ),
        {"ids": document_ids},
    ).all():
        out.setdefault(row.document_id, []).append(
            VersionSummary(
                version=row.version,
                filename=row.filename,
                status=row.status,
                error_code=row.error_code,
                error_message=row.error_message,
                byte_size=row.byte_size,
                byte_sha256=row.byte_sha256,
                created_at=row.created_at,
                parser=row.parser,
                parse_notes=row.parse_notes or {},
            )
        )
    return out


def set_version_status(
    conn: Connection,
    document_id: UUID,
    version: int,
    status: str,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    conn.execute(
        text(
            "UPDATE document_versions SET status = :s, error_code = :c, error_message = :m,"
            " updated_at = clock_timestamp() WHERE document_id = :d AND version = :v"
        ),
        {"s": status, "c": error_code, "m": error_message, "d": document_id, "v": version},
    )


def set_canonical(
    conn: Connection,
    document_id: UUID,
    version: int,
    canonical: str,
    sha: str,
    parser: str,
    notes: dict[str, Any],
    elements: list[dict[str, Any]] | None = None,
) -> None:
    """Store a version's canonical text once; element spans are stored once too (also
    for versions parsed before elements were kept, provided the text hash matches)."""

    conn.execute(
        text(
            """
            UPDATE document_versions SET canonical_text = :txt, text_sha256 = :sha, parser = :p,
                   parse_notes = CAST(:notes AS jsonb), updated_at = clock_timestamp()
             WHERE document_id = :d AND version = :v AND canonical_text IS NULL
            """
        ),
        {
            "txt": canonical,
            "sha": sha,
            "p": parser,
            "notes": json.dumps(notes, sort_keys=True),
            "d": document_id,
            "v": version,
        },
    )
    if elements is not None:
        conn.execute(
            text(
                """
                UPDATE document_versions SET elements = CAST(:e AS jsonb)
                 WHERE document_id = :d AND version = :v AND elements IS NULL
                   AND text_sha256 = :sha
                """
            ),
            {"e": json.dumps(elements), "d": document_id, "v": version, "sha": sha},
        )


# -- generations and chunks ------------------------------------------------------------


def next_generation(conn: Connection, document_id: UUID) -> int:
    """A number no attempt has used before (generation rows are never deleted). The caller
    holds the document lock, so concurrent jobs of one document get different numbers."""

    value = conn.execute(
        text(
            "SELECT coalesce(max(generation), 0) + 1 FROM document_generations"
            " WHERE document_id = :d"
        ),
        {"d": document_id},
    ).scalar_one()
    return int(value)


def stage_generation(
    conn: Connection,
    tenant_id: UUID,
    document_id: UUID,
    generation: int,
    version: int,
    chunker: str,
    embed_model: str,
    collection: str,
) -> None:
    """Create a claim's staging generation, or record its chunker once the content is
    parsed. Only the claim that created a generation ever stages it."""

    status = conn.execute(
        text("SELECT status FROM document_generations WHERE document_id = :d AND generation = :g"),
        {"d": document_id, "g": generation},
    ).scalar_one_or_none()
    if status is not None and status != "staging":
        raise RuntimeError(f"generation {generation} is {status}, not staging")
    conn.execute(
        text("DELETE FROM document_chunks WHERE document_id = :d AND generation = :g"),
        {"d": document_id, "g": generation},
    )
    if status == "staging":  # the parsed content decides the chunker (code lines, M5)
        conn.execute(
            text(
                "UPDATE document_generations SET chunker = :c"
                " WHERE document_id = :d AND generation = :g AND chunker <> :c"
            ),
            {"c": chunker, "d": document_id, "g": generation},
        )
    if status is None:
        conn.execute(
            text(
                """
                INSERT INTO document_generations (tenant_id, document_id, generation, version,
                    status, chunker, embed_model, collection)
                VALUES (:t, :d, :g, :v, 'staging', :c, :e, :col)
                """
            ),
            {
                "t": tenant_id,
                "d": document_id,
                "g": generation,
                "v": version,
                "c": chunker,
                "e": embed_model,
                "col": collection,
            },
        )


def insert_chunks(conn: Connection, tenant_id: UUID, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        conn.execute(
            text(
                """
                INSERT INTO document_chunks (tenant_id, point_id, document_id, version, generation,
                    ordinal, text, prefix, char_start, char_end, page, heading_path, element_type,
                    content_sha256)
                VALUES (:t, :point_id, :document_id, :version, :generation, :ordinal, :text,
                    :prefix, :char_start, :char_end, :page, :heading_path, :element_type,
                    :content_sha256)
                """
            ),
            {"t": tenant_id, **row},
        )
    if rows:
        conn.execute(
            text(
                "UPDATE document_generations SET chunk_count = :n"
                " WHERE document_id = :d AND generation = :g"
            ),
            {"n": len(rows), "d": rows[0]["document_id"], "g": rows[0]["generation"]},
        )


def count_chunks(conn: Connection, document_id: UUID, generation: int) -> int:
    return int(
        conn.execute(
            text("SELECT count(*) FROM document_chunks WHERE document_id = :d AND generation = :g"),
            {"d": document_id, "g": generation},
        ).scalar_one()
    )


def activate_generation(
    conn: Connection, document_id: UUID, generation: int, version: int
) -> tuple[bool, str]:
    """Atomically switch the document's active generation. Refuses (returning a
    reason) if the document was deleted or a newer version superseded this one. Raises,
    so the caller's transaction keeps the current index, if ``generation`` is not staging."""

    doc = conn.execute(
        text("SELECT current_version, deleted_at FROM documents WHERE id = :d FOR UPDATE"),
        {"d": document_id},
    ).one()
    if doc.deleted_at is not None:
        return False, "deleted"
    if int(doc.current_version) != version:
        return False, "superseded"
    conn.execute(
        text(
            "UPDATE document_generations SET status = 'retired'"
            " WHERE document_id = :d AND status = 'active'"
        ),
        {"d": document_id},
    )
    activated = conn.execute(
        text(
            "UPDATE document_generations SET status = 'active', activated_at = clock_timestamp()"
            " WHERE document_id = :d AND generation = :g AND status = 'staging'"
        ),
        {"d": document_id, "g": generation},
    )
    if activated.rowcount != 1:
        raise RuntimeError(f"generation {generation} is not staging")
    conn.execute(
        text(
            "UPDATE documents SET active_generation = :g, updated_at = clock_timestamp()"
            " WHERE id = :d"
        ),
        {"g": generation, "d": document_id},
    )
    return True, "activated"


def fail_generation(conn: Connection, document_id: UUID, generation: int) -> None:
    """Close a staging generation for good and drop its chunk rows, which no answer can
    have cited. An active or retired generation is left alone."""

    failed = conn.execute(
        text(
            "UPDATE document_generations SET status = 'failed'"
            " WHERE document_id = :d AND generation = :g AND status = 'staging'"
        ),
        {"d": document_id, "g": generation},
    )
    if failed.rowcount:
        conn.execute(
            text("DELETE FROM document_chunks WHERE document_id = :d AND generation = :g"),
            {"d": document_id, "g": generation},
        )


def retired_generations(conn: Connection, document_id: UUID) -> list[tuple[int, str]]:
    """Generations whose Qdrant points may be deleted. Both statuses are final and only a
    staging generation can be activated, so a generation listed here can never start to
    serve, however late the deletion runs.

    Search follows ``documents.active_generation``, not the status. Before claims were
    fenced, a duplicate activation could leave that pointer on a generation it had just
    marked retired, so a live document's pointed-to generation is never listed."""

    rows = conn.execute(
        text(
            "SELECT g.generation, g.collection FROM document_generations g"
            " JOIN documents d ON d.tenant_id = g.tenant_id AND d.id = g.document_id"
            " WHERE g.document_id = :d AND g.status IN ('retired', 'failed')"
            " AND (d.deleted_at IS NOT NULL"
            "      OR g.generation IS DISTINCT FROM d.active_generation)"
        ),
        {"d": document_id},
    ).all()
    return [(r.generation, r.collection) for r in rows]


def active_point_ids(conn: Connection, document_ids: list[UUID]) -> list[UUID]:
    if not document_ids:
        return []
    rows = conn.execute(
        text(
            """
            SELECT c.point_id FROM document_chunks c
              JOIN documents d ON d.tenant_id = c.tenant_id AND d.id = c.document_id
                              AND c.generation = d.active_generation
             WHERE c.document_id = ANY(:ids) AND d.deleted_at IS NULL
             ORDER BY c.point_id
            """
        ),
        {"ids": document_ids},
    ).all()
    return [r.point_id for r in rows]


def table_neighbours(conn: Connection, tables: list[ChunkRow]) -> list[ChunkRow]:
    """The chunks next to each given table chunk (ordinal one before and after) that are
    parts of the same table: same document, generation and headings. A table split over
    two chunks ("BD1-BD3" and "BD4-BD5") is then read whole."""

    out: list[ChunkRow] = []
    for chunk in tables:
        rows = conn.execute(
            text(
                """
                SELECT point_id FROM document_chunks
                 WHERE document_id = :doc AND generation = :gen
                   AND ordinal IN (:before, :after) AND element_type = 'table'
                   AND heading_path = :headings
                """
            ),
            {
                "doc": chunk.document_id,
                "gen": chunk.generation,
                "before": chunk.ordinal - 1,
                "after": chunk.ordinal + 1,
                "headings": chunk.heading_path,
            },
        ).all()
        out += load_chunks(conn, [r.point_id for r in rows]).values()
    return out


_SENTENCE_ENDS = re.compile(r"[.!?\u061f\u3002:;][\"'\u201d\u2019)\]*_]*\s*$")


def _cut(first: ChunkRow, second: ChunkRow) -> bool:
    return (
        first.ordinal + 1 == second.ordinal
        and 0 <= second.char_start - first.char_end <= 1
        and not _SENTENCE_ENDS.search(first.text)
    )


def split_sentence(conn: Connection, chunk: ChunkRow) -> list[ChunkRow]:
    """The chunks before and after a prose chunk that hold the rest of its first or last
    sentence: a sentence longer than a chunk is cut at a space, and half of a rule is none."""

    if chunk.element_type in ("table", "code"):
        return []
    near = [
        c
        for c in chunks_between(
            conn, chunk.document_id, chunk.generation, max(chunk.ordinal - 1, 0), 3
        )
        if c.heading_path == chunk.heading_path and c.element_type == chunk.element_type
    ]
    return [c for c in near if _cut(chunk, c) or _cut(c, chunk)]


def budget_passages(conn: Connection, passages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Recover budget lines missed by top-k search, only in the exact authorized versions."""
    result: list[dict[str, Any]] = []
    seen = {str(p["point_id"]) for p in passages}
    documents = {p["document_id"]: p for p in passages}
    for doc, passage in documents.items():
        rows = conn.execute(
            text(
                "SELECT point_id, char_start, char_end, page, heading_path,"
                " substr(text, char_length(coalesce(prefix, '')) + 1) AS body"
                " FROM document_chunks WHERE document_id = :doc AND version = :version"
                " AND generation = :generation AND text ILIKE '%budget%' ORDER BY ordinal LIMIT 16"
            ),
            {
                "doc": UUID(str(doc)),
                "version": passage["version"],
                "generation": passage["generation"],
            },
        ).all()
        for row in rows:
            if str(row.point_id) not in seen:
                result.append(
                    {
                        **passage,
                        "point_id": str(row.point_id),
                        "char_start": row.char_start,
                        "char_end": row.char_end,
                        "page": row.page,
                        "heading_path": list(row.heading_path or []),
                        "span_text": row.body,
                    }
                )
    return result


def document_heads(
    conn: Connection, generations: list[tuple[UUID, int]], chunks: int = 2
) -> dict[UUID, str]:
    """The opening text (first ``chunks`` chunks) of each (document, generation), where a
    document states its title, status and dates. Only for documents whose passages the
    caller has already been authorized to read: the same document and generation."""

    out: dict[UUID, str] = {}
    for document_id, generation in dict.fromkeys(generations):
        rows = conn.execute(
            text(
                """
                SELECT text FROM document_chunks
                 WHERE document_id = :doc AND generation = :gen AND ordinal < :n
                 ORDER BY ordinal
                """
            ),
            {"doc": document_id, "gen": generation, "n": chunks},
        ).all()
        out[document_id] = "\n".join(r.text for r in rows)
    return out


@dataclass(frozen=True, slots=True)
class TextRow:
    """The whole text of the version a document's active generation was made from."""

    document_id: UUID
    version: int
    generation: int
    canonical_text: str
    text_sha256: str
    source_revision: dict[str, Any] | None


def documents_matching(
    conn: Connection, document_ids: list[UUID], patterns: tuple[str, ...], limit: int
) -> list[UUID]:
    """Which of ``document_ids`` have every pattern somewhere in their active text: a scan
    of all of them, not the nearest passages, so it finds every record of a kind and not
    only the best-ranked five. The caller passes ids it has already found eligible.
    ``patterns`` are constant PostgreSQL regular expressions, never the employee's words."""

    if not document_ids:
        return []
    found = " AND ".join(f"bool_or(c.text ~* :p{i})" for i in range(len(patterns)))
    rows = conn.execute(
        text(
            f"""
            SELECT c.document_id FROM document_chunks c
              JOIN documents d ON d.tenant_id = c.tenant_id AND d.id = c.document_id
                              AND c.generation = d.active_generation
             WHERE c.document_id = ANY(:ids) AND d.deleted_at IS NULL
             GROUP BY c.document_id HAVING {found}
             ORDER BY c.document_id LIMIT :limit
            """  # noqa: S608 - only the placeholders' names are built here
        ),
        {"ids": document_ids, "limit": limit, **{f"p{i}": p for i, p in enumerate(patterns)}},
    ).all()
    return [r.document_id for r in rows]


def load_documents(conn: Connection, document_ids: list[UUID]) -> dict[UUID, DocumentRow]:
    """Several documents in one statement."""

    if not document_ids:
        return {}
    rows = conn.execute(text(_DOC_SELECT + " WHERE d.id = ANY(:ids)"), {"ids": document_ids}).all()
    return {r.id: _doc(r) for r in rows}


def load_texts(conn: Connection, document_ids: list[UUID], max_chars: int) -> dict[UUID, TextRow]:
    """The active text of several documents in one statement, without those longer than
    ``max_chars``. Only for documents the caller has just been found allowed to read."""

    if not document_ids:
        return {}
    rows = conn.execute(
        text(
            """
            SELECT v.document_id, v.version, g.generation, v.canonical_text, v.text_sha256,
                   v.source_revision
              FROM documents d
              JOIN document_generations g ON g.tenant_id = d.tenant_id AND g.document_id = d.id
                                         AND g.generation = d.active_generation
              JOIN document_versions v ON v.tenant_id = d.tenant_id AND v.document_id = d.id
                                      AND v.version = g.version
             WHERE d.id = ANY(:ids) AND d.deleted_at IS NULL AND g.status = 'active'
               AND char_length(v.canonical_text) <= :max
            """
        ),
        {"ids": document_ids, "max": max_chars},
    ).all()
    return {
        r.document_id: TextRow(
            document_id=r.document_id,
            version=r.version,
            generation=r.generation,
            canonical_text=r.canonical_text,
            text_sha256=r.text_sha256,
            source_revision=r.source_revision,
        )
        for r in rows
    }


def chunks_at(conn: Connection, places: list[tuple[UUID, int, int]]) -> list[ChunkRow | None]:
    """The indexed chunk holding the character at each (document, generation, offset)."""

    if not places:
        return []
    rows = conn.execute(
        text(
            """
            SELECT DISTINCT ON (q.n) q.n, c.*
              FROM unnest(CAST(:docs AS uuid[]), CAST(:gens AS int[]), CAST(:starts AS int[]))
                   WITH ORDINALITY AS q(doc, gen, start, n)
              JOIN document_chunks c ON c.document_id = q.doc AND c.generation = q.gen
                                    AND c.char_start <= q.start AND c.char_end > q.start
             ORDER BY q.n, c.char_start
            """
        ),
        {
            "docs": [d for d, _, _ in places],
            "gens": [g for _, g, _ in places],
            "starts": [s for _, _, s in places],
        },
    ).all()
    found = {int(r.n) - 1: _chunk(r) for r in rows}
    return [found.get(i) for i in range(len(places))]


def table_files(conn: Connection, point_ids: Sequence[UUID]) -> list[UUID]:
    """The documents that are nothing but tables (CSV and Excel files), by their passages."""

    return list(
        conn.execute(
            text(
                "SELECT document_id FROM document_chunks WHERE point_id = ANY(:ids)"
                " GROUP BY document_id HAVING bool_and(element_type = 'table')"
                " ORDER BY document_id"
            ),
            {"ids": list(point_ids)},
        ).scalars()
    )


def document_chunks(conn: Connection, generations: dict[UUID, int]) -> dict[UUID, list[ChunkRow]]:
    """Every indexed chunk of these documents at these generations, in reading order."""

    rows = conn.execute(
        text(
            """
            SELECT c.* FROM document_chunks c
              JOIN unnest(CAST(:ids AS uuid[]), CAST(:gens AS int[])) AS g(id, gen)
                ON c.document_id = g.id AND c.generation = g.gen
             ORDER BY c.document_id, c.ordinal
            """
        ),
        {"ids": list(generations), "gens": list(generations.values())},
    ).all()
    found: dict[UUID, list[ChunkRow]] = {}
    for r in rows:
        found.setdefault(r.document_id, []).append(_chunk(r))
    return found


def chunks_between(
    conn: Connection, document_id: UUID, generation: int, first: int, count: int
) -> list[ChunkRow]:
    """``count`` indexed chunks of one document from the ordinal ``first`` on, in order."""

    rows = conn.execute(
        text(
            "SELECT * FROM document_chunks WHERE document_id = :d AND generation = :g"
            " AND ordinal >= :first AND ordinal < :last ORDER BY ordinal"
        ),
        {"d": document_id, "g": generation, "first": first, "last": first + count},
    ).all()
    return [_chunk(r) for r in rows]


def _chunk(r: Any) -> ChunkRow:
    return ChunkRow(
        point_id=r.point_id,
        document_id=r.document_id,
        version=r.version,
        generation=r.generation,
        ordinal=r.ordinal,
        text=r.text,
        prefix=r.prefix,
        char_start=r.char_start,
        char_end=r.char_end,
        page=r.page,
        heading_path=list(r.heading_path or []),
        element_type=r.element_type,
    )


def load_chunks(conn: Connection, point_ids: list[UUID]) -> dict[UUID, ChunkRow]:
    if not point_ids:
        return {}
    rows = conn.execute(
        text(
            """
            SELECT point_id, document_id, version, generation, ordinal, text, prefix, char_start,
                   char_end, page, heading_path, element_type
              FROM document_chunks WHERE point_id = ANY(:ids)
            """
        ),
        {"ids": point_ids},
    ).all()
    return {r.point_id: _chunk(r) for r in rows}


# -- jobs --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class JobRow:
    id: UUID
    tenant_id: UUID
    document_id: UUID
    version: int
    generation: int | None
    kind: str
    status: str
    attempts: int  # the claim's fencing token: each claim increments it


class ClaimLost(Exception):
    """This claim no longer owns its job: the lease expired and another worker took over,
    or the job was finished. The transaction that raised it must change nothing."""


def claim_job(conn: Connection, job_id: UUID, lease_seconds: int) -> JobRow | None:
    """Claim a pending job, or one whose lease expired. ``(id, attempts)`` identifies the
    claim from then on, and ``generation`` is still the previous claim's, if any."""

    row = conn.execute(
        text(
            """
            UPDATE ingestion_jobs
               SET status = 'claimed', attempts = attempts + 1,
                   claimed_until = clock_timestamp() + make_interval(secs => :lease),
                   updated_at = clock_timestamp()
             WHERE id = :id
               AND (status = 'pending'
                    OR (status = 'claimed' AND claimed_until < clock_timestamp()))
            RETURNING id, tenant_id, document_id, version, generation, kind, status, attempts
            """
        ),
        {"id": job_id, "lease": lease_seconds},
    ).one_or_none()
    if row is None:
        return None
    return JobRow(
        row.id,
        row.tenant_id,
        row.document_id,
        row.version,
        row.generation,
        row.kind,
        row.status,
        row.attempts,
    )


def _update_claim(conn: Connection, job: JobRow, assignments: str, **params: Any) -> None:
    """Update the job row only while ``job``'s claim is current. The row lock it takes lasts
    until the transaction ends, so no takeover can start before the caller's other changes
    commit. An expired lease nobody took over is still current."""

    updated = conn.execute(
        text(
            f"UPDATE ingestion_jobs SET {assignments}, updated_at = clock_timestamp()"  # noqa: S608
            " WHERE id = :id AND status = 'claimed' AND attempts = :attempt"
        ),
        {"id": job.id, "attempt": job.attempts, **params},
    )
    if updated.rowcount != 1:
        raise ClaimLost(f"job {job.id} attempt {job.attempts}")


def hold_claim(conn: Connection, job: JobRow, lease_seconds: int) -> None:
    """Fence a transaction: call it before changing any shared row. Raises ``ClaimLost``
    for a stale worker and renews the lease of the current one."""

    _update_claim(
        conn,
        job,
        "claimed_until = clock_timestamp() + make_interval(secs => :lease)",
        lease=lease_seconds,
    )


def set_job_generation(conn: Connection, job: JobRow, generation: int) -> None:
    _update_claim(conn, job, "generation = :g", g=generation)


def finish_job(conn: Connection, job: JobRow) -> None:
    _update_claim(conn, job, "status = 'done', claimed_until = NULL")


def release_job(conn: Connection, job: JobRow) -> None:
    """Return a claimed job to pending for a later retry (transient failure). The
    dispatch time is set to now, so the beat re-dispatches it after one interval
    instead of immediately."""

    _update_claim(
        conn,
        job,
        "status = 'pending', claimed_until = NULL, last_dispatched_at = clock_timestamp()",
    )


def mark_job_dispatched(conn: Connection, job_id: UUID) -> None:
    conn.execute(
        text(
            "UPDATE ingestion_jobs SET last_dispatched_at = clock_timestamp(),"
            " updated_at = clock_timestamp() WHERE id = :id AND status = 'pending'"
        ),
        {"id": job_id},
    )


# -- answer sources -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceRow:
    run_id: UUID
    citation_id: str
    document_id: UUID
    version: int
    generation: int
    point_id: UUID
    char_start: int
    char_end: int
    text_sha256: str
    quote_sha256: str


def insert_source(conn: Connection, tenant_id: UUID, source: SourceRow) -> None:
    conn.execute(
        text(
            """
            INSERT INTO answer_sources (tenant_id, run_id, citation_id, document_id, version,
                generation, point_id, char_start, char_end, text_sha256, quote_sha256)
            VALUES (:t, :run, :cid, :d, :v, :g, :p, :s, :e, :tsha, :qsha)
            """
        ),
        {
            "t": tenant_id,
            "run": source.run_id,
            "cid": source.citation_id,
            "d": source.document_id,
            "v": source.version,
            "g": source.generation,
            "p": source.point_id,
            "s": source.char_start,
            "e": source.char_end,
            "tsha": source.text_sha256,
            "qsha": source.quote_sha256,
        },
    )


def insert_sources(conn: Connection, tenant_id: UUID, sources: Sequence[SourceRow]) -> None:
    """``insert_source`` for all citations of an answer, with one statement."""

    if not sources:
        return
    conn.execute(
        text(
            """
            INSERT INTO answer_sources (tenant_id, run_id, citation_id, document_id, version,
                generation, point_id, char_start, char_end, text_sha256, quote_sha256)
            SELECT :t, s.* FROM unnest(CAST(:run AS uuid[]), CAST(:cid AS text[]),
                CAST(:d AS uuid[]), CAST(:v AS int[]), CAST(:g AS int[]), CAST(:p AS uuid[]),
                CAST(:s AS int[]), CAST(:e AS int[]), CAST(:tsha AS text[]),
                CAST(:qsha AS text[])) AS s
            """
        ),
        {
            "t": tenant_id,
            "run": [s.run_id for s in sources],
            "cid": [s.citation_id for s in sources],
            "d": [s.document_id for s in sources],
            "v": [s.version for s in sources],
            "g": [s.generation for s in sources],
            "p": [s.point_id for s in sources],
            "s": [s.char_start for s in sources],
            "e": [s.char_end for s in sources],
            "tsha": [s.text_sha256 for s in sources],
            "qsha": [s.quote_sha256 for s in sources],
        },
    )


def load_source(conn: Connection, run_id: UUID, citation_id: str) -> SourceRow | None:
    row = conn.execute(
        text("SELECT * FROM answer_sources WHERE run_id = :r AND citation_id = :c"),
        {"r": run_id, "c": citation_id},
    ).one_or_none()
    if row is None:
        return None
    return SourceRow(
        row.run_id,
        row.citation_id,
        row.document_id,
        row.version,
        row.generation,
        row.point_id,
        row.char_start,
        row.char_end,
        row.text_sha256,
        row.quote_sha256,
    )


# -- sales orders carried by uploaded documents (migration 0024) -------------------------


def sync_uploaded_orders(conn: Connection, document_id: UUID, version: int, table: Any) -> str:
    """Make the sales data hold exactly this document version's orders. ``table`` is a
    ``sales_orders.OrderTable`` (or None: the file holds none, so remove any). Returns
    ``imported``, ``conflict``, ``invalid`` or ``none``."""

    if table is None:
        conn.execute(text("SELECT sales_upload_remove(:d)"), {"d": document_id})
        return "none"
    if not table.loadable:
        conn.execute(
            text("SELECT sales_upload_invalid(:d, :v, :m)"),
            {"d": document_id, "v": version, "m": table.problem or "not an order table"},
        )
        return "invalid"
    orders = [
        {
            "id": str(uuid.uuid5(document_id, row.order_number)),
            "order_number": row.order_number,
            "order_date": row.order_date.isoformat(),
            "status": row.status,
            "subtotal": str(row.net),
            "tax": str(row.tax),
            "total": str(row.gross),
        }
        for row in table.rows
    ]
    status = str(
        conn.execute(
            text("SELECT sales_upload_replace(:d, :v, CAST(:o AS jsonb), :s, :e, :c)"),
            {
                "d": document_id,
                "v": version,
                "o": json.dumps(orders),
                "s": table.period_start,
                "e": table.period_end,
                "c": table.currency,
            },
        ).scalar_one()
    )
    if status == "imported":
        # Migration 0025: only a file whose control totals reconcile moves the cutoff on.
        conn.execute(
            text("SELECT sales_upload_set_coverage(:d, :c, :n)"),
            {
                "d": document_id,
                "c": getattr(table, "coverage", "unverified"),
                "n": getattr(table, "coverage_note", None),
            },
        )
    return status


def remove_uploaded_orders(conn: Connection, document_id: UUID) -> int:
    removed = conn.execute(text("SELECT sales_upload_remove(:d)"), {"d": document_id})
    return int(removed.scalar_one())


def uploaded_orders_statuses(
    conn: Connection, document_ids: list[UUID]
) -> dict[UUID, dict[str, Any]]:
    """What each document added to the sales data, in one statement. Documents that carry
    no orders are absent. Callers ask only for documents the user administers."""

    if not document_ids:
        return {}
    rows = conn.execute(
        text(
            "SELECT document_id, status, order_count, period_start, period_end, currency,"
            " message, coverage, coverage_note"
            " FROM sales_upload_imports WHERE document_id = ANY(:ids)"
        ),
        {"ids": document_ids},
    ).all()
    return {
        row.document_id: {
            "status": row.status,
            "orders": row.order_count,
            "period_start": row.period_start.isoformat() if row.period_start else None,
            "period_end": row.period_end.isoformat() if row.period_end else None,
            "currency": row.currency,
            "message": row.message,
            "coverage": row.coverage,
            "coverage_note": row.coverage_note,
        }
        for row in rows
    }
