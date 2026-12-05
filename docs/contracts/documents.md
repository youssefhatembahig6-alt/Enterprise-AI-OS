# Authorized document answer contract (M3)

Prepared 21 November 2026. Flow: upload → parse → chunk → embed → publish a generation → filtered retrieval → verified answer with exact citations, streamed with the M2 run and event contract ([reports.md](reports.md)). Decisions: [ADR 0301](../adr/0301-document-ingestion-and-generations.md) (ingestion, generations, retries), [ADR 0302](../adr/0302-parser-fallback-and-chunking.md) (parsing and chunking), [ADR 0303](../adr/0303-eligible-id-retrieval.md) (authorization inside retrieval), [ADR 0304](../adr/0304-citations-and-refusals.md) (citations and indistinguishable refusals). Schema: [openapi.json](../openapi.json).

## API

All routes need a session token. Unknown, foreign, deleted and unreadable documents and citations return the same `404 not_found`.

| Route | Who | Purpose |
| --- | --- | --- |
| `POST /api/v1/documents` `{filename, content_base64, department, title?, permissions?}` | `resource.admin` covering `department` | Save the bytes and the permissions, then queue ingestion (`202`). Omitting `permissions` stores the document with `permission_state = unknown`: it is ingested but never searchable |
| `GET /api/v1/documents` | anyone | Searchable documents the caller may read, plus every document the caller administers (with status; metadata only) |
| `GET /api/v1/documents/{id}` | reader or admin | Status, `error {code, message}`, `searchable`, `permission_state`; admins also see versions |
| `PUT /api/v1/documents/{id}/permissions` | admin of the document | Set classification, department restriction, countries and grants (group keys or user emails); marks permissions verified |
| `POST /api/v1/documents/{id}/versions` | admin | Upload a new immutable version; the old version stays searchable until the new one is active |
| `POST /api/v1/documents/{id}/reindex` | admin | New generation of the current version |
| `DELETE /api/v1/documents/{id}` | admin | Tombstone: unsearchable at once; citations stop opening; Qdrant points removed |
| `POST /api/v1/chat` `{question, mode}` | anyone | `mode`: `auto` (default; sales/period questions go to the M2 report, the rest to documents), `documents` or `report` |
| `GET /api/v1/runs/{run}/citations/{cid}` | run owner, current `resource.read` | The cited passage of the exact version used, sliced by Unicode code points on the server; `?whole=true` returns the rest of that version's text in `before` and `after` (the chat's **Media** tab), with the same checks |
| `GET /api/v1/runs/{run}/citations/{cid}/file` | run owner, current `resource.read` | The original file of the exact version used, checked against its SHA-256 (503 `file_unavailable` otherwise). Always an attachment, `no-store`; only a PDF keeps its type, everything else is `application/octet-stream` |

Upload formats: PDF (Docling on the gateway, including scans; without Docling a text layer is required), Markdown, plain text, CSV, XLSX; up to 10 MB. Admins see each version's `parser` and `parse_notes` (for a fallback parse, `docling: "unavailable: <reason>"` and `fallback`). Document statuses: `queued`, `parsing`, `indexing`, `ready`, `failed`, `needs_ocr`. Failure codes include `malformed_file`, `empty_document`, `encoding_error`, `too_large`, `needs_ocr`, `parser_changed`, and while waiting `embedding_unavailable`, `storage_unavailable`, `index_unavailable` (retried, then `failed` with that reason).

## Identity

- A document **is** a protected `resources` row (`kind = document`); its permissions use the M0 five-layer vocabulary.
- Versions are immutable: bytes (SHA-256), canonical text and its SHA-256 never change (database trigger).
- A **generation** is one complete chunking and embedding of a version. Only one per document is `active`; chunks carry their generation.
- Point id: `uuid5(tenant | source | document | version | generation | ordinal)`. The same bytes under another tenant or another document (different permissions) get different ids.
- Qdrant payload: `tenant_id`, `document_id`, `version`, `generation` only. Text and titles stay in PostgreSQL.

## Retrieval

For each question: eligible point ids are computed at policy epoch E0 by the reference evaluator (`resource.read`) over current PostgreSQL state, active generations only. The Qdrant request carries `must: [tenant_id = T, has_id: eligible]` on the dense query, or on each prefetch **and** the RRF fusion stage (`RETRIEVAL_MODE=hybrid`). An empty eligible set sends no query. Candidates are rechecked in a new transaction (current decision, not deleted, generation still active) before chunk text is loaded. A relevance gate (`RELEVANCE_FILTER`) then narrows the authorized passages: `lexical` keeps passages sharing a significant term with the question, `dense_score` keeps dense hits with cosine ≥ `RELEVANCE_MIN_SCORE` (dense mode only), `none` passes every authorized hit to the answer model and verifier.

The defaults are `RETRIEVAL_MODE=dense` and `RELEVANCE_FILTER=lexical`. The BGE-M3 comparison found equal recall@5 and higher MRR@5 for dense. The lexical filter preserved every retrieved gold passage on the frozen corpus and missed paraphrases on the diagnostic set. [ADR 0304](../adr/0304-citations-and-refusals.md) · [M3 retrieval evidence](../evidence/m3/README.md#retrieval-and-relevance-decisions)

## Answers and events

Same six SSE events and run states as M2. Status steps: `accepted`, `authorization`, `retrieval`, then `answer_drafting`, `answer_verification`, `publication`. Published content:

- `token` `{message_id, part: "text", index, text, citations: ["c1"]}` per sentence, plus `arabic` (a machine translation of `text`, checked by fixed rules) when the question was asked in Arabic and the translation passed;
- `citation` `{citation_id, document_id, title, version, page, heading_path, char_start, char_end, text_sha256, quote}`;
- `done` with `verification.label = "answer_quotes_verified_dev_checked"`, the checker's model, revision, uncalibrated threshold and scores (gateway mode), or `inference_label` (fake mode).

Every sentence must cite provided sources and quote an exact passage of one cited source. The quote is matched tolerating only whitespace, then mapped to exact code points. Every number in the sentence must appear in the quote (also as a word: "ten" is 10) or in the document's own title and headings; the question's own numbers may only repeat the employee's case ("If you joined 12 years ago, ..."), never confirm a figure. A sentence that starts with Yes or No is compared with the employee's own amount by fixed rules: "9 years" against "after ten years", "10 days" against "up to five days", "8 characters" against "at least 14 characters"; a wrong answer is sent back for repair. A quote copied with a slip (95% alike, such as "Password" for "Passwords") is replaced by the source's exact sentences before any check, and the citation points at those. A negative figure may be stated without its sign ("-35.5%" as "under budget by 35.5%"). The development NLI checker must score the sentence ≥ 0.5 against its cited passages. When the fixed rules confirmed its Yes or No, the checker judges the rest of the sentence, since it cannot compare numbers. At most two repairs; then `verification_failed`. The model does not see its own drafts, so the last repair hint quotes the sentence the checker refused and asks for the source's own wording.

**No sources.** A run that finds nothing usable, whether nothing relevant exists or the user may not see it, ends with the same events (`status` ×3, `done`) and `abstention = {code: "no_sources", message: "I couldn't find information in documents you can access that answers this."}`. A model that judges the passages insufficient uses the same template. The private reason (`no_eligible_documents`, `no_usable_passages`, `model_unanswerable`) is stored in run stats and the audit log only.

## Citations

Offsets are Unicode code points (start inclusive, end exclusive) in the canonical text of the cited version, which `text_sha256` identifies. Opening a citation returns `before`, `quote` and `after` already sliced on the server, so the browser never converts JavaScript UTF-16 indices. It also returns `version`, `current_version`, `is_current_version` and an `integrity` check (canonical text and quote hashes recomputed). Citations keep opening the version they cite after a new version is published, and stop opening (404) after revocation or deletion.

## Embeddings and fakes

`ModelClient.parse_document` calls the gateway's `POST /parse` (`{filename, content_base64}` → `{parser, elements, notes}`). `ModelClient.embed_text` returns BGE-M3 dense (1024) and sparse vectors from the gateway (`/v1/embeddings` with `return_sparse: true`), and only if each response states the pinned embedding model and revision ([model-gateway.md](model-gateway.md#embedding-identity)). Collections are named per embedding space, `{prefix}__{model}_{revision}_{size}`, so fake and real vectors never mix. `MODEL_MODE=fake` uses deterministic feature-hashing vectors and a quoting answerer, labelled FAKE on every event. They exercise the pipeline and security tests; they are not retrieval-quality results.
