# Runbook — Consultant integrations (Google Docs, Odoo, Jira, Slack, web search)

Design: [ADR 1001](../adr/1001-consultant-integrations-foundation.md) (integrations) and [ADR 1002](../adr/1002-consultant-internal-evidence.md) (consultant). Status: PR 0 foundation merged; PR 1 adds the consultant on internal evidence (section 7). Live provider reads are added per provider in PRs 2–6; until then each provider works against the offline fakes only, and the consultant never uses them.

## 1. What is off by default

Nothing changes for a tenant until an operator does all of these, per provider:

1. Switch the connector on: Admin → Tenant settings (or `PUT /api/v1/admin/tenant/settings` with the full `enabled_connectors` list).
2. Grant each operation to roles or groups: `PUT /api/v1/admin/integrations/policies` (`{"operation": "odoo.read_invoices", "enabled": true, "allowed_groups": ["finance-team"]}`). No row means nobody.
3. Allowlist objects (not for web search): `POST /api/v1/admin/integrations/sources` (`odoo` company ID, `jira` project key, `slack` channel ID; one Slack channel in v1). Google Docs selections are made by each user for themselves.
4. Connect: tenant connections (Odoo, Slack, web search) are connected by the operator's successful **Test**; personal connections (Docs, Jira) by each user.
5. Slack only: map each reader to their Slack member ID: `PUT /api/v1/admin/integrations/slack-mappings`.

The `consultant` pack switch is also off; it turns on Consultant mode (section 7).

## 2. Server configuration

Template with placeholders: [`infra/integrations.env.example`](../../infra/integrations.env.example). Secret values go in files under `INTEGRATION_SECRETS_DIR` (default `./var/secrets/integrations`, git-ignored), `chmod 600` or `640`, mounted read-only at `/run/secrets/eaios-integrations` in `api`, `worker` and `worker-background`. Never put a value in `.env`, Git, chat or screenshots.

Check readiness (prints presence and shape only, never values):

```bash
python3 scripts/dev.py integrations-status
```

or inside any backend container: `python -m app.cli integrations-status`.

## 3. Offline demonstration (no credentials)

`INTEGRATIONS_FAKE=true` answers every provider from `backend/app/integrations/fakes.py`. It is refused when `EAIOS_ENV=production`. Every card says "Fake" and every API answer has `"fake": true`. Use it only on a development stack or a disposable test stack — never on the live demo stack.

Sequence for one fake read (operator = `access.admin@niletech.example`, reader = `finance.reader@niletech.example`):

1. Operator: switch on **odoo** (its Business sources card, or Admin → Tenant settings).

   Concurrency rules:
   - A card switch changes only its own provider, in one statement on the locked settings row, so two operators switching different providers both win.
   - The settings page sends the version it loaded, and a stale save is refused with 409 `settings_changed`. It can never re-enable a connector that someone else just turned off.
   - A first switch-on seeds only missing policies, and never touches an existing policy or an explicit denial. Web search is seeded **off** because it is paid and leaves the company, so enable its policy explicitly.
2. Operator: `PUT /api/v1/admin/integrations/policies` `{"operation":"odoo.read_invoices","enabled":true,"allowed_groups":["finance-team"]}`.
3. Operator: Connectors → Business sources → Odoo → **Test** (connects the tenant link).
4. Operator: `POST /api/v1/admin/integrations/sources` `{"provider":"odoo","external_ref":"1","label":"NileTech KSA","allowed_groups":["finance-team"]}`.
5. Reader: Connectors → Business sources → Odoo → **Preview**: two posted invoices (USD 750 open, a separate EUR invoice) and the posted refund listed apart, with totals per currency; no draft or cancelled record.
6. Sales reader: the Odoo card says "No access"; the API answers `403 operation_not_allowed`.

## 4. Disable, disconnect, roll back

- **Stop one provider now:** remove it from the tenant's connectors (Admin → Tenant settings). Every read, in-flight page and evidence recheck fails closed at its next check. Other providers keep working.
- **Disconnect:** operators disconnect tenant links, users their own bindings (Connectors → Disconnect, or `POST /api/v1/connectors/{provider}/disconnect`). This is a *local unlink*: a new generation, sealed tokens erased, every old citation `revoked`. The card states whether revocation at the provider is confirmed; revoke the app at the provider too when it says so.
- **Revoke credentials:** delete or replace the secret file; rotate the key at the provider.
- **Roll back the code:** disable the flags first, keep `audit_events`. Downgrading migration 0032 drops the integration tables (connections, policies, sources, mappings, evidence references, usage) and removes the new switch values from every tenant row. Do not downgrade a shared database without a reviewed backup and restore path.

## 5. Logs and audit

Audit events `integration.read`, `integration.test`, `integration.connect`, `integration.disconnect`, `integration.admin` record actor, tenant, operation, decision, a short reason code, counts, provider call count and duration. Never query text, message text, amounts, record names, URLs, tokens or provider error bodies.

## 6. Failure meanings

| Code / outcome | Meaning | Action |
|---|---|---|
| `disabled` | tenant switch off | operator switches it on |
| `operation_not_allowed` | no policy grant for the caller | operator grants the operation |
| `setup_needed` | no connection (or disconnected) | operator Test, or user Connect |
| `identity_not_mapped` | Slack reader not mapped | operator maps the member ID after checking it |
| `no_sources` / `source_not_allowed` | nothing allowlisted for this user / a selected source is not theirs | operator or user selects sources |
| `changed_during_read` | access, connection or sources changed mid-read; nothing shown | retry |
| `rate_limited` | provider asked to wait | retry after `retry_after_seconds` |
| `unavailable` | timeout, provider error, bad response | retry; other providers unaffected |
| `not_configured` (503) | server files or values missing | run `integrations-status` |

## 7. Business Consultant (PR 1)

### Turn it on

1. Migrate: `0033_consultant_runs` (adds the `consultant` run kind and `consultant_requests`). On the live stack this needs a coordinated restart; do not migrate it without the owner.
2. Admin → Tenant settings → switch on the **consultant** pack (or add `consultant` to `enabled_packs` with `PUT /api/v1/admin/tenant/settings`). Nothing else is needed: it reads documents and the verified sales report through the employee's existing permissions.
3. In the chat, **Consultant** appears beside the sources picker. Switch it on, choose sources (documents, policies, verified sales reports) and ask.

Optional: `CONSULTANT_CONSTRAINED_DECODING=true` sends the reply schema to the model as `response_format`. Leave it off with the current vLLM deployment: it made generation 4–7× slower in the 17 December measurement. Replies are validated the same way either way.

Turn it off by removing the pack: new requests get `403 capability_disabled`, a running brief is withheld at publication, and saved briefs stop replaying.

### Demonstrations (development or disposable stack)

| Who | Ask (Consultant on) | Expect |
|---|---|---|
| `executive.reader` | Should NileTech continue with the Riyadh expansion, phase recruitment or postpone the project? Full expansion: USD 1,950,000. Phased expansion: USD 1,720,000. | Conditional; full expansion over the approved USD 1.8 million by 150,000; phased leaves 80,000 and saves 230,000; phased preferred; the deferral's cost and the benefits listed as missing; citations to EXEC-2026-09 |
| same, then edit *Phased expansion* to 1,850,000 → **Recalculate** | | A new turn: both costed options over budget (150,000 and 50,000); no option preferred; "take the decision back to the budget owner or re-plan"; pausing while the deferral is costed is shown as an interim step, never as the better option |
| `sales.reader` | Should we offer a customer a 25% discount on a standard one-year contract? | VP Sales and the CFO must approve; profitability unknown (cost and margin missing) |
| `finance.reader` (sources: verified sales reports) | How did net sales change from Q1 2026 to Q2 2026? | Verified figures and an 11.0% change; causes listed as missing; nothing about 2027 |
| any | Should NileTech invest USD 500,000 in a new product? | Insufficient evidence; expected revenue, total costs, market demand, available budget |
| `sales.reader` | the Riyadh question | No executive figures, titles or citations; only the employee's own figures |
| `executive.reader` | إحنا المفروض نفتح فرع الرياض دلوقتي ولا نأجل الموضوع؟ … | The same status, options, figures and missing items as the English question; the recommendation and every rule sentence in Arabic (written by the rules, not translated); quotes stay in English |

The documents are the department fixtures (`python3 scripts/department_documents.py apply`).

### Evaluation

- CI (deterministic model double): `backend/tests/unit/test_consultant_rules.py` (rules, calculations, validation), `backend/tests/unit/test_consultant_decisions.py` (the review's contradiction cases, every combination of feasible, over-budget and unknown options, malformed model replies, evidence relevance and conflicts, English and Arabic consistency) and `backend/tests/integration/test_consultant.py` (scenarios A–G and security through the real API, PostgreSQL and Qdrant, and the migration round trip). Run them with the disposable services in `TEST_DATABASE_ADMIN_URL`, `TEST_REDIS_URL`, `TEST_QDRANT_URL`.
- Live model (reported separately): with the Colab gateway serving and a stack where the consultant pack is on, ask the table above and record per question: status, action, preferred option, each option's feasibility, `authored_by` (did the model's explanation pass validation), `stats.rejections`, `stats.timings` (seconds per stage: understand, retrieve_documents, retrieve_policies, sql_analysis, analyse, explain, translate, verification, total), the calculation results and whether every citation opens. The run's `stats` hold the frame, plan, evidence counts and model errors; they never hold evidence text.
- Frozen evaluation families and the canonical NileTech dataset are not changed by PR 1.

### Failure meanings

| What the employee sees | Meaning |
|---|---|
| "Needs one detail" | the clarification rule fired (no discount size, no decision named, money without currency, mixed currencies) |
| Insufficient evidence | no usable evidence, an investment without revenue/costs/demand, or no matching policy tier |
| `authored_by: rules` | the model was unavailable or its explanation failed validation twice; the rules' brief stands (the decision itself never depends on the model) |
| No option preferred, "re-plan" | every costed option is over the binding budget; the variances are shown |
| No option preferred, "confirm the budget" | no approved budget was found (the figure is proposed, pending, draft, rejected, revoked, superseded, expired, approved with a later date, or has no status), or the evidence gives different approved budgets that revision, scope and approval dates do not settle. The conflicts list says which and why |
| A budget shown only under Scenarios | a proposed or future-dated figure: analysed, never the company's budget |
| Brief hidden on reopen | a cited document or the dataset is no longer readable, or the pack was switched off |

### External infrastructure status (17 December 2026)

Values are never written here. Check presence with `python3 scripts/dev.py integrations-status`.

| Provider | Prepared by the owner | Used from |
|---|---|---|
| Google Docs | demo folder with the synthetic Riyadh Expansion Forecast | PR 2 |
| Odoo 19 | sandbox database `niletech_demo`, company 1, its own compose project `../niletech-odoo`, reachable from the app network through `COMPOSE_FILE=compose.yaml:../niletech-odoo/link.yaml` (keep this); read-only reporting user and API key file (expires 7 March 2027). Do not reinstall Odoo, merge its database with the app's or count the same financial record from both systems | PR 3 |
| Jira Cloud | test site and project NT; resource-level 3LO app with `read:jira-work`, `read:me` (`offline_access` to be added for refresh); callback `/connectors/jira/callback` on localhost | PR 4 |
| Slack | internal app (`channels:read`, `channels:history`, `users:read`), bot token file present; do not request another token | PR 5 |
| Web search | **Tavily** (the Brave adapter was removed in PR 6). `WEB_SEARCH_API_KEY_FILE` must name the Tavily key; a key file named for another provider is refused | PR 6 |

### Roll back PR 1

**Preferred rollback: switch the pack off.** Remove `consultant` from the tenant's packs. New consultant requests get `403 capability_disabled`, running briefs are withheld at publication and saved briefs stop replaying. Nothing is deleted, so switching it back on restores everything. Reverting the PR 1 code while leaving migration 0033 applied is also safe: the table and the widened checks are unused.

**Downgrading 0033 is destructive.** `alembic downgrade 0032_consultant_integrations` deletes every consultant run (with its events, jobs, answer sources and chat turns) and the `consultant_requests` table, then restores the earlier kind and handler checks. It changes nothing else: on an isolated database the downgrade and the re-upgrade leave report runs, legal and document answers, conversations, Google and other integrations, users, roles and grants byte-for-byte identical (`test_migration_0033_downgrade_keeps_everything_but_consultant_records`). Deleted consultant briefs do not come back after a re-upgrade.

Never run the downgrade against the running application. If a downgrade is required:

1. Stop the API and workers (no consultant run may be in flight).
2. Take a backup and check it can be read:

   ```bash
   docker compose exec postgres pg_dump -U postgres -d eaios -Fc > var/backups/eaios-before-0033-downgrade.dump
   ```

   ```bash
   pg_restore --list var/backups/eaios-before-0033-downgrade.dump | head
   ```

3. Rehearse the downgrade on a copy restored into a disposable database, and compare row counts of the tables other than `consultant_requests`.
4. Run the downgrade on the stopped stack, then start it with the PR 1 code reverted.
5. To undo, restore the backup into the stopped stack's database (`pg_restore --clean`). It replaces all data with the state at backup time.

## 8. Odoo 19 (PR 3)

### What is read

| Operation | Model and fixed domain | Fields (verified with `fields_get` on the sandbox, 17 Dec 2026) |
|---|---|---|
| `odoo.read_sales_orders` | `sale.order`, `state = sale`, `date_order` from the first day 00:00 to before the day after the last | name, company, order date, state, currency, untaxed, tax, total |
| `odoo.read_invoices` | `account.move`, `move_type in (out_invoice, out_refund)`, `state = posted`, invoice date in range | name, company, type, invoice and due dates, state, currency, untaxed, tax, total, residual, payment state, origin |

No partner, contact, product or line data. Requests carry only a date range (at most 400 days) and a limit (at most 80); the model, method, fields, domain and context are fixed in code. Pages are ordered by `id`, deduplicated, at most 3 per read; a cut result is `truncated` and never totalled. Amounts are `Decimal`; `untaxed + tax` must equal `total` and the residual must be within the total, otherwise the read is `unavailable`. Totals are per document kind (invoice, refund, order) and per currency; currencies are never converted. The open amount is Odoo's residual at retrieval time: a receivable, not revenue and not cash.

The connection **Test** checks the key, the database, every field of both models (`fields_get`) and that a record of the configured company is visible. The reporting user cannot read `res.company` or `res.partner` (by design), so the test never uses them.

### Configure (operator)

1. `.env`: `ODOO_BASE_URL` (container-reachable origin, e.g. `http://172.30.84.10:8069` on the `niletech_erp_link` network; HTTPS is required in production), `ODOO_DATABASE=niletech_demo`, `ODOO_COMPANY_ID=1`, `ODOO_API_KEY_FILE=/run/secrets/eaios-integrations/odoo.key`. Keep `COMPOSE_FILE=compose.yaml:../niletech-odoo/link.yaml`.
2. Recreate `api`, `worker`, `worker-background`; run `python3 scripts/dev.py integrations-status`.
3. Connectors → Business sources → Odoo: turn the switch on (an operator's first switch-on grants invoices to `finance-team` and orders to finance, sales and executive teams; adjust with the policies API), press **Test**, then allowlist the company: `POST /api/v1/admin/integrations/sources` `{"provider":"odoo","external_ref":"1","label":"NileTech Solutions","allowed_groups":["finance-team","executive-management-team"]}`.

### Live check (17 Dec 2026, real adapter against the sandbox from the host)

`test` → ok, "NileTech Solutions · niletech_demo". Invoices 2026: `INV/2026/00001` USD 1,150 total, 400 settled, **750 open**; `INV/2026/00002` EUR 230 open, totalled separately; the draft invoice excluded. Orders: `S00001` only (the cancelled `S00002` and draft `S00004` excluded). Company 2 → denied without a call.

### In the Consultant

Select **Odoo** under *Live business sources* in the Consultant menu. The brief lists each record as a live record with its retrieval time; per-currency open totals cite their invoices; overdue invoices get a days-past-due calculation; open amounts are stated as receivables and excluded from option costs. When verified sales and Odoo orders cover the same quarter and differ by more than 0.5%, the brief shows a value conflict and the verified report governs; the two are never added. Coverage applies to the operations granted to the employee when the Consultant plans the read. For example, an executive with only the sales order grant sees **Odoo (sales orders only): complete** when the order read succeeds in full. The Consultant skips the invoice request. Each planned read still goes through all authorization checks. Saved briefs retain their original coverage, including older briefs without a scope label.

### Troubleshooting

| Symptom | Cause | Action |
|---|---|---|
| Test: `schema_mismatch` | a field was renamed or removed in Odoo | compare with `fields_get`; update the adapter and this runbook before enabling |
| Test: `forbidden` | key revoked, user lost its read group | check the reporting user in Odoo |
| Test: `unreachable` | containers not on `niletech_erp_link`, or Odoo stopped | `docker compose ps` in `../niletech-odoo`; recreate the app containers |
| Preview `unavailable` / `invalid_response` | amounts did not add up or a residual outside the total | inspect the record in Odoo; nothing is shown until it is consistent |
| Consultant coverage `partial` | a planned read was truncated, or one succeeded and another failed | check read limits and the integration audit for failures or access changes |

### Roll back PR 3

Switch Odoo off on its card (or remove `odoo` from the connectors). No migration is added by PR 3; reverting the code leaves stored evidence references that expire after 12 hours.

## 9. Jira Cloud (PR 4)

### How an employee connects

1. Connectors → Business sources → Jira Cloud → **Connect**. The app opens Atlassian's consent page (`https://auth.atlassian.com/authorize`, scopes `read:jira-work read:me offline_access`) in a pop-up, or the system browser in the desktop app.
2. Atlassian redirects to `/connectors/jira/callback`. The request is one-use, expires after 10 minutes and is bound to the tenant, the employee, their sign-in session and the connection generation at the start. A newer **Connect**, a disconnect, an ended session, the switch turned off or the permission removed in between stops it (the code is never exchanged).
3. The callback refuses scopes beyond the three above, verifies the account with `/me`, lists the sites the grant reaches (`accessible-resources`), and stores the access and rotating refresh tokens sealed under `INTEGRATION_TOKEN_KEY_FILE` (associated data: provider, tenant, connection, generation, purpose). One Atlassian account binds to one employee per tenant.
4. The card shows **Waiting for approval** until an operator approves the account (the operator sees it on the same card: email, account name, Atlassian account ID → **Approve**). Then **Choose a site**: nothing is read until the employee picks one. Changing the site is a new generation: earlier Jira citations stop opening.

   **Issue visibility after a read.** Before a Jira citation opens, and before a stored brief with Jira evidence is replayed, the server runs a fixed `project in (...) AND key in (...)` search with the reader's own grant.
   - An issue the reader can no longer see is `revoked` and no link is returned. A brief that used it is hidden whole, so no key, title, count or fact leaks.
   - If the check cannot run (outage, expired grant), the result is also hidden.
   - A "blocked by" link to an issue the reader did not get back is never shown.

### Token lifecycle

- The access token is refreshed under the connection's row lock (one refresh for concurrent reads); Atlassian's new refresh token replaces the old one in the same transaction.
- Refused refresh (`invalid_grant`, revoked at Atlassian, 90 days unused) or a different `/me` account → the connection is `expired`, tokens are erased, the card says **Reconnect**. A transient failure (timeout, 5xx) keeps the connection.
- **Disconnect** erases the tokens here; Atlassian has no revocation call for these apps, so the card reports *revocation pending*: the employee removes the app at `id.atlassian.com` → Profile → Connected apps.

### What is read

`/rest/api/3/search/jql` with `nextPageToken`, JQL built only from validated values (allowlisted project keys, issue keys, open/done, a due-before date): never user-written JQL. Fields: summary, status, due date, updated, issue links. A blocker is an explicit *is blocked by* link to an issue visible in the same read; restricted or inaccessible linked issues are omitted without key, title or count.

### In the Consultant

Overdue = open issue whose due date is before the run's as-of date (whole calendar days, cited calculation). A Done issue is never overdue. Completion comes only from the Jira status, never from a summary or a mention in Slack or a document. Issue text that reads like an instruction is flagged as a risk and ignored.

### Configure (operator)

- `.env`: `JIRA_CLIENT_FILE=/run/secrets/eaios-integrations/jira-client.json` (`client_id`, `client_secret`), `INTEGRATION_TOKEN_KEY_FILE=/run/secrets/eaios-integrations/token.key`, `JIRA_REDIRECT_URI=http://localhost:8000/connectors/jira/callback` (must equal the Atlassian app's callback URL).
- Migration `0036_jira_oauth` (requests table, lookup function, `jira` identity mappings), on top of `0035_evidence_verification`. Roll back: `alembic downgrade 0035_evidence_verification` removes Jira approvals and pending requests. Connections and evidence stay but stop reading, because there is no approval. Disconnect first and revoke the app at Atlassian by hand.
- Allowlist the project: `POST /api/v1/admin/integrations/sources` `{"provider":"jira","external_ref":"NT","label":"Riyadh expansion","allowed_groups":["all-staff"]}`.

### Personal data reporting (Atlassian requirement for sharing the app)

The app stores Atlassian account IDs for longer than 24 hours: the account `/me` verified on each connection, its label, and each administrator-approved mapping. Before the Atlassian app's distribution can be set to sharing, so that employees other than the app's owner can consent, Atlassian requires the Personal Data Reporting API.

- **What runs:** the beat task `report-jira-accounts` (`app.tasks.integrations.report_jira_accounts`) runs hourly.
  - It sends `POST https://api.atlassian.com/app/report-accounts/` with `{"accounts":[{"accountId","updatedAt"}]}`, with at most 90 accounts per request. `updatedAt` is the oldest time the app retrieved that account (`connected_at` or the mapping's `verified_at`).
  - Each account is reported at most once per cycle (`jira_account_reports`, migration `0039_jira_account_reports`), so most runs send nothing.
  - The call uses the access token of one connected Jira employee in the tenant, refreshed like a read. A 3LO app has no app-level token. Atlassian recommends the app owner's token, so connect the owner's account if you can.
  - Only one run reports at a time: a PostgreSQL advisory lock is held for the run and released if the worker dies.
  - An account stored in two tenants is sent once per run, and the answer is applied in both.
- **Cycle:** 7 days by default. Atlassian may return a `Cycle-Period` header that the app must follow instead. The current guide (updated 17 Dec 2026) does not document the header's format.
  - The app reads it as whole seconds (like `Retry-After`) or an ISO-8601 duration (`P14D`, `PT36H`), on 200 and 204 answers.
  - Accepted values run from 1 hour to 365 days. The value is stored app-wide in `jira_report_state.cycle_seconds` (`cycle_from_header = true`) and survives restarts.
  - A missing header keeps the last stored period. An unreadable or out-of-range header is logged (`jira_report_cycle_period_invalid`) and also keeps it.
- **Answers are validated strictly.** Only `204` (nothing to do) and `200` with `{"accounts":[{"accountId","status"}]}` are accepted. A `200` is refused whole if any of these holds:
  - the body is not that object
  - the list is empty
  - an entry lacks a field
  - an entry names an account that was not sent
  - a status is other than `closed`/`updated`
  - the same account has two different statuses

  Any other success status is refused too. A refused answer marks nothing reported and acts on nothing; the run stops (`jira_report_invalid_answer`) and a later run sends the batch again.
- **`closed`:** erasure happens in two steps.
  1. One committed transaction records the request (`jira_account_reports.status = closed`, with the connections holding the account) and cuts access at once: tokens are deleted, and the connection becomes `disconnected` (`last_error_code = account_closed`, new generation). Saved briefs that cited it stop opening from this point.
  2. One erasure transaction removes the account ID and label, the site list, the approved mapping, the Jira evidence (deleted as each evidence owner, for the per-user row-level policy) and the `closed` row itself, and writes an audit event `integration.jira_account_closed` per affected employee.

  If step 2 fails, all of it rolls back and the `closed` row stays. Every later run finishes pending erasures first, without calling Atlassian and even while a `Retry-After` holds. Repeating an erasure changes nothing.
- **`updated`:** the stored label is dropped. The next connect stores a fresh one.
- **Reconnecting with a different Atlassian account** on the same connection deletes the previous account's Jira evidence in the same transaction. The old account ID is no longer stored or reported, so its evidence could not be erased later.
- **`429`:** nothing is marked reported. `Retry-After` (seconds, or an HTTP date) is stored app-wide in `jira_report_state.not_before`, capped at 7 days, or 1 hour when the header is missing or unreadable. No report is sent before then, across tenants and worker restarts. The first hourly run after it resumes. A `5xx` that sends `Retry-After` is honoured the same way; any `5xx` stops the run. A `401`/`403` skips only that tenant.
- **No token:** a tenant that stores accounts but has no connected employee is skipped and logged (`jira_report_no_token`, with a count but no IDs). Its accounts are not reported until someone in that tenant connects. This is a compliance gap that the operator must close by connecting an account.
- No tokens or account IDs are logged.
- **Roll back:** `alembic downgrade 0038_web_approvals` drops `jira_account_reports`, `jira_report_state` and the tenant lookup function. With the code reverted, reporting stops. Set the Atlassian app back to "Not sharing" first, because a shared app must report. Finish any pending erasure first: check that `SELECT count(*) FROM jira_account_reports WHERE status = 'closed'` returns 0.

### Live check

Pending: it needs a person to approve the consent page in a browser with the test Atlassian account. Offline, the live code path is tested against Atlassian doubles (`tests/integration/test_jira_oauth.py`).

## 10. Slack (PR 5)

### Upgrade check

Before upgrading past 0036, run this check with the migration role on the approved database copy, then again during the maintenance window. It must return no rows. If it returns a tenant, have its operator choose the one channel to keep and remove the extra source through the admin API before retrying. Migration 0037 refuses duplicates.

```sql
SELECT tenant_id, count(*) FROM integration_sources
WHERE provider = 'slack' AND active AND owner_user_id IS NULL
GROUP BY tenant_id HAVING count(*) > 1;
```

### What is read

One workspace (`SLACK_WORKSPACE_ID`), one allowlisted public channel, for one employee whose Slack member ID an operator has linked (Connectors → Business sources → Slack → *Slack account links*). The existing bot token (`SLACK_BOT_TOKEN_FILE`) is used. No posting, no search, no DMs, no files.

Before **every** read, and again before a Slack citation opens, the app checks at Slack and fails closed:

| Call | Must hold |
|---|---|
| `auth.test` | the token's workspace is the configured one; the workspace URL is `https://<name>.slack.com/` |
| `users.info` (linked member) | exists in this workspace; not deleted, not a guest (`is_restricted`/`is_ultra_restricted`), not external (`is_stranger`), not a bot |
| `conversations.info` | public channel of this workspace; not archived, private, shared (`is_shared`, `is_ext_shared`, `is_org_shared`, pending), DM or group DM |
| `conversations.members` (paged) | both the bot and the linked member are members now |

Then `conversations.history`: last 7 days (at most 14), at most 50 messages, cursor-paginated, de-duplicated. Kept: people's top-level messages. Dropped: bots, joins and other subtypes, thread replies, file shares, deleted-message tombstones. Edited messages are marked. Each item has a permalink built from the verified workspace URL and is shown as *Conversation, not approval*. A 429 returns `rate_limited` with Retry-After (never retried).

### In the Consultant

Slack messages are conversation: they never approve anything or change a Jira status. A message that claims completion ("cleared", "done", "approved" …) about an issue Jira still shows open is a **status conflict** (Jira governs) and keeps the brief conditional. Text that reads like an instruction is flagged and ignored. Outage, a removed member, a deactivated or guest account, or a non-matching link leave Slack `unavailable` in coverage; the rest of the brief stands.

### Configure (operator)

1. `.env`: `SLACK_BOT_TOKEN_FILE=/run/secrets/eaios-integrations/slack-bot.token`, `SLACK_WORKSPACE_ID=T…`. Bot scopes: `channels:read`, `channels:history`, `users:read`.
2. Switch Slack on, **Test** (`auth.test`), allowlist the channel: `POST /api/v1/admin/integrations/sources` `{"provider":"slack","external_ref":"C…","label":"#nt-riyadh-demo","allowed_groups":["all-staff"]}`. Only one channel is allowed: migration `0037_slack_one_channel` enforces one active shared channel per tenant, so a concurrent second add is refused with 409 `one_channel_only`. The upgrade stops if a tenant already has two; remove one first. Then invite the bot to the channel and link employees' member IDs.
3. **After publication.** Replay of a stored brief and every Slack citation run the full eligibility check again at Slack: workspace, linked member active and not a guest, channel public, unarchived and unshared, and both the bot and the member in it. Removal from the channel, archiving, deactivation or an unreachable Slack hides the whole brief and refuses the link.

### Live check (17 Dec 2026)

`auth.test` with the configured bot token: ok, workspace matches `SLACK_WORKSPACE_ID` (1 call, read-only). Channel and member checks and history are offline-tested only: the demo channel ID and member IDs are still pending.

## 11. Public web search with Tavily (PR 6)

### What is sent

Only the exact query the employee approved, to `https://api.tavily.com/search` (POST, `Authorization: Bearer` with the Tavily key, no redirects), with fixed options: `max_results ≤ 5`, `search_depth: basic` (1 API credit), `topic: general`, no generated answer, no raw page content, no images. Nothing from the conversation, documents, Slack, Jira, Odoo or financial results is ever added. The key must look like a Tavily key (`tvly-…`) or it is not sent.

### Consent

- The employee ticks *Web search* in the Consultant menu (or uses the card preview), types a public query and presses **Approve this query**. The dialog states the exact text, the provider (Tavily, api.tavily.com) and the cost (1 search credit of today's budget).
- **The approval is issued and kept by the server** (`POST /api/v1/connectors/web_search/approvals`, migration `0038_web_approvals`). Pressing the button asks the server; it checks the employee may search, screens the text and checks the budget, and only then records an approval bound to the tenant, the employee, the SHA-256 of the exact text (inner spaces collapsed), the provider and destination (`web_search`, `api.tavily.com`), the purpose (`preview` for the connector card, `consultant` for one Consultant question) and an expiry 10 minutes later. The approval row stores no query text. The Consultant request can still contain it. Submit the exact query returned by the approval endpoint, including its inner spacing. Rows are tenant-isolated and personal under row-level security; the app role can only set `consumed_at`.
- **Single use, atomically.** Before the one outbound call the server takes a per-tenant transaction advisory lock, screens again, checks both limits, marks the approval consumed (`UPDATE … WHERE consumed_at IS NULL AND expires_at > now … RETURNING`) and reserves the quota slot, all in one transaction that commits before Tavily is called. A reused, concurrent, edited, expired, other-purpose or another employee's approval is refused (`approval_used` or `query_not_approved`) and nothing is sent: one approval allows at most one outbound query, across every API and worker process. A client-made SHA-256 is no longer accepted.
- **Screen** (`app/integrations/web_screen.py`), applied when approving and again at use, whatever the approval. Text is normalized first (Unicode NFKC, case folding, zero-width and bidi controls removed, Cyrillic and Greek look-alikes mapped to Latin, Arabic diacritics and tatweel removed, alef/yaa/taa marbuta unified, Arabic-Indic and Persian digits mapped). Refused: emails, links, internal host names, IPv4/IPv6 addresses, UUIDs, long numbers, money and amounts with scale words (English and Arabic), secrets and key prefixes, Jira keys, Slack and Atlassian account IDs, invoice and order numbers, confidential wording (English and Arabic), and private names matched as whole words or phrases at any length: the tenant's name and slug, every user's full name, email and mailbox name, every customer name (`sales_customers`), and every linked Slack or Atlassian account. A name of six or more letters also matches with the spaces removed. There is no 2,000-user or 5,000-customer cut-off: every row is read under the tenant's row-level security, and if any list cannot be read whole (an error, or more than 200,000 names) nothing is sent (`query_check_unavailable`). A first name alone is not a private term; the full name is. **Arabic renderings of Latin names** (D1, fixed 18 Dec 2026): a Latin private name is also refused when written in Arabic letters («نايلتك», «نايل تك سوليوشنز», «نيل تك», «النايلتيك», mixed «نايل tech»). Both sides are reduced to a consonant skeleton: vowels and long-vowel letters dropped, sound-alike letters merged, Arabic proclitics removed in their fixed order, including stacked ones (at most one conjunction wa-/fa-, one preposition bi-/ka-/li- and the article al-, so «وبالنايلتك», «وبنايلتك» and «وللنايلتك» are refused too; review of PR #111), doubled letters collapsed. Only windows of query words that contain Arabic script are checked this way, never a window containing a separate Arabic function word (إلى، في، من، ذلك …), and only names whose skeleton has at least four consonants, so ordinary Arabic words are not refused. Against the live tenant's 205 private names, 0 of 98 ordinary Arabic business questions were refused (many with stacked prefixes) and 11 of 11 company-name variants were.
- Limits: `WEB_SEARCH_DAILY_TENANT_BUDGET` per tenant per day, `WEB_SEARCH_HOURLY_USER_LIMIT` per employee per hour, checked when approving and again, under the lock, at use. A 429 from Tavily returns Retry-After and is never retried.

### Retention and processing (owner to confirm)

- **On our side:** the approval row keeps only the SHA-256 of the query, never its text; the audit log records the decision without the text; results are stored as integration evidence (title, domain, URL, snippet, dates) under the same personal, tenant-isolated retention as other connector evidence, and are deleted with it.
- **At Tavily:** the query text and our API key reach Tavily. How long Tavily keeps queries, whether it uses them for training or analytics, and where it processes them were **not verified** in this work: no Tavily terms or data processing agreement were reviewed and no live call was made. Before switching web search on for real staff, the owner should confirm Tavily's retention, processing location and sub-processors against the company's policy and record the decision here.

### Results

At most five HTTPS links to public hosts (no IP literals, `localhost`, `.local`, `.internal`, `.corp`, `.lan`, `.intranet`, private or link-local addresses), de-duplicated by host and path. Each shows title, domain, URL, retrieval time and publication date or "date not stated". Snippets are **public leads, not verified evidence**: pages are never fetched, and leads never enter a figure, a status or the recommendation. Instruction-like snippets are flagged and ignored.

### Configure

`.env`: `WEB_SEARCH_API_KEY_FILE=/run/secrets/eaios-integrations/tavily.key`; recreate the API and workers; switch *Web search* on and **Test** (checks the key's presence and shape only: a test query would spend credit). Roll back: switch it off or unset the key file.

### Live check

Not run by default, because one minimal live query spends a credit. To run it, use the card preview with a public query such as "Saudi Arabia foreign company commercial registration steps".

## 12. Live sources in the Consultant (PRs 3–6)

- Off unless the employee ticks a live source in the Consultant menu; only connected sources with an allowed operation can be ticked.
- Each read is `IntegrationService.read` with the run owner's identity (all six policy layers, rechecks between pages and after).
- Connector text never reaches the explanation model; the rules turn records into typed statements in English and Arabic.
- The brief stores the IDs of the connector evidence it used. Publication, every replay and every **Check and open** re-check them against the current switch, policy, connection generation and allowlist; evidence older than 12 hours expires. One lost source hides the whole brief.
- Coverage per source: `complete`, `partial`, `none` (nothing matched), `unavailable` (off, denied, broken or busy, deliberately not distinguished), `not_requested`.
