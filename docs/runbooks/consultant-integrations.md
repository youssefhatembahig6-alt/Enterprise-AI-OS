# Runbook — Consultant integrations (Google Docs, Odoo, Jira, Slack, web search)

Design: [ADR 1001](../adr/1001-consultant-integrations-foundation.md). Status: PR 0 foundation. Live provider reads are added per provider in PRs 2–6; until then each provider works against the offline fakes only.

## 1. What is off by default

Nothing changes for a tenant until an operator does all of these, per provider:

1. Switch the connector on: Admin → Tenant settings (or `PUT /api/v1/admin/tenant/settings` with the full `enabled_connectors` list).
2. Grant each operation to roles or groups: `PUT /api/v1/admin/integrations/policies` (`{"operation": "odoo.read_invoices", "enabled": true, "allowed_groups": ["finance-team"]}`). No row means nobody.
3. Allowlist objects (not for web search): `POST /api/v1/admin/integrations/sources` (`odoo` company ID, `jira` project key, `slack` channel ID; one Slack channel in v1). Google Docs selections are made by each user for themselves.
4. Connect: tenant connections (Odoo, Slack, web search) are connected by the operator's successful **Test**; personal connections (Docs, Jira) by each user.
5. Slack only: map each reader to their Slack member ID: `PUT /api/v1/admin/integrations/slack-mappings`.

The `consultant` pack switch is also off; it is used from PR 1.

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

1. Operator: Admin → Tenant settings → switch on **odoo**.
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
