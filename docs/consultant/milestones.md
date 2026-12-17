# AI Business Consultant — milestone checklist

Assignment: `../planning/claude-consultant.md`. Owner tasks: `../planning/owner-setup.md`. Each PR targets `main` and is merged by the owner only. Status legend: ☑ done in the PR, ☐ open, ⧗ pending an owner action or live access.

## PR 0 — Shared foundation (branch `feat/consultant-pr0-foundation`)

- ☑ ADR with reuse decisions, permission matrix and closed-list inventory ([ADR 1001](../adr/1001-consultant-integrations-foundation.md))
- ☑ Tenant switches for `consultant`, `google_docs`, `odoo`, `jira`, `slack`, `web_search` (default off)
- ☑ Per-operation policies (roles/groups), object allowlists (shared and personal), Slack identity mappings
- ☑ Provider contract: typed bounded requests, normalized evidence, explicit outcomes, adapter protocol
- ☑ Guarded transport: fixed origins, HTTPS, no redirects, size cap, timeout/budget, one safe retry, Retry-After
- ☑ Adapters for all five against offline fakes (real paths and payload shapes)
- ☑ Recheck before each page, after the read and before a citation opens; generation-based invalidation
- ☑ Sealed tokens with a separate key and per-provider context; static keys from mounted files
- ☑ API: status, test, preview, start (fake), disconnect, evidence recheck, admin configuration
- ☑ Web: Business sources cards (disabled, setup needed, connected, expired, denied, error, disconnected), preview, approval-bound web query
- ☑ Fake mode refused in production; redacted readiness command; configuration template; runbook
- ☑ Tests: two users and a second tenant, copied object IDs, disabled switch / role removal / disconnect during a read, one provider failing, migration up and down
- ⧗ Desktop renderer smoke against the new cards (CI desktop job runs; no desktop-specific code changed)
- ⧗ Live provider checks: none in PR 0 by design

## PR 1 — Consultant with internal evidence (depends on 0)

- ☐ Consultant chat mode (English, Arabic), DecisionRequest, capability registry, consultant run kind
- ☐ Internal documents and verified reports through existing authorized services
- ☐ Deterministic money and date reconciliation, validation pass, decision brief UI
- ☐ Riyadh and discount-policy demonstrations; non-executive denial

## PR 2 — Google Docs (depends on 0, 1)

- ☐ Personal identity bound to the signed-in user; `documents.readonly` incremental consent
- ☐ Reuse Google routes and token store; Docs adapter live; wrong account and malicious link tests
- ⧗ Owner: enable Docs API, add scope, synthetic forecast document

## PR 3 — Odoo (depends on 0, 1)

- ☐ Verify fields against sandbox `/doc`; read-only user; company restriction; conflict flags with SQL
- ⧗ Owner: Odoo 19 sandbox with JSON-2, read-only integration user, API key file

## PR 4 — Jira Cloud (depends on 0, 1)

- ☐ 3LO with bound state, `/connectors/jira/callback`, accessible-resources site selection, `/me` identity, serialized refresh
- ⧗ Owner: test site, project NT, OAuth app, HTTPS callback origin

## PR 5 — Slack (depends on 0, 1)

- ☐ `auth.test`, `users.info`, `conversations.info`, `conversations.members` rechecks; permalinks
- ⧗ Owner: internal app, bot token file, `#nt-riyadh-demo`, member IDs

## PR 6 — Public web search (depends on 0, 1)

- ☐ Full sanitizer, confirmation dialog bound to the exact query, daily budget UI, storage rights
- ⧗ Owner: provider terms review, API key with spending limit

## PR 7 — Cross-source evaluation and release

- ☐ 30+ deterministic scenarios, bilingual, live smoke per provider, rehearsal, rollback drill
