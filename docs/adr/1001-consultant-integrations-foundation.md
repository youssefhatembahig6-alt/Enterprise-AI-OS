# ADR 1001 — Consultant integrations foundation (PR 0)

Status: Proposed (pending planning review). Base: `origin/main` 78cdb6d. Assignment: `../planning/claude-consultant.md` (PR 0) and `../planning/owner-setup.md`. Relates to: ADR 0103 (authorization reference policy), ADR 0403 (tenant configuration), ADR 0604 (Google connection). Implementation: `backend/app/integrations/`, `backend/app/api/integrations.py`, migration `0032_consultant_integrations`, `apps/web/src/integrations.ts`, `apps/web/src/IntegrationCards.tsx`. Operations: [docs/runbooks/consultant-integrations.md](../runbooks/consultant-integrations.md). Milestones: [docs/consultant/milestones.md](../consultant/milestones.md).

## Context

The AI Business Consultant (PR 1) must consult five new sources — Google Docs, Odoo, Jira Cloud, Slack and public web search — next to the existing documents and verified sales reports. Each source must be usable on its own, off by default, read-only, permission-checked on every use and replaceable by an offline fake. The existing app already has tenant switches (`tenant_settings`), a five-layer content policy, AES-GCM credential sealing for Google, an audit table and a connectors page. PR 0 builds the shared layer once so PRs 2–6 only add provider specifics.

## Decision

### 1. Reuse decisions (what was reused, what was not)

| Existing piece | Decision |
|---|---|
| `tenant_settings.enabled_packs` / `enabled_connectors` (ADR 0403) | **Reused** as the tenant switches. Packs gain `consultant`; connectors gain `google_docs`, `odoo`, `jira`, `slack`, `web_search`. CHECK constraints widened in 0032. No existing row changes, so everything is off. The admin settings screen lists them automatically (it renders `available_connectors`). |
| `require_connector` / `load_settings` | **Reused**: `policy.tenant_enabled` reads the current row on every check. |
| `repositories.identity.load_role_capabilities`, `load_groups` | **Reused** to rebuild the caller's roles and groups from PostgreSQL at each check (never from the request-time context), so role changes apply mid-read. |
| `security.policy.Capability.TENANT_CONFIG` | **Reused**: operators are tenant-wide `tenant.config` holders, as for Google. |
| `google/crypto.py` (AES-256-GCM, AAD binding) | **Reused functions** with a **separate key file** (`INTEGRATION_TOKEN_KEY_FILE`) and a distinct associated-data prefix `eaios-integration|<provider>|tenant|connection|generation|purpose`. |
| `google_connections` token store | **Not reused** for Jira. Google Docs (PR 2) will keep using the Google store and routes, with a personal identity; nothing in 0032 duplicates Google tokens. |
| `resources` / `grants` (document policy) | **Not reused** for provider objects: its `kind` constraint and every retrieval query assume documents and datasets. A small `integration_sources` allowlist avoids touching retrieval. |
| `connector_sources` / sync router | **Not reused**: those are scheduled syncs into the index. Integrations are live, user-initiated reads that are never indexed. |
| `record_audit_event` and `redact_value` | **Reused**; details hold provider, operation, outcome, counts, durations only. |
| `api/errors.ApiError`, `CurrentContext` | **Reused**: one error format, server-built context. |
| Connectors page, `connector-row` styles, `api.request` | **Reused** in the web client (the request helper is now exported). |

### 2. Provider contract

`app/integrations/contracts.py` defines closed vocabularies (providers, operations, scopes, states, outcomes, evidence kinds), typed request models per provider (Pydantic, `extra="forbid"`, bounded), normalized `Evidence`, `ReadResult`, `Budget` and the adapter protocol:

```
test(ctx, budget) -> TestResult            # no business data
read(ctx, typed_request, budget) -> ReadResult
reauthorize(ctx) -> code                   # "start_again" | "not_applicable"
disconnect(ctx) -> code                    # "local_only" | "remote_pending"
```

`status` is answered by the service from stored state. Request models never accept tenant, user, role, credential, origin, URL to fetch, model, Odoo domain or model name, raw JQL or SQL. A Google Docs link is reduced to its ID and never fetched.

### 3. Permission matrix

All six layers are evaluated from the database at each check (`policy.authorize`).

| Layer | Source of truth | Denial code | Applies to |
|---|---|---|---|
| 1 Tenant switch | `tenant_settings.enabled_connectors` | `disabled` | all |
| 2 Active user | `users.status`, `tenants.status` | `inactive` | all |
| 3 Operation | `integration_policies` row enabled and the user holds one of `allowed_roles` or is in one of `allowed_groups` (no row = nobody) | `operation_not_allowed` | each operation separately |
| 4 Connection | tenant row (Odoo, Slack, web) or the user's own binding (Docs, Jira) is `connected` | `setup_needed`, `expired`, `temporarily_unavailable` | all |
| 5 Identity mapping | `integration_identity_mappings` (administrator-verified) | `identity_not_mapped` | Slack |
| 6 Object allowlist | `integration_sources`: shared entries whose `allowed_groups` include the user, or the user's own personal selections. A request may pass `source_ids` to narrow; any unknown or foreign ID denies the whole request | `source_not_allowed`, `no_sources` | Docs, Odoo, Jira, Slack |

Who does what:

| Action | Operator (`tenant.config`, tenant-wide) | Granted user | Other user | Other tenant |
|---|---|---|---|---|
| See card state | yes, with configuration presence | yes | yes (`denied`/`disabled`) | own tenant only |
| Test tenant connection (Odoo, Slack, web) | yes; success connects | no (403) | no | no |
| Connect / test personal binding (Docs, Jira) | own only | own only | no (403 without the operation) | no |
| Preview read | only if also granted | yes | no | no (RLS) |
| Disconnect tenant connection | yes | no | no | no |
| Disconnect personal binding | own only | own only | no | no |
| Set policies, shared sources, Slack mappings | yes | no | no | no |
| Select personal Google Docs | if granted `docs.read_document` | yes | no | no |
| Recheck evidence | own evidence only | own evidence only | 404 | 404 |

The browser never supplies the effective identity; Slack identity comes only from the mapping table; Jira and Docs bindings are personal and never borrowed (an operator token is never used for readers).

### 4. Data model (migration 0032)

`integration_connections` (tenant row or personal binding, client-visible metadata, `generation`, `grant_version`, `remote_revocation`, partial unique indexes: one tenant row per provider, one binding per user per provider, one live binding per external identity), `integration_secrets` (sealed tokens only, separate table, never serialized), `integration_policies`, `integration_sources`, `integration_identity_mappings`, `integration_evidence` (references only: locator, content hash, generation, source, expiry; no provider text), `integration_usage` (web quota). All have tenant RLS with tenant-scoped composite foreign keys; evidence is additionally restricted to its owner by a restrictive policy. The app role cannot delete connections, policies or sources (they are deactivated or moved to a new generation). The downgrade removes the new values from every tenant row before narrowing the constraints. Tested both ways on a disposable database.

### 5. Read lifecycle

1. One short transaction: `authorize` (six layers), web-search approval/screen/quota, open the credential.
2. No transaction while the provider is called. A per-tenant semaphore allows two concurrent provider reads. Before every provider page the adapter calls `checkpoint()`, which re-runs `authorize` in a fresh transaction and compares the connection generation and the allowlisted objects. Any change raises `Cancelled` and no further page is requested.
3. One short transaction: re-authorize. If anything changed, the result is discarded and the caller gets `outcome: denied, detail_code: changed_during_read` with no evidence. Otherwise evidence references are stored and the read is audited.
4. Opening a citation calls `GET /connectors/evidence/{id}`: owner, expiry, all six layers, same connection generation and source still allowed. Disconnect, reconnect, a removed source or a lost role all return `revoked`.

Outcomes are explicit: `ok`, `empty`, `truncated`, `stale`, `unavailable`, `denied`, `rate_limited` (with `retry_after_seconds`). An unavailable or truncated source is never treated as zero or as a total. Completeness is `complete`, `partial` or `non_atomic` (several pages at different instants).

### 6. Transport rules (`integrations/http.py`)

Fixed origin per provider (Odoo's from operator configuration only), HTTPS except loopback/private hosts outside production, no redirects (3xx is an error), streamed responses cut at `INTEGRATION_MAX_RESPONSE_BYTES`, typed JSON parsing, `min(10 s, remaining of 45 s)` per call, at most 3 pages, one retry for timeouts and 502/503/504 within budget, never for 429 (Retry-After is returned), never for web search (each call spends quota). No path from a request, a model or a provider response is ever followed. Nothing logs URLs, query strings, headers or bodies.

### 7. Evidence and untrusted text

`Evidence` carries source, kind (`internal_record`, `company_policy`, `conversation`, `public_lead`, `user_assumption`, `computed_result`), precise locator, `observed_at` (UTC), effective dates, revision or content hash, classification, permitted display text or typed facts, `Decimal` money with ISO currency, and completeness. Provider text is display text marked `untrusted: true`; it is never placed in instructions, and no passage can trigger a tool, widen a search or choose a destination (the API has no such path). Slack messages are `conversation`, never approval. Web results are `public_lead` with `page_read: false`. In v1 every integration result is `session_only`: it is not written to chat history, titles, embeddings, scheduled tasks or exports, and evidence references expire after 12 hours.

### 8. Offline fakes

`integrations/fakes.py` answers at each provider's real origin and path through an injected `httpx.MockTransport`, with minimal realistic payloads from the synthetic Riyadh scenario (nested Docs tabs with a table and an excluded suggestion; Odoo confirmed and cancelled orders, posted USD invoice 1,000 + 150 with 750 open, EUR invoice, draft and refund; Jira NT issues including a restricted one, a malicious summary and blocker links; Slack messages with a bot post, a join, an edit and an injection; Brave results with unsafe, duplicate and undated links — the provider is now Tavily, see the note below). `INTEGRATIONS_FAKE=true` uses them for every provider and is refused when `EAIOS_ENV=production`. Every fake connection is labelled `fake` in the API and "Fake" in the UI.

### 9. Closed lists found and changed

| Place | Change |
|---|---|
| `tenant_settings_enabled_packs_check`, `…_enabled_connectors_check` | widened in 0032, narrowed again on downgrade |
| `app/tenancy/config.py` `PACKS`, `CONNECTORS` | new entries |
| `docs/openapi.json` + `tests/unit/test_openapi_published.py` path set | 15 new paths; no existing path or schema changed |
| `apps/web/src/integrations.ts` `PROVIDERS`, `OPERATIONS` unions | new; `test_vocabularies_match_migration_tenancy_and_web_client` keeps backend, migration and client in step |
| `compose.yaml` shared environment and secret mounts | new variables (all default off/empty) and a read-only mount on api, worker, worker-background |
| Not changed in PR 0 | `report_runs.kind` and `RUN_KIND_PACK` (PR 1 adds the consultant run kind), chat `mode` literal in `schemas/reports.py` and `api/reports.py` (PR 1), `connector_sources.kind` (integrations are not synced), seed fixtures (switches stay off) |

## Consequences

- Each provider can be enabled, granted, tested, disconnected and failed independently; one provider's error is isolated to its card and its reads.
- PR 1 consumes `IntegrationService.read(ctx, operation, request)` and gets normalized evidence with explicit outcomes, already permission-checked and re-checked.
- Live behaviour is not proven by PR 0. Each provider PR must run its live sandbox smoke test, including an actual access removal, before its switch is enabled for the demo tenant.

## Pending (tracked in the milestone checklist)

Personal Google identity binding and consent (PR 2), Odoo field verification against the sandbox `/doc` (PR 3), Jira 3LO with state binding, site selection and refresh serialization (PR 4), Slack membership and `users.info` rechecks (PR 5), full query sanitizer and confirmation binding to the UI dialog (PR 6). The Celery worker gets no integration code in PR 0; PR 1 calls the same `authorize` before and after each provider read from the run worker.

## Note (17 December 2026, PR 1)

Public web search will use **Tavily**, not Brave; PR 6 replaces the adapter and its fake (done: see the runbook, section 11). Until then `WEB_SEARCH_API_KEY_FILE` stays unset and the settings refuse a Tavily key file for the Brave adapter. PR 1 also fixed `integrations-status` reporting the private-network Odoo origin and the localhost Jira callback as missing HTTPS; it now applies the same HTTPS-or-local rule as the settings. See [ADR 1002](1002-consultant-internal-evidence.md).
