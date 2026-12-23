"""Document authorization: eligible point ids, search filters and access rechecks.

Implements ADR 0104 (now accepted, ADR 0303): every search is constrained to the
point ids of documents the caller may read **now**, in their active generation.

Eligibility is computed by the reference evaluator itself (``security.policy``) over
resource metadata and grants loaded from PostgreSQL, so the search filter and the
policy cannot drift apart: there is no second, compiled implementation of the five
layers to keep equivalent. This scales to the project's small corpus (hundreds to low
thousands of points); a compiled payload filter would need its own equivalence test.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, text

from app.documents import store
from app.repositories.identity import load_subject
from app.repositories.resources import load_resource_meta, load_resource_metas
from app.security.policy import Action, Decision, Reason, ResourceMeta, Subject, evaluate

# M5: which document sources each answering pack searches. Code from repositories is
# answered by the code pack only; documents and legal answers never search it.
REPOSITORY_SOURCES = frozenset({"github"})


DRIVE_SOURCES = frozenset({"google_drive"})
SOURCE_SCOPES = ("company", "drive")


def pack_sources(kind: str, scope: str = "company") -> tuple[frozenset[str] | None, frozenset[str]]:
    """(only these sources or ``None`` for any, excluded sources) for a run kind. A
    ``drive`` scope (ADR 0604) keeps Google Drive documents only."""

    if scope not in SOURCE_SCOPES:
        raise ValueError(f"unknown source scope: {scope}")
    if kind == "code":
        return REPOSITORY_SOURCES, frozenset()
    if scope == "drive":
        return DRIVE_SOURCES, REPOSITORY_SOURCES
    return None, REPOSITORY_SOURCES


@dataclass(frozen=True, slots=True)
class Eligibility:
    policy_epoch: int
    document_ids: tuple[UUID, ...]
    point_ids: tuple[UUID, ...]
    candidates: dict[UUID, store.DocumentRow]
    denied: dict[UUID, str]  # private reasons, for the audit log only


def document_decision(
    subject: Subject | None,
    meta: ResourceMeta | None,
    required: UUID | None,
    resources: dict[UUID, ResourceMeta],
) -> Decision:
    """Both grants must still hold, even when reading an old citation."""
    if subject is None or meta is None:
        return Decision.deny(Reason.NOT_FOUND)
    read = evaluate(subject, Action.RESOURCE_READ.value, meta)
    if not read.allowed or required is None:
        return read
    dataset = resources.get(required)
    if not dataset:
        return Decision.deny(Reason.NOT_FOUND)
    return evaluate(subject, Action.DATASET_QUERY.value, dataset)


def eligible(
    conn: Connection, user_id: UUID, kind: str = "documents", scope: str = "company"
) -> Eligibility:
    """Eligible documents and active point ids for ``user_id`` at the current policy
    epoch, limited to the sources the run kind's pack searches (``pack_sources``) and
    the run's source scope. Applied before any search, so retrieval and reranking only
    ever see points of the scope."""

    epoch = int(conn.execute(text("SELECT policy_epoch FROM tenants")).scalar_one())
    subject = load_subject(conn, user_id)
    only, excluded = pack_sources(kind, scope)
    docs = [
        d
        for d in store.searchable_documents(conn)
        if d.source not in excluded and (only is None or d.source in only)
    ]
    if scope == "drive":
        # Only the connected Google folder (OAuth, PDF-only sources): operator Drive
        # sources and every other source stay out of a Drive-only answer.
        connected = set(
            conn.execute(
                text(
                    "SELECT r.id FROM resources r JOIN connector_sources cs"
                    " ON cs.tenant_id = r.tenant_id AND cs.id = r.source_id"
                    " WHERE cs.auth_mode = 'google_oauth' AND cs.content_filter = 'pdf_only'"
                )
            ).scalars()
        )
        docs = [d for d in docs if d.id in connected]
    required = {d.required_dataset_id for d in docs if d.required_dataset_id is not None}
    metas = load_resource_metas(conn, [d.id for d in docs] + list(required))
    allowed: list[UUID] = []
    candidates: dict[UUID, store.DocumentRow] = {}
    denied: dict[UUID, str] = {}
    for doc in docs:
        meta = metas.get(doc.id)
        decision = document_decision(subject, meta, doc.required_dataset_id, metas)
        if decision.allowed:
            allowed.append(doc.id)
            candidates[doc.id] = doc
        else:
            denied[doc.id] = decision.reason.value
    return Eligibility(
        policy_epoch=epoch,
        document_ids=tuple(allowed),
        candidates=candidates,
        point_ids=tuple(store.active_point_ids(conn, allowed)),
        denied=denied,
    )


def search_filter(tenant_id: UUID, point_ids: tuple[UUID, ...]) -> dict[str, Any]:
    """The filter attached to every Qdrant search branch (T9)."""

    return {
        "must": [
            {"key": "tenant_id", "match": {"value": str(tenant_id)}},
            {"has_id": [str(p) for p in point_ids]},
        ]
    }


def can_read(conn: Connection, user_id: UUID, document_id: UUID) -> Decision:
    subject = load_subject(conn, user_id)
    # A resource may exist before document creation (e.g. during an upgrade).
    # Preserve its base decision. A missing resource still fails closed.
    required = conn.execute(
        text("SELECT required_dataset_id FROM documents WHERE id = :id"),
        {"id": document_id},
    ).scalar_one_or_none()
    if required is None:
        return document_decision(subject, load_resource_meta(conn, document_id), None, {})
    metas = load_resource_metas(conn, [document_id, required])
    return document_decision(subject, metas.get(document_id), required, metas)


def can_administer(subject: Subject, tenant_id: UUID, department: str) -> Decision:
    """Uploading and setting permissions require ``resource.admin`` covering the
    document's department (metadata administration; never implies reading)."""

    proposed = ResourceMeta(
        tenant_id=tenant_id,
        resource_id=tenant_id,
        classification="restricted",
        department=department,
        department_restricted=True,
        allowed_countries=("*",),
    )
    return evaluate(subject, Action.RESOURCE_ADMIN.value, proposed)


def administer_decision(subject: Subject | None, meta: ResourceMeta | None) -> Decision:
    """Metadata administration of one document. Never implies reading it."""

    if subject is None or meta is None:
        return Decision.deny(Reason.NOT_FOUND)
    return evaluate(subject, Action.RESOURCE_ADMIN.value, meta)


def can_administer_document(conn: Connection, user_id: UUID, document_id: UUID) -> Decision:
    return administer_decision(load_subject(conn, user_id), load_resource_meta(conn, document_id))


def first_closed(
    conn: Connection,
    user_id: UUID,
    docs: dict[UUID, store.DocumentRow],
    generations: Mapping[UUID, int | None],
) -> tuple[UUID, str] | None:
    """The first of ``generations`` that the user may not be shown now, with the reason:
    the document is gone or deleted, no longer readable, or replaced since the generation
    that was read (``None``: any). ``docs`` are the rows of all of them as loaded, or
    locked, in this transaction; they are decided with one set of statements."""

    decided = documents_access(conn, user_id, [docs[i] for i in generations if i in docs])
    for document_id, generation in generations.items():
        doc = docs.get(document_id)
        if doc is None or doc.deleted_at is not None:
            return document_id, "document_changed"
        if not decided[document_id].read.allowed:
            return document_id, decided[document_id].read.reason.value
        if generation is not None and doc.active_generation != generation:
            return document_id, "document_changed"
    return None


@dataclass(frozen=True, slots=True)
class DocumentAccess:
    """The two separate rights of one user on one document."""

    read: Decision
    administer: Decision


def documents_access(
    conn: Connection, user_id: UUID, docs: list[store.DocumentRow]
) -> dict[UUID, DocumentAccess]:
    """``can_read`` and ``can_administer_document`` for many documents, with a fixed number
    of statements: the subject once, then the metadata of every document and required
    dataset together. The decisions are the same functions; only the loading is batched.
    Metadata that was not found denies both rights."""

    if not docs:
        return {}
    subject = load_subject(conn, user_id)
    required = {d.required_dataset_id for d in docs if d.required_dataset_id is not None}
    metas = load_resource_metas(conn, [d.id for d in docs] + list(required))
    return {
        d.id: DocumentAccess(
            read=document_decision(subject, metas.get(d.id), d.required_dataset_id, metas),
            administer=administer_decision(subject, metas.get(d.id)),
        )
        for d in docs
    }
