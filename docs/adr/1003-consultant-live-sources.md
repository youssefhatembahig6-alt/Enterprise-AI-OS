# ADR 1003 — Live business sources in the AI Business Consultant

Status: accepted for PRs 3–7 (17 December 2026). Builds on ADR 1001 (integrations) and ADR 1002 (consultant on internal evidence).

## Decision

1. **One read path.** The consultant reads Google Docs, Odoo, Jira, Slack and web search only through `IntegrationService.read`, acting for the run's owner (`app.consultant.connectors.Caller`, re-read from the database). All six policy layers, the between-page rechecks and the after-read recheck apply unchanged. No second client, no admin token for readers.
2. **Opt-in per run.** Live sources are consultant source keys (`google_docs`, `odoo`, `jira`, `slack`, `web_search`) that are never in the default set. The composer offers only sources that are connected and allowed for the person.
3. **Rules, not the model, read connector data.** `connectors.py` turns records into typed statements (English and Arabic templates), calculations (`calc.total`, `calc.days_past`) and conflicts. Connector text is never placed in the explanation model's data block, so it can never act as an instruction.
4. **Separate from internal evidence.** Connector items are numbered after internal evidence and are not passed to `reconcile` or `choose_budget`: a document, an ERP record, a chat or a search result can never become budget authority. Google Docs cost tables may only supply option *costs*, matched to options by plain meaning (`current/as planned/continue` → full, `phase/staged` → phased).
5. **Financial separation.** Odoo totals are per document kind and currency, only from complete reads, and are receivables excluded from option costs. The verified SQL report governs its own baseline; a disagreement for the same quarter is a value conflict and the figures are never added.
6. **Revocation.** The brief records the integration evidence IDs it used (`result.connector_evidence`). `evidence_still_allowed` re-checks switch, policy, connection generation, allowlist and the 12-hour lifetime at publication and on every replay. The evidence link re-checks before opening. Any loss hides the whole brief.

   *Revised after the Codex review, 17 Dec 2026.* The first version was database-only, so it could not see a removal made at the provider: a document unshared at Google, an issue restricted in Jira, or a member removed from a Slack channel. The revised rules:
   - Evidence from **remote-access providers** (Google Docs, Jira, Slack) also needs `integration_evidence.verified_at` within 5 minutes (migration 0035).
   - **Replay, direct run retrieval, recalculation, Docs comparison and the evidence view** first call `IntegrationService.reverify`, which asks each provider about every stored object, outside any transaction. A confirmation sets `verified_at = now`. A refusal, timeout, error or missing check sets it to the epoch, so the brief is hidden at once.
   - **Paths that do not re-verify** (a quote of an old answer) refuse such briefs after 5 minutes.
   - **Odoo** access is decided by local groups and policies, so its evidence needs no remote step.
   - **Publication** rechecks remote evidence after composing the brief, before taking the publication lock. The final local policy check runs under that lock.
   - **Slack** (PR 5): the re-check is the full eligibility check (workspace, linked member active and not a guest, channel public, unarchived and unshared, bot and member both present). One active shared channel per tenant is enforced by a partial unique index (migration 0037), not only by the service.
8. **Web search approvals are server state** (*added after the Codex review, PR 6*). The first version accepted a SHA-256 the browser computed, which proved only that the browser knew the text. Now the server issues a single-use approval (migration 0038) bound to tenant, user, the SHA-256 of the exact text, provider, destination, purpose and a 10-minute expiry, after screening the text and checking the budget. At use, a per-tenant transaction advisory lock serializes screening, both quota checks, the consume (`UPDATE … WHERE consumed_at IS NULL … RETURNING`) and the quota reservation in one committed transaction before the single outbound call. The screen normalizes Unicode and Arabic, matches private names as whole words at any length, reads every name list whole and fails closed.
7. **Conflicts keep a brief conditional.** Material connector conflicts or gaps downgrade `recommend` to `conditional`; they never create a preference.

## Consequences

- A connector-backed brief stops replaying 12 hours after its reads; the employee runs it again for current data.
- Docs citations opened from a brief ask for a fresh preview (a run has no browser session).
- Each provider PR adds one reader to `_READERS` and its signals; the shared layer does not change.
