# Document deletion and retention (current behaviour and the open decision)

Status: 2026-12-08 review, finding 6. **No stored data was changed or erased by this
review.** This page states what "Delete" does today, what it leaves stored, and the
retention decision the owner has to make before any permanent erasure is built.

## What Delete does now (`DocumentService.delete`, `store.delete_document`)

Delete is a **tombstone plus access removal**, not erasure. In one transaction:

| Effect | Where |
| --- | --- |
| The resource is marked `deleted` (policy epoch bumped), so every access check denies it from that moment | `resources.status` |
| `documents.deleted_at` is set, so a late ingestion retry cannot bring it back | `documents` |
| Its active and staging generations are retired: search never returns its chunks | `document_generations` |
| Orders it loaded into the sales data are removed (finance/sales uploads) | `sales_upload_remove` (0024) |
| An audit event records who deleted it | `audit_events` |

After the commit, its vectors are deleted from Qdrant (best effort; a failure is logged
and harmless because eligibility already excludes the document).

What users see afterwards: the document is gone from lists and search; earlier answers
that cite it are withheld on replay (`content_decision` denies a deleted cited document);
sales results whose source upload is deleted are withheld too (migration 0025,
`report_run_sources`); a chat quote taken from such an answer is withheld when the
conversation is reopened.

## What stays stored after Delete

| Data | Store | Kept because |
| --- | --- | --- |
| Original file bytes of every version | SeaweedFS (S3), `document_versions.storage_key` | Nothing deletes a committed object (only failed uploads are cleaned up) |
| Extracted canonical text, elements and chunk rows | PostgreSQL `document_versions.canonical_text`, `document_elements`, `document_chunks` | Immutable by trigger once parsed (citations are verified against it) |
| Quoted spans in published answers | `answer_sources` (insert-only), `report_runs.result`, run events | Evidence of what was answered; immutable by design |
| Email PDF attachments of approved drafts | `email_attachments` (immutable trigger) | Delivery record |
| Chat quotes typed or copied by employees | `chat_turns.quote` | Deleted only with the conversation |
| Vectors, if the best-effort Qdrant delete failed | Qdrant | Unreachable by search (eligibility filter) but not removed |
| Audit events | `audit_events` (insert-only) | Accountability |

So Delete **removes access**, and the sales figures, immediately; it does **not** erase
content. Anyone with database, object-storage or backup access can still read it.

## Decision needed before permanent erasure (owner)

Permanent erasure conflicts with immutable evidence (`answer_sources`, published runs,
email attachments, audit). The owner must decide:

1. **Retention period** for a deleted document's bytes, text and chunks: erase at once,
   or after N days (a grace period that allows undo and investigation).
2. **Published evidence that quotes it**: (a) keep quoted spans as records (they are
   already hidden from every reader), or (b) redact them, which breaks the immutable
   evidence and audit guarantees and needs a migration that relaxes those triggers.
3. **Email attachments already sent**: keep as delivery records, or redact.
4. **Audit events**: keep identifiers only (current: no content), confirm that is enough.
5. **Backups**: how long backups holding the content are kept, since erasure in the live
   store does not reach them.
6. **Who may trigger erasure** (document administrator, tenant admin only) and whether it
   needs a second approval.

Until this is decided, nothing is erased; the cleanup job (object delete, text and
chunk purge, Qdrant re-delete) is not built and stored data is left intact.
