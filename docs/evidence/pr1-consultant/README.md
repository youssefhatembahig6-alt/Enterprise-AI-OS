# PR 1 evidence: Business Consultant on internal evidence (17 Dec 2026)

Everything here ran on disposable services: PostgreSQL 17.6, Redis 7.4.5, Qdrant 1.15.4 and
Mailpit 1.27.11 on high local ports, with throwaway databases. The running NileTech app, its
databases and volumes were not touched, and the live app is not migrated to 0033.

The web app offers only Google sign-in, so for the screenshots a test token from the
disposable API's password sign-in was handed to the app's own sign-in callback in the
browser. That was test harness only; no product code was changed for it.

## Screenshots

Screenshots 01–10 were taken at ef808bd, before the review corrections; the layout is the same. Screenshots 11–17 were taken after the second review corrections, on the live model (Qwen3-8B on the Colab gateway). To sign in for them, a local test-only proxy answered the web app's Google sign-in with the disposable test executive's password session; no product code was changed for it.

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
| 11-approved-budget-selects-live-model.jpg | Approved EUR 500,000 budget (control): the conveyor is selected, the only costed option within it | live gateway |
| 12-approved-budget-alternatives-live-model.jpg | Same brief: options table, "Used for the decision" budget, calculations | live gateway |
| 13-proposed-budget-is-scenario-only-live-model.jpg | Budget awaiting approval: no preference; the figure is "Scenario only, not the company's budget" | live gateway |
| 14-two-budgets-one-document-live-model.jpg | One approved document with EUR 500,000 and EUR 400,000: unresolved, no preference | live gateway |
| 15-proposed-budget-arabic-rtl-live-model.jpg | The proposed-budget question asked in Arabic: same decision, right-to-left | live gateway |
| 16-proposed-budget-arabic-scenarios-live-model.jpg | Same, budgets, scenarios and calculations in Arabic, scenario calculations tagged | live gateway |
| 17-riyadh-approved-q2-2027-live-model.jpg | Riyadh: approved 18 November 2026 for a Q2 2027 office; the budget still binds and Phase recruitment is preferred | live gateway |

After recalculating Riyadh with phased = 1,850,000, both costed options are over the
USD 1,800,000 budget (by 150,000 and 50,000). The corrected brief prefers nothing, says to
take the decision back to the budget owner or re-plan, and says that holding commitments
while the cost of postponing is established is an interim step, not a choice shown to be
better (scenario G below).

## Live model, before and after the review corrections

`live-model-eval.json` holds every run. They used the Colab gateway (Qwen/Qwen3-8B-AWQ,
4,096-token context) and a disposable server that read the gateway settings from `.env`
without printing them. CI uses deterministic model doubles; these runs are separate from it.

| Scenario | ef808bd (before) | Corrected: action and preference | Model text published | Time before → after |
|---|---|---|---|---|
| A Riyadh (phased 1,720,000) | Phase recruitment, written by the model | select: Phase recruitment (only costed option inside the approved budget; Postpone marked unknown) | yes, 4 sentences | 52 → 34 s |
| B Discount 25% (sales user) | none | seek_approval: VP Sales and CFO; approval kept apart from profitability | yes | 52 → 18 s |
| C Q1 → Q2 net sales (finance user) | none | investigate: figures show what changed, not why | yes | 30 → 28 s |
| D USD 500k product | insufficient_evidence | gather: list of missing information | yes | 30 → 30 s |
| E Riyadh as sales user (no budget visible) | **Phase recruitment** ("most cost-effective") | unbudgeted: no preference until a spending limit is confirmed | yes | 54 → 31 s |
| F Egyptian Arabic, no costs | **Open the Riyadh branch now** | facts_only: no preference; Arabic decision text from the rules | yes, Arabic | 63 → 45 s |
| G Riyadh, phased 1,850,000 (new) | not run | replan: both costed options over budget, no preference, escalate | yes | → 37 s |

E and F were the review's two critical defects showing on the live model: a preference with
no budget to check against, and a preference with no costs at all. Both now publish no
preference. In every corrected run the recommendation, preferred option, per-option
feasibility and calculations come from the typed decision, and `check_brief` passed at
compose, after translation and before publish.

Per-stage time on the corrected code (seconds, final run): understanding 3.7–5.6, retrieval
0–2.3, SQL 0.1, explanation 10–30, translation 6 (F only), verification under 0.1.
Most of the time is the one explanation call.

### What changed in reliability, measured

- First run of the corrected code: every brief published with the right decision, but 6 of
  7 explanations were refused whole because one sentence mentioned budget or approval, and
  runs took 93–211 s.
- Constrained decoding (sending the reply schema as `response_format`) was the slowdown.
  The same prompts straight to the gateway: question reading 34 s with the schema against 5 s
  without, the explanation 69 s against 15 s. It is now an opt-in setting,
  `CONSULTANT_CONSTRAINED_DECODING`, off by default. Validation is unchanged: strict typed
  models with no extra keys and bounded sizes.
- Without the schema the 8B model first wrote the wrong shape (lists as text, pretty-printed
  JSON that ran out of tokens). The prompt now shows the exact shape and asks for compact
  one-line JSON. The token limit was not raised.
- A reply of the wrong shape is still refused whole. Within a well-formed reply, a sentence
  that names a figure, a budget/cost/approval/profit/compliance conclusion, another option,
  a wrong direction of change, an unknown option or an unknown evidence id is left out on its
  own and recorded in `stats.rejections` (`consult_judge_sentences`). Each run left out one or
  two such sentences; none was published. This is a choice for the owner to judge: it raises
  how often the model's explanation appears, while every published sentence passes every check.
- F's translation: the Arabic amount pattern matched «الفرع» ("the branch") as «الف»
  ("thousand") and refused correct translations. Amount words are now matched as whole words.

### Example, scenario E (Riyadh question as the sales user)

Before (ef808bd): "Based on available data, phased recruitment is the most cost-effective
option compared to full expansion…", with Phase recruitment preferred although the sales
user can see no budget.

After: "No approved budget was found to check the costed options against. Do not choose
between them until the spending limit is confirmed." All three options are marked unknown;
the model adds only "Postponing the project lacks a defined cost or benefit assessment".

## Second review (Codex, `f36a092`): budget authority

Thirteen live runs in `live-model-eval.json` (`second_review`). A–G repeat the earlier
scenarios with the same results (Riyadh still selects Phase recruitment against the
approved USD 1,800,000, approved 18 November 2026 for Q2 2027). H–M are new:

| Scenario | Before (`f36a092`, by the reproduction) | After, live model |
|---|---|---|
| H budget awaiting approval | "the approved budget", conveyor preferred | unbudgeted, no preference; EUR 500,000 shown only as a scenario |
| I budget rejected by the board | same | unbudgeted, no preference; "rejected; it gives no spending authority" |
| J two approved budgets in one document | the first (EUR 500,000) used, conveyor preferred | unbudgeted, no preference; the conflict is shown |
| K approval dated 1 October 2027 | treated as binding today | unbudgeted, no preference; "approved only from 2027-10-01, after today", scenario only |
| L approved control | conveyor preferred | conveyor preferred (unchanged) |
| M H asked in Arabic | — | same decision as H; first run lost the amounts ("600,000 euros" after translation was not read), fixed: currency names are now read |

The restricted sales user's Riyadh brief (E) again contains no executive document, budget,
date or title. Briefs took 16–47 s.

The first H–M run returned no documents for three cases: the five synthetic site
documents differed only by site name and one name was three letters long, below the
four-letter minimum for subject words. The documents were made distinct (different goods
per site, a longer name); that was a test-data problem, not a decision change.
