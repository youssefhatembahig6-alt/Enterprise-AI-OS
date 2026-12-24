# Verified SQL report contract (M2)

Prepared 21 November 2026 for the first feature milestone: login → router → read-only SQL → report → verification → published result over SSE. Decisions: [ADR 0201](../adr/0201-restricted-report-sql.md) (query role and SQL surface), [ADR 0202](../adr/0202-report-authorization-and-row-scope.md) (authorization and row scope), [ADR 0203](../adr/0203-report-runs-events-publication.md) (runs, events, publication boundary, jobs), [ADR 0204](../adr/0204-report-verification.md) (verification). Model routes: [model-gateway.md](model-gateway.md). Schema: [openapi.json](../openapi.json).

## API

All routes need `Authorization: Bearer <session token>`. Unknown, foreign and no-longer-authorized runs and evidence all return the same `404 {"error": {"code": "not_found"}}`.

| Route | Purpose |
| --- | --- |
| `POST /api/v1/chat` `{question, client_request_id?, conversation_id?, mode?, consultant?, dashboard?}` | Create a run (idempotent on `client_request_id`, 8–64 of `[A-Za-z0-9_-]`) and stream its events (`text/event-stream`). Response headers `X-Run-ID`, `X-Conversation-ID`, `X-Handler`. The run and its chat turn are committed together; a retry, also a concurrent one, returns the first request's run and conversation and saves nothing. The key is looked up before routing, so this also holds when the tenant's packs have changed since; the replayed content is still re-authorized. `dashboard` limits the answer to a view of the sales dashboard ([dashboard.md](dashboard.md#questions-about-a-view)). A whitespace-only question returns `422 invalid_request` and creates nothing. `503 reports_unavailable` when `REPORT_DATABASE_URL` is unset |
| `GET /api/v1/runs/{id}/events?after=N` | Replay events with id > N (or `Last-Event-ID`), then follow live ones. Re-authenticates and re-authorizes; see "Replay" |
| `GET /api/v1/runs/{id}` | Status, outcome, `last_event_id`, sanitized `diagnostics`, and the published `result` while the caller is still authorized |
| `GET /api/v1/runs/{id}/figure` | The chart of a published sales report (the figure its PDF attachment carries), drawn from the result's cells only: `{run_id, kind, periods, currency, caption, image}` where `image` is a `data:image/png;base64,` URL; `Cache-Control: no-store`. The same `404` as the run when it is not the caller's, not a published report, has no net, tax and gross columns, or the caller lost access. The chat shows it under the verified table |
| `GET /api/v1/runs/{id}/report.pdf` | The published report rendered as a PDF on request (same template, figure and checks as the report email attachment; nothing stored or sent), `inline`, `Cache-Control: no-store`, `X-Content-SHA256`. Same `404` rules as `/figure`; `422 report_pdf_failed` when rendering fails. The chat's **Make PDF** button previews it in place |
| `POST /api/v1/runs/{id}/cancel` | `202`; sets `cancel_requested`; the worker stops before the next step and closes any model stream |
| `POST /api/v1/consultant/runs/{id}/recalculate` | PR 1: re-run a published decision brief with changed assumptions; see [consultant.md](consultant.md) |
| `GET /api/v1/evidence/{id}` | Exact stored query result (owner only, published runs only, current authorization required), with an integrity check of its hash |

## Supported report and intent

One report kind, configured per tenant in `tenant_report_profiles` (`report_key = "sales.fulfilled"`). Code reads only the profile; there are no tenant-name branches.

| Profile field (NileTech fixture value) | Meaning |
| --- | --- |
| `resource_id` → `sales-reporting` dataset resource | What `dataset.query` is evaluated against |
| `currency` USD | Reported currency; any other currency filter or data fails |
| `date_basis` `order_date` | The only accepted date column |
| `included_statuses` [FULFILLED], `status_domain` [FULFILLED, PENDING, CANCELLED] | Status filter must select exactly the included set (equivalent `IN`, `=`, `<>`, `NOT IN` forms accepted) |
| `net_measure` subtotal, `tax_measure` tax, `gross_measure` total | Net is tax-exclusive; gross = net + tax |
| `periods` [quarter, month], `fiscal_year_start_month` 1 | One calendar quarter or month, inclusive at both ends |

The **intent** (`SalesReportIntent`) is derived by rules from the question and the profile, never from model output: report key, period (`kind`, `start`, `end` inclusive, `label`), date basis, statuses, currency, `tax_basis = net_is_tax_exclusive`, `grain = period_total`, output columns `order_count, net_sales, tax_amount, gross_sales`.

**Fixed questions.** "What were fulfilled sales in P?", "... in P compared with P?", "What was the average order value in P?" and "Were (net or gross) fulfilled sales 90 million in P?" (or "Were there 291 fulfilled orders in P?") are the only forms for a comparison, an average or an amount to confirm. P is a month, a quarter, a year, "January to June 2026", or a form without a year that counts back from the end of the data ("the latest full quarter", "the quarter before the latest full one", "the most recent Q1", "the year so far", "the last calendar year"). The chat writes them after checking the model's reading ([ADR 0801](../adr/0801-chat-routing-and-history.md), decisions 13 and 14).

Routing outcomes of other wordings: `sales_report`; `clarify` (no period, a year only, or more than one period); `unsupported` (other statuses, payment/invoice basis, breakdowns, comparisons, forecasts, other currencies, unsupported period kinds); `ask_model` (a period is named but no sales topic word: the model router may only answer `sales_report` or `unsupported`). Periods ending after the dataset's reference date abstain with `period_unavailable`; the message names the end of the data and the latest whole period. Two fixed forms without a year, "the latest full quarter" (or month) and "the most recent Q1" (or March), are resolved against that date, after authorization.

## Supported SQL surface

Parsed with PostgreSQL 17's parser (pglast 7.22). Accepted: one `SELECT` built from allowlisted nodes, reading only `reporting.sales_orders`, `sales_order_lines`, `sales_invoices`, `sales_products`, `sales_customers` (security-invoker views without `tenant_id`), functions `sum count avg min max round abs date_trunc extract date_part make_date lower upper`, and casts to scalar types. Rejected by construction: DML and utility statements, multiple statements, writable or recursive CTEs, `SELECT INTO`, locking clauses, window functions, function scans, `TABLESAMPLE`, parameters, SQL value functions (`current_user`), system columns, schema-qualified functions, `regclass`-style casts, catalogs and `information_schema`. The executor runs the **deparsed** validated tree inside `SELECT * FROM (...) AS report_query LIMIT %(row_limit)s`.

For the report itself, the semantic verifier accepts only the shape documented in `backend/app/reporting/semantics.py`; see "Verification". Casts in report outputs or aggregate arguments must be value-preserving (amounts: `numeric` or `numeric(p, 2)`; counts: `bigint`/`int8`/`numeric`); anything else is rejected with `value_changing_cast`, and published amounts always have exactly two decimals.

**Query context.** Each query runs on a query-role connection bound to the trusted tenant by a context row keyed to that session's `(backend_pid, backend_start)` and the SHA-256 of a per-binding secret that only the bound transaction holds (`SET LOCAL eaios.report_ctx`). RLS validates all three; a reused PID, another session or a later transaction on the same pooled connection sees no rows ([ADR 0201](../adr/0201-restricted-report-sql.md), migration `0004_report_session_identity`).

## Roles and capabilities

| Capability | Granted to (fixtures) | Grants |
| --- | --- | --- |
| `dataset.query` | role `report_reader`: NileTech finance-reader, denied-reader, inactive-reader; isolation-test finance-reader, denied-reader, inactive-reader | Run reports on a dataset resource, subject to all five policy layers with a `dataset.query` grant |
| `resource.read`, `resource.admin` | unchanged from M0 | Neither implies `dataset.query`; `dataset.query` grants do not imply `resource.read` |

The `sales-reporting` resource (kind `dataset`, confidential, finance, department-restricted, EG) has an allow grant for `finance-team` and an explicit deny for `denied-reader`. Allowed: the NileTech finance reader. Denied: sales reader (no capability), denied reader (explicit deny), board member (no capability), access admin (no capability), inactive reader. Row scope: see ADR 0202 — access is to the whole tenant sales dataset.

## Run states

`queued → running → published | abstained | failed | cancelled`. The run row stores owner, tenant, resource, question, `inference_mode` (`gateway` or `fake`), the policy epoch at start and at publication, the published `result` (only when `published`), and `stats` (timings, attempts, rejection codes, served model revisions; never draft text or rows). A durable `report_jobs` row is written in the same transaction (ADR 0203).

## Events

Six SSE events from the primary specification, section "Streaming", persisted per run with increasing ids (`id:` line) and `version` 1. Every payload carries `run_id` and `version`.

| Event | M2 use | Payload | When |
| --- | --- | --- | --- |
| `status` | Progress steps only | `step` (`accepted, translation` (an Arabic chat question; the label holds its English reading, and `original` the typed question when documents are searched with it)`, reading` (a freely worded chat question; the label holds what it was understood as)`, authorization, routing, sql_generation, sql_validation, query_execution, query_verification, report_drafting, report_verification, answer_translation` (the checked answer put into Arabic)`, model_wait` (every slot of the model is in use)`, publication`), `state` (`completed`, `retrying` or, for `model_wait` only, `waiting`; it is `completed` once the model takes the question), `label`, `inference`, optional `attempt`/`max_attempts`/`period`, `inference_label` in fake mode | Throughout |
| `token` | Pieces of the **verified** answer | `{message_id, part: "table", title, table, definition}` (a comparison has one row per period, named in `table.row_labels`, and evidence of its own for each) then `{message_id, part: "text", index, text, citations}` per verified sentence. For an Arabic chat question the table part also has `arabic` (its figures as one fixed Arabic sentence) | Publication transaction only |
| `citation` | Evidence references | `{citation_id, evidence_id, row, column, label}` | Publication transaction only |
| `approval_required` | Reserved for wave 3 | — | Never in M2 |
| `error` | Failure | `{code, message}`: `model_unavailable`, `model_busy`, `reports_unavailable`, `access_revoked`, `cancelled`, `internal_error` | Before `done` on failure |
| `done` | Terminal, exactly once (unique index) | `{message_id, outcome, verification, abstention, inference}`; `abstention = {code, message}` with codes `no_accessible_data`, `unsupported_request`, `clarification_needed`, `period_unavailable`, `verification_failed` | Last |

Heartbeats are SSE comments (`: heartbeat`) every 15 s and are not persisted. Before verification only `status` (and heartbeats) are sent. A refused stream ends with an unpersisted `error` (`access_revoked`, no `id`). Denied users and users whose tenant has no data receive the same `no_accessible_data` abstention.

**Replay and live streams.** `GET /runs/{id}/events` re-authenticates the session and checks ownership (else 404). Each `token`, `citation` and published `done` is re-authorized individually against current PostgreSQL state immediately before it is yielded, including events from the same fetched batch. After a revocation, no further content is sent; the stream ends with one unpersisted `error: access_revoked`. The denial is committed as a `report.replay` audit event (`decision: deny`, the private reason, the run id) before that frame is sent. Live streams also re-check the session every 5 s.

**Resuming.** A client that knows the run id and loses the connection, including a read error in the middle of the body, reads `GET /runs/{id}/events?after=<id of the last event it applied>` and never repeats the POST. The web client ignores any event id it has already applied, makes at most 5 attempts, and stops on a user abort, on any HTTP error response and on a stream-level `error` (no event id).

**Before the run exists.** The model translates and reads a question before its run is created, so `POST /chat` can take a while to answer when the model is busy ([waiting rules](model-gateway.md#a-busy-gateway)). That waiting comes out of the question's one budget of 30 s, and the run gets the rest. Until then the caller can use its own `client_request_id`:

| Route | Reply |
| --- | --- |
| `GET /api/v1/chat/requests/{client_request_id}` | `{state}`: `reading`, or `waiting` while the model is busy. 404 once the run exists, for an unknown id and for another person's request |
| `POST /api/v1/chat/requests/{client_request_id}/cancel` | 202. Stops the reading and any wait at once, or cancels the run the request has become. 404 as above |

A question that is stopped here, or that the busy model could not read in time, gets a normal 200 stream with two events, `error` (`cancelled` or `model_busy`) and `done`, and no `X-Run-ID`. Nothing is saved, so asking again leaves no second copy. This covers an Arabic question that was not translated and a question the fixed rules cannot place without the model. Any other question goes to the handler that the rules choose. If that run would then ask for a clarification, call the request unsupported or find no sources, it ends with `model_busy` instead, because the wording was never read. Access refusals do not change.

The API process keeps this state in memory, and the API runs as one process. With several, a state request that reaches another process gets 404 and the chat shows its usual progress text.

## Evidence

`report_evidence` stores, per accepted query: tenant, run, owner, resource, report key, the model's original SQL, the executed (deparsed) SQL, bound parameters, typed columns (`integer`, `decimal`, `date`, `text`, `boolean`), rows (decimals as exact strings), row count, semantics (intent, verified window/statuses/measures, join probe result), dataset fingerprint (`niletech-0.1.6:<normalized fingerprint>`), policy epoch, execution time and `result_sha256` over a canonical JSON of those fields. Rows cannot be updated (trigger, all roles) or deleted by the application role. Table cells and citations reference evidence by `{evidence_id, row, column}`. Rejected queries' results are never stored.

## Verification outcomes

`verification.label` on a published result:

| Label | Meaning |
| --- | --- |
| `figures_verified_narrative_dev_checked` | Query meaning and join multiplicity verified; every figure equals evidence exactly; each narrative sentence passed deterministic claim checks and scored ≥ 0.5 entailment from the **development NLI baseline** (uncalibrated; not the M7 trained checker) |
| `figures_verified_sentences_calculated` | Same deterministic verification of every query; the sentences of a comparison, an average or a stated amount were calculated from the verified rows by fixed rules (`narrative` = `calculated`); no model wrote them and no checker is needed |
| `figures_verified_structured_only` | Same deterministic verification; no narrative shown because the checker or model was unavailable, or no draft passed within the repair bound (`narrative` = `withheld_checker_unavailable`, `withheld_model_unavailable`, `withheld_model_busy` or `withheld_failed_verification`) |

`verification.inference_mode` is `gateway` or `fake`; fake runs also carry `inference_label` and are never model evidence.

## Quote

`POST /api/v1/chat` takes an optional `quote` (at most 2,000 characters): text the employee selected in the chat and quoted. The model reads the question with it, as it reads the last questions of the conversation (inside `<quote>` tags, as data), and fixed rules allow the quote's numbers and periods in the reworded question like an earlier question's. The quote is saved with the turn (`chat_turns.quote`, migration 0022) and returned as `quote` in `GET /api/v1/conversations/{id}`. It is text the employee chose to send, so it cannot widen what they may see.
