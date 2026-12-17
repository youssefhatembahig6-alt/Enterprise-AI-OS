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
5. Reader: Connectors → Business sources → Odoo → **Preview**: two posted invoices, USD 750 open and a separate EUR invoice; no draft, refund or cancelled record.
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
| Web search | **Tavily** (replaces Brave). Key file prepared; `WEB_SEARCH_API_KEY_FILE` stays unset until PR 6, and the settings refuse a Tavily key file for the current Brave adapter | PR 6 |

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
