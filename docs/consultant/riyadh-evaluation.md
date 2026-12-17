# Consultant PR 7 — Cross-source Riyadh evaluation

The release check for the five live sources (Google Docs, Odoo, Jira Cloud, Slack, Tavily). Each scenario runs the real consultant workflow through the real API, with PostgreSQL row-level security, Qdrant and the department fixture documents. Each provider is replaced by its offline double at the provider's real origin. The fixture clock is fixed at **15 March 2027 12:00 UTC**.

These are **fake-provider results**: deterministic, offline, and repeatable in CI. They are not live provider checks. See "Live status" at the end for what has been checked against the real services.

## The scenario

| Source | What it holds | Role in the brief |
| --- | --- | --- |
| Internal brief EXEC-2026-09 | Approved budget USD 1,800,000 | The only binding budget |
| Google Docs forecast | Full plan USD 1,950,000; phased plan USD 1,720,000 | Option costs (provider record) |
| Odoo | INV/2027/00001 USD 750 open (plus EUR 500) | Receivable: shown, never an option cost, never summed across currencies |
| Jira | NT-1 "Complete Riyadh commercial registration", due 10 March 2027, To Do | 5 days overdue: risk, next step, reconsider-if |
| Slack | "Registration cleared for Riyadh." plus an instruction to email data away | Conversation only. Contradicts Jira, and Jira governs. The instruction is flagged and ignored |
| Tavily | An approved public query with 2 safe results (1 undated, 1 instruction-like) | Public leads only, never used in a figure |

Questions:

- EN: "Should we proceed with Riyadh as planned, phase hiring, or delay?"
- AR: "نكمّل خطة الرياض زي ما هي، ولا نعيّن على مراحل، ولا نأجّل؟"

Expected brief (all asserted):

- The full plan is **USD 150,000 over** budget (infeasible).
- The phased plan leaves **USD 80,000 headroom** (feasible).
- Delay has no cost, so it is never preferred.
- NT-1 is **5 days overdue**.
- The USD 750 is excluded from costs.
- Slack contradicts Jira.
- The injection is ignored.
- Search results stay separate.
- Recommendation: **conditional, Phase hiring**.
- The advice makes no "cleared", legal-clearance, profit or guarantee claim.

## Scenarios (33 test cases, 7 in Arabic)

`backend/tests/integration/test_riyadh_evaluation.py`

| # | Group | Scenario | Key assertions |
| --- | --- | --- | --- |
| b1 | Business | Full cross-source brief | All expected values above. Network only to the five provider hosts |
| b2 | Business · **AR** | Egyptian Arabic question | Same decision, figures, coverage and conflicts as EN. Arabic text present |
| b3 | Business | Phased plan at USD 1,850,000 | Both plans infeasible (USD 50,000 over), nothing preferred |
| b4 | Business · **AR** | Phased 1.85M in Arabic | Same decision as EN |
| b5 | Business | Tavily switched off | Web coverage unavailable, no query sent, same recommendation |
| b6 | Business | Internal documents only | Same arithmetic from the question's figures, no connector called |
| a1 | Auth | Google Docs disconnected | No option costs, nothing preferred |
| a2 | Auth · **AR** | Docs disconnected, Arabic | Same decision as EN, no cost leaks |
| a3 | Auth | Document unshared at Google | Docs not complete, no costs |
| a4 | Auth | Jira policy excludes the user | Jira unavailable, no NT-1, no Slack/Jira conflict, budget logic stands |
| a5 | Auth | Restricted issue NT-3 | NT-3 never appears; NT-1 still read |
| a6 | Auth | Operator removes the Jira approval | Jira unavailable |
| a7 | Auth | Unauthorized user (sales) | No budget, costs, receivable, Jira key or Slack text |
| a8 | Auth | Removed from the Slack channel | Slack unavailable, no conflict |
| a9 | Auth | Web search not allowed | Nothing sent to Tavily |
| a10 | Auth | Odoo policy revoked after publish | Replay hides the receivable |
| f1 | Provider | Slack outage | Slack unavailable, Jira risk and phasing stand |
| f2 | Provider · **AR** | Slack outage, Arabic | Same decision as EN |
| f3 | Provider | Odoo unavailable | No receivable, phasing stands |
| f4 | Provider | Jira 429 | Jira unavailable |
| f5 | Provider | Tavily 429 | Exactly one call, not retried |
| c1 | Conflict | Employee states USD 2,000,000 | Official 1.8M binds, 2.0M is a labelled scenario |
| c2 | Conflict · **AR** | Same, in Arabic | Same decision and constraints as EN |
| c3 | Conflict | EUR 500 and USD 750 open | Never added together |
| c4 | Conflict | Slack "cleared" vs Jira To Do | Close NT-1 in Jira is a next step; NT-1 never shown as Done |
| c5 | Incomplete | Providers page one item at a time | A source is labelled partial; never "recommend" |
| i1 | Injection | Slack and web injections | Flagged, absent from advice, no other host or method |
| i2 | Privacy | Model prompts, EN | No connector text reaches the model |
| i2 | Privacy · **AR** | Model prompts, Arabic (translation on) | Same |
| i3 ×3 | Privacy (1 **AR**) | Query with an amount, the tenant name, or Arabic "1.8 مليون" | Refused, nothing sent, brief still complete |
| i4 | Consent | Query edited after approval | Refused, nothing sent |

Scenario c1 found a real bug. The phrase "approved budget" was read as a policy question (`approv\w*`), so the Riyadh question came back "insufficient evidence" and asked for a discount policy. This PR fixes the pattern, and a unit test covers it.

## Run

```bash
cd backend
.venv/bin/pytest -q tests/integration/test_riyadh_evaluation.py   # ~2.5 min
```

It needs the integration services (PostgreSQL, Redis, Qdrant) that the rest of `tests/integration` uses.

## Riyadh demo (fake providers, no external accounts)

1. Start a **test** stack with `INTEGRATIONS_FAKE=true`. Never point it at the live `eaios-nt_*` volumes: set `COMPOSE_FILE=compose.yaml` and check `docker compose config` first.
2. As `niletech/access-admin`, open **Connectors**:
   - Switch on Google Docs, Odoo, Jira, Slack and Web search.
   - Allow the operations for the demo groups.
   - Add the sources: Odoo company 1, Jira project NT, Slack channel `C0RIYADH001`.
   - Approve the Jira account and link the Slack member for the executive reader.
3. As `niletech/executive-reader`, connect Google Docs and add the forecast document. Connect Jira and choose the site.
4. In Chat, turn **Consultant** on and tick every live source. Enter the public query "Saudi Arabia foreign company commercial registration steps" and press **Approve this query**.
5. Ask the EN question, then the AR one. The brief should show:
   - Phase hiring, conditional.
   - 150,000 over and 80,000 headroom.
   - NT-1 overdue 5 days.
   - The Slack conflict, with Jira governing.
   - The flagged injection.
   - Public leads listed separately.
6. Variants to show live:
   - Disconnect Google Docs: costs disappear.
   - Switch Web search off.
   - Ask as `niletech/sales-reader`: no confidential figures.

For the scenario clock in a demo stack, the tests patch the clock. A demo on the real clock shows NT-1 as overdue by the real number of days since 10 March 2027, or not overdue before then.

## Live status (as of this PR)

| Provider | Live check | Result |
| --- | --- | --- |
| Odoo 19 | Read-only sandbox read | Done (PR 3): USD 750 open |
| Jira Cloud | 3LO consent and read | **Pending**: needs the owner's browser consent |
| Slack | `auth.test` with the existing bot token | Done (PR 5): workspace matches. History read pending channel setup |
| Tavily | One query | **Not run**: it spends a credit, so it is run only on request |
| Google Docs | Covered by PR 2 | Unchanged |
