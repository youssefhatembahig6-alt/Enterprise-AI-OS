# PR 1 evidence: Business Consultant on internal evidence (17 Dec 2026)

Everything here ran on disposable services: PostgreSQL 17.6, Redis 7.4.5, Qdrant 1.15.4 and
Mailpit 1.27.11 on high local ports, with throwaway databases. The running NileTech app, its
databases and volumes were not touched, and the live app is not migrated to 0033.

The web app offers only Google sign-in, so for the screenshots a test token from the
disposable API's password sign-in was handed to the app's own sign-in callback in the
browser. That was test harness only; no product code was changed for it.

## Screenshots

| File | What it shows | Model |
|---|---|---|
| 01-riyadh-brief-en.jpg | Riyadh brief (scenario A): conditional, Phase recruitment preferred, alternatives table, calculations | fake (rules author the brief) |
| 02-calculation-expanded.jpg | A calculation opened: formula, inputs with their sources, rounding | fake |
| 03-edit-assumption.jpg | Changing "Phased expansion" to 1,850,000 | fake |
| 04-recalculated-and-citation.jpg | Recalculated brief and an opened citation (exact passage, text hash verified) | fake |
| 05-discount-sales-reader.jpg | Discount (B) as the sales user: VP Sales and CFO approval, kept apart from profitability | fake |
| 06-restricted-sales-user.jpg | Riyadh question as the sales user (E): no budget, no executive document; "approved budget" listed as missing | fake |
| 07-egyptian-arabic-rtl-live-model.jpg | Egyptian Arabic question (F), right-to-left brief | live gateway |
| 08-insufficient-evidence-live-model.jpg | USD 500,000 new product (D): insufficient_evidence and what management must provide | live gateway |
| 09-dark-theme.jpg | Same brief in dark theme | live gateway |
| 10-mobile-dark.jpg | 375 px phone width, no sideways overflow | live gateway |

After recalculating Riyadh with phased = 1,850,000, both costed options are over the
USD 1,800,000 budget (by 150,000 and 50,000). No option is preferred, and the brief says not
to commit until the budget, the costs or the deferral option change.

## Live model

`live-model-eval.json` holds the six scenarios run against the Colab gateway
(Qwen/Qwen3-8B-AWQ, 4,096-token context) on a disposable server that read the gateway
settings from `.env` without printing them. These results are reported separately from CI,
which uses deterministic model doubles.

| Scenario | Status | Preferred | Review accepted (before → after fix) | Time after fix |
|---|---|---|---|---|
| A Riyadh | conditional | Phase recruitment | no → no (cited ids not in the data block; rules' text kept) | 52 s |
| B Discount (sales user) | conditional | none | no → no (same) | 52 s |
| C Historical (finance user) | conditional | none | no → yes | 30 s |
| D USD 500k product | insufficient_evidence | none | no → yes | 30 s |
| E Riyadh as sales user | conditional | Phase recruitment | yes → yes | 54 s |
| F Egyptian Arabic | conditional, Arabic text | Open the Riyadh branch now | no → yes | 63 s |

The first run found that the 8B model's review used the full 350-token limit, so its JSON
was cut off and rejected in 5 of 6 scenarios. The review now asks for at most two one-sentence items with 600 tokens.

Observations:

- Every number in the briefs came from the deterministic calculations; the checks
  rejected any model statement with an unknown number or evidence id.
- E: the sales user's brief cites only the discount policy and the user's own figures,
  with no budget, executive document or count of withheld items.
- F: the model preferred "open now" while A preferred phasing. Both are labelled as
  judgment ("Recommendation is judgment"), the status stays conditional, and the
  Arabic text kept its negations (all-or-nothing translation check).
- C: net sales Q1 → Q2 2026 rose 11.0% (USD 80,934,385 → 89,841,424) from the verified query;
  the brief makes no causal claim and mentions no 2027 data.
- Retrieval sometimes adds facts that are unrelated but readable (for example policy
  version lines, or Riyadh facts in D's brief). They are exact quotes the user may open, not
  leaks, but they add noise; see the limitations in ADR 1002.
- Speed: about 30–65 s per brief on the 8B model (4 model calls, plus 1 for Arabic).
