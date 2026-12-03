# ADR 0301 — Document ingestion, generations and safe retries

Status: accepted for M3, pending planning-agent review. Source: specification §9 "Deterministic ingestion", "Safe index publishing", point identity; roadmap "Index publication", "Point identity", "M3 ingestion and retrieval details". Implementation: `backend/app/db/migrations/versions/0005_documents.py`, `backend/app/documents/ingest.py`, `store.py`, `storage.py`, `backend/app/tasks/documents.py`.

## Decision

1. **Permissions before scheduling.** An upload stores the bytes in object storage (SeaweedFS S3 in Compose; tenant-prefixed keys `tenant/source/document/version/file`), then one PostgreSQL transaction creates the protected resource with its permissions, the document, version 1 and an `ingestion_jobs` row. Only after that commit is the job dispatched (Celery, or the inline pool in tests). Without permissions the resource gets `permission_state = 'unknown'` and the most restrictive values. The reference policy denies every content action on it (`deny.unknown_input`) until an administrator sets permissions.
2. **Immutable versions.** Bytes, canonical text and their SHA-256 never change (trigger). A new upload is a new version; re-parsing must reproduce the stored text hash or the job fails `parser_changed`.
3. **Generations.** Each claim of a job gets its own generation number, recorded on the job (decision 8). Chunk rows and Qdrant points are written under that *staging* generation. Point ids are `uuid5(tenant|source|document|version|generation|ordinal)`. The job then checks that PostgreSQL and Qdrant both hold exactly the chunk count, and activates the generation in one transaction. That transaction locks the document, refuses a deleted or superseded document, retires the previous active generation and sets `documents.active_generation`. A partial unique index allows one active generation.
4. **Search sees only active generations** (ADR 0303), so a crash at any step leaves the previous generation searchable and never a mix. Retired and failed generations' points are deleted after activation; eligibility never depended on that cleanup.
5. **Jobs.** Claim with lease; duplicate deliveries are no-ops. A transient failure (embedding gateway, storage, Qdrant) returns the job to pending with a reason (`embedding_unavailable`, ...) shown as the document status, and the beat re-dispatches it after 30 s. After `INGESTION_JOB_MAX_ATTEMPTS` the version fails with that reason, and an administrator can reindex. Deterministic failures (malformed, empty, needs OCR) finish the job with a useful code and message.
6. **Deletion** is a tombstone (`resources.status = 'deleted'`, `documents.deleted_at`), which bumps the policy epoch. A late retry finishes without activating, and the points are removed.
7. **Distinct identities.** Identical bytes uploaded under another tenant or as another document (different permissions) get different resource ids, chunk rows and point ids. No embedding cache is shared across documents.
8. **Fenced claims.** A lease can expire while its worker is still running, so expiry alone does not keep two workers apart. Every claim increments `ingestion_jobs.attempts`, and `(job id, attempts)` identifies the claim. Every transaction that changes shared rows (canonical text, chunks, version status, activation, finish, release) starts by updating the job row on the condition that this claim is still current. That check takes the row lock, so a takeover waits for the transaction or the transaction changes nothing.
   - A takeover marks the previous attempt's staging generation `failed`, drops its chunk rows and stages a new generation. Generation numbers are never reused, so a late Qdrant upsert from the old worker lands in a closed generation that search never reads.
   - Qdrant cleanup deletes only `retired` and `failed` generations. Both statuses are final, so a late delete cannot reach a staging or active generation. It also keeps the generation that a live document's `active_generation` points to, whatever its status: before claims were fenced, a duplicate activation could leave the pointer on a generation it had just marked `retired`. The next activation moves the pointer, and normal cleanup then removes it.
   - A worker that finds its claim gone records `claim_lost` in the audit log, removes points of closed generations and stops. Its late failure path is fenced the same way.
   - An expired lease that nobody took over is still the current claim, and the fenced steps renew it, so a slow worker that keeps progressing can finish.
   - Lock order is job, then document.

## Evidence

`tests/integration/test_documents_ingestion.py`:
- permissions observed committed at dispatch time;
- upload authorization;
- statuses for malformed PDF/XLSX, empty file and scan;
- crash after chunks, after upsert and before activation, then retry under a new generation: one active generation, chunk rows = distinct point ids = Qdrant points, duplicate delivery is a no-op;
- transient embedding failure retried with its reason;
- reindex keeps the old generation searchable until the new one is complete, and cleans up the old points;
- new version, with old citations still opening version 1;
- deletion during ingestion and of an active document;
- lease takeover while the first worker is held, still alive, at six points including its failure paths, with the replacement finished or still staging: the old worker changes nothing and the document stays searchable;
- a live pointer on a `retired` generation, left by the old race: it stays searchable until the replacement activates, and a deleted document's is cleaned up;
- a late cleanup request, and a takeover that arrives during a fenced transaction;
- a worker process killed with SIGKILL at three stages, recovered by the real beat task;
- identical bytes across tenants and permissions.

## Limits

- The fence is in the application code. Stop workers that run an older version before starting new ones; `docker compose up` replaces them.
- If a killed worker's last Qdrant request is applied after its replacement cleaned up, those points stay, unsearchable, until the document's next activation or deletion.
- Object-store writes happen before the database transaction; a failed transaction leaves an orphan object, which is deleted best-effort.
- PDFs are parsed by Docling on the gateway (ADR 0302), including OCR of scans; without Docling the text-layer fallback applies and scans are `needs_ocr`.
