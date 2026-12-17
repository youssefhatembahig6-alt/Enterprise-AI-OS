# ADR 1003 — Live business sources in the AI Business Consultant

Status: accepted for PRs 3–7 (17 December 2026). Builds on ADR 1001 (integrations) and ADR 1002 (consultant on internal evidence).

## Decision

1. **One read path.** The consultant reads Google Docs, Odoo, Jira, Slack and web search only through `IntegrationService.read`, acting for the run's owner (`app.consultant.connectors.Caller`, re-read from the database). All six policy layers, the between-page rechecks and the after-read recheck apply unchanged. No second client, no admin token for readers.
2. **Opt-in per run.** Live sources are consultant source keys (`google_docs`, `odoo`, `jira`, `slack`, `web_search`) that are never in the default set. The composer offers only sources that are connected and allowed for the person.
3. **Rules, not the model, read connector data.** `connectors.py` turns records into typed statements (English and Arabic templates), calculations (`calc.total`, `calc.days_past`) and conflicts. Connector text is never placed in the explanation model's data block, so it can never act as an instruction.
4. **Separate from internal evidence.** Connector items are numbered after internal evidence and are not passed to `reconcile` or `choose_budget`: a document, an ERP record, a chat or a search result can never become budget authority. Google Docs cost tables may only supply option *costs*, matched to options by plain meaning (`current/as planned/continue` → full, `phase/staged` → phased).
5. **Financial separation.** Odoo totals are per document kind and currency, only from complete reads, and are receivables excluded from option costs. The verified SQL report governs its own baseline; a disagreement for the same quarter is a value conflict and the figures are never added.
6. **Revocation.** The brief records the integration evidence IDs it used (`result.connector_evidence`). `evidence_still_allowed` (database only) re-checks switch, policy, connection generation, allowlist and the 12-hour lifetime at publication and on every replay; the evidence link re-checks before opening. Any loss hides the whole brief.
7. **Conflicts keep a brief conditional.** Material connector conflicts or gaps downgrade `recommend` to `conditional`; they never create a preference.

## Consequences

- A connector-backed brief stops replaying 12 hours after its reads; the employee runs it again for current data.
- Docs citations opened from a brief ask for a fresh preview (a run has no browser session).
- Each provider PR adds one reader to `_READERS` and its signals; the shared layer does not change.
