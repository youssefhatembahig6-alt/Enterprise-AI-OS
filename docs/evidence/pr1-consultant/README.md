# PR 1 evidence: Business Consultant on internal evidence (17 Dec 2026)

Everything here ran on disposable services: PostgreSQL 17.6, Redis 7.4.5, Qdrant 1.15.4 and
Mailpit 1.27.11 on high local ports, with throwaway databases. The running NileTech app, its
databases and volumes were not touched, and the live app is not migrated to 0033.

The web app offers only Google sign-in, so for the screenshots a test token from the
disposable API's password sign-in was handed to the app's own sign-in callback in the
browser. That was test harness only; no product code was changed for it.

## Screenshots

The screenshots were taken at ef808bd, before the review corrections. The layout is the same; the corrected brief adds a budget-state chip on each option, a "Trade-offs by option" section and "Budgets"/"Scenarios" sections, which the web tests cover.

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
