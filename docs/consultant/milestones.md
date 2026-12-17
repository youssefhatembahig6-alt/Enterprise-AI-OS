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

## PR 1 — Consultant with internal evidence (branch `feat/consultant-pr1-internal-decision-intelligence`)

- ☑ ADR 1002, contract `contracts/consultant.md`, OpenAPI regenerated
- ☑ `consultant` run kind (migration 0033), explicit chat mode (auto routing unchanged), structured input stored per run
- ☑ Bounded 8-stage workflow; server capability registry (documents, policies, verified sales); connectors not used
- ☑ Evidence items with source, offsets, effective date, retrieval time, authorization, freshness; reconciliation of values, currencies, status, tax, staleness
- ☑ `Decimal` calculations with inputs, formula, units, rounding and refs; no model arithmetic
- ☑ Hard constraints before preferences; statuses by rule; model judgment validated with one repair, rule fallback
- ☑ Typed brief; statement kinds kept apart; recommendation never a verified fact
- ☑ Access: owner only, pack, every cited document and the dataset rechecked at publication, replay, citation and recalculation
- ☑ Recalculate with changed assumptions (new linked run in the same chat)
- ☑ Web: Consultant switch with sources, decision brief view, editable assumptions, Arabic/RTL, both themes
- ☑ Scenarios A–F in CI with the deterministic model double; restricted employee, cross-tenant, revocation mid-run and after, injection, malformed output, model unavailable, cancel
- ☑ Readiness HTTPS-or-local fix; Tavily recorded; Tavily key refused for the Brave adapter
- ☑ Live gateway evaluation (reported separately from the fake model, `docs/evidence/pr1-consultant/`)
- ☑ Codex review of `ef808bd` corrected: typed authoritative decision rendered in English and Arabic, three-state feasibility, strict model-reply schemas, whole-brief verification after composing, translating and before publishing, budget selection and hypothetical budgets as scenarios, relevance and dedup, stage timings, migration survival test and rollback steps
- ☑ Codex review of `f36a092` corrected: explicit financial authority with negation (only approved, current, unexpired figures bind; proposals are scenarios; rejected, revoked, superseded give none), approval, effective and expiry dates against an explicit evaluation date, every amount in a document kept with its role and scope, the same rules for policy versions, document status read from its opening chunks

## PR 2 — Google Docs (depends on 0, 1)

- ☐ Personal identity bound to the signed-in user; `documents.readonly` incremental consent
- ☐ Reuse Google routes and token store; Docs adapter live; wrong account and malicious link tests
- ☑ Owner: demo folder with the synthetic "Riyadh Expansion Forecast" (budget 1.8M, full 1.95M, phased 1.72M, 18 months; registration pending; revenue projections unavailable)
- ⧗ Owner: enable Docs API and add the scope

## PR 3 — Odoo (branch `feat/consultant-pr3-odoo`, depends on 0, 1)

- ☑ Fields verified with `fields_get` on the live sandbox; connection test no longer needs `res.company` (forbidden to the reporting user)
- ☑ Confirmed orders (whole last day included), posted invoices and refunds kept apart; drafts and cancelled excluded; amounts must add up
- ☑ Per-currency, per-kind totals only for complete reads; residual is a receivable, not revenue or cash; USD 1,000 + 150 tax − 400 = 750 open (unit, integration and live)
- ☑ Consultant: live sources selectable per run; shared connector layer (ADR 1003); Odoo records, open totals, days past due; excluded from option costs; SQL-vs-Odoo value conflicts; Google Docs cost tables become option costs against the approved budget
- ☑ Connector evidence re-checked at publication, replay and opening; finance-only invoices; cross-company denial; revocation hides the brief
- ☑ Web: Odoo preview with totals, invoices/orders choice, retrieval time, partial warning; brief evidence labels and "Check and open"
- ⧗ Live Odoo through the running app (needs the owner to set `ODOO_*` in `.env` and recreate containers)
- ☑ Owner: Odoo 19 sandbox `niletech_demo` (company 1), separate compose project `../niletech-odoo`, joined to the app network through `COMPOSE_FILE=compose.yaml:../niletech-odoo/link.yaml`; read-only reporting user; API key file (expires 7 March 2027). Do not reinstall, merge databases or double-count records with the SQL dataset

## PR 4 — Jira Cloud (depends on 0, 1)

- ☑ 3LO with bound state, `/connectors/jira/callback`, accessible-resources site selection, `/me` identity, serialized refresh (offline doubles; migration 0035)
- ☑ Admin-approved account mapping; consultant overdue/blocker rules from Jira status and links only
- ⧗ Live consent check with the test Atlassian account (needs a person in a browser)
- ☑ Owner: test site, project NT, resource-level 3LO app with `read:jira-work` and `read:me` (add `offline_access` for refresh in PR 4), callback `http://localhost:8000/connectors/jira/callback`

## PR 5 — Slack (depends on 0, 1)

- ☑ `auth.test`, `users.info`, `conversations.info`, `conversations.members` before every read and before a citation opens; permalinks; threads, files, bots, tombstones excluded
- ☑ Consultant: Slack is conversation; a completion claim against an open Jira issue is a status conflict
- ☑ Live `auth.test` with the existing bot token (17 Dec); channel/member live checks wait for the IDs
- ☑ Owner: internal app with `channels:read`, `channels:history`, `users:read`; bot token file present (do not request another)
- ⧗ Owner: `#nt-riyadh-demo` channel and member IDs

## PR 6 — Public web search with Tavily (depends on 0, 1)

- ☑ Brave adapter and fake replaced by Tavily (POST /search, fixed options, key shape check, no redirects)
- ☑ Full sanitizer (staff, customers, tenant, amounts, IDs, hosts, secrets), approval bound to the exact query with provider and cost shown, tenant/day and user/hour limits
- ⧗ One minimal live Tavily query (spends a credit; on request)
- ☑ Owner: Tavily key prepared at `var/secrets/integrations/tavily.key` (`/run/secrets/eaios-integrations/tavily.key`); `WEB_SEARCH_API_KEY_FILE` deliberately unset until PR 6

## PR 7 — Cross-source evaluation and release

- ☑ 33 deterministic Riyadh scenarios (7 Arabic): `docs/consultant/riyadh-evaluation.md`
- ☑ Fix: "approved budget" no longer read as a policy question
- ⧗ Live smoke per provider (Odoo done, Slack auth.test done, Jira and Tavily pending), rehearsal, rollback drill
