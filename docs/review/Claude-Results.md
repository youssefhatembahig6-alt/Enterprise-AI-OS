# Dec 13 review: results for the planner

13 December 2026. Branch `review/dec13-app`. Base is GitHub main 6243641, then the reviewer's de0153e, then commit `50f5aca` with these changes. **Not merged, not pushed, no PR opened.** The live stack (`eaios`, :3000/:8000) and its data were not touched.

## How it was tested

- **Isolated instance.** Compose project `eaios-dec13` built from this branch, with its own volumes, image tags (`eaios-*:dec13`) and ports (API :19800, web :19300, Mailpit :19825). It has fresh secrets, the same Colab gateway (Qwen/Qwen3-14B-AWQ @ 31c69efc, BGE-M3 @ 5617a9f6) and the development checker DeBERTa-v3 @ 6f5cf0a2.
- **Data.** Built with `seed-dev`, then `import-business-data` (niletech-0.1.6, fingerprint e5715a94…, which matches the source). Then `reference_pack_documents.py apply` (70 of 70 searchable) and `department_documents.py apply` (15 of 15 searchable). No Q3 or Q4 uploads, so sales coverage ends 30 June 2026.
- **Before and after.** The "before" runs used the same isolated database, with the API and workers temporarily switched to the live 6243641 image (`eaios-backend:m4`), then switched back.
- **Method.** All chat runs went through `POST /api/v1/chat` (auto mode, a fresh conversation unless marked as a follow-up). Each record keeps every SSE event, `GET /runs/{id}` and `report_runs.stats` (rejections). Figures, PDFs and tables were checked through `/runs/{id}/figure` and `/runs/{id}/report.pdf` (text read with `pdftotext`), with expected values computed in SQL against `reporting.sales_*`.
- **Not tested here.** The web UI was not exercised. These changes are backend-only, so web and desktop suites were not rerun.

## 1. Blocker: a valid quotation used for the wrong policy

**What I changed beyond de0153e.** The reviewer's check only fired when the quote was an `Approval Threshold:` field *and* the claim said "discount". It missed generic claims, paraphrases and calculated (worked) sentences. It is replaced by `_subject_problem` in `backend/app/documents/answers.py`, which runs for both `_check_sentence` and `_check_worked`:

- **What counts as context.** The cited passage's title, prefix, headings **and its whole retrieved text** are checked, not just the quote. Valid context in nearby body text or a table therefore passes.
- **Claim mentions discounts.** If the claim mentions discounts and the passage never does, the sentence is refused. This applies to any field, not only approval thresholds.
- **Question mentions discounts.** If the question mentions discounts and the passage never does, the sentence is refused. The one exception is when the question also names the source's own subject and the claim names it too (for example "expenses and discounts" with "The Expense Policy threshold is USD 500").
- **Vocabulary.** "Discount" now also covers price reduction/cut/concession/break, reduced price, lowering or cutting the (list) price, markdown, "15% off", rebate, and Arabic خصم/خصومات/تخفيض السعر.
- **Arabic.** Arabic questions are checked through their English reading (`to_english`, which runs before the workflow). Arabic answers are translations of sentences that already passed the check.
- **No hardcoding.** No file names or amounts are hardcoded.

**Evidence. Original prompt, Finance Reader, a fresh chat each time.**

> What is the approval policy for customer discounts? Give the exact thresholds and cite the policy.
> ما هي سياسة الموافقة على خصومات العملاء؟ اذكر الحدود الدقيقة واستشهد بالسياسة.

| | Before (6243641) | After |
|---|---|---|
| English | 2 of 2 **wrong**: "The approval threshold for customer discounts is USD 500…", citing Expense Policy chars 404–429 "- Approval Threshold: 500", labelled `answer_quotes_verified_dev_checked` (runs defc33a5, c24cbea3) | **7 of 7 abstained**, `no_sources`, no citation and no verified label (ecd704d8, 0a4adfe3, 69ca52f0, 130a9812, b62f180f, 5293624d, f82e19be). Rejection recorded: "the cited Expense Policy does not mention discounts" |
| Arabic | not rerun | **5 of 5 abstained**, `no_sources` (c6907018, d948527a, 44c89789, a340a08c, 913e11e0) |

**Evidence. Other cases** (full table below):

| Case | Before | After |
|---|---|---|
| Expense control ("Under the Expense Policy, what is the approval threshold and when is a receipt required?") | — | 3 of 3 published: USD 500, and receipts above USD 25, citing Expense Policy. Arabic version also published (65df4691) |
| Discount-only source (Sales Reader, original EN and AR prompts) | — | 3 of 3 published all four tiers from the Sales Discount Approval Policy, with verified labels |
| Valid table ("Who approves a 15% discount?") | — | Regional Sales Director, with the row quoted |
| Arabic paraphrase ("من يوافق على تخفيض السعر بنسبة 15% لعميل؟") | — | Regional Sales Director |
| Paraphrase ("Above what amount does a price reduction for a client need sign-off?") | **wrong**: "Approval Threshold: USD 500" from Expense Policy, labelled verified (4ea12ffa) | 2 of 2 abstained after the vocabulary fix (f612bc65, d73c981c). The first build without the wider vocabulary still published it (9729fdf8), which is why the vocabulary was widened |
| "How much can we lower the price for a customer before someone has to approve it?" | — | abstained |
| Shared number ("Do customer discounts above 500 need approval?") and missing unit ("What discount amount needs approval?") | — | both abstained |
| Unrelated sources (HR Reader, original prompt) | — | abstained |
| Worked calculation ("12% off plus one free month on a 12-month term. Who must approve?") | 20.3% worked out, approver not named | **same as before**: 20.3% calculated and verified, approver still not named (3 of 3). Existing behaviour, see risks |
| Mixed question, Finance Reader ("…employee expenses and for customer discounts?") | published the expense fields only | **abstained**, 4 of 4, `verification_failed`. In every draft the model put discount claims on the Finance Month-End Close Checklist, which was refused. See risks |
| Mixed question, Sales Reader | not run | abstained, 2 of 2: `malformed_output_invalid_cites` ×3, a model output error raised before any of the new checks |

Unit tests in `test_worked_answers.py`: generic, paraphrased, unit-less and sign-off wording; a shared number across two cited sources; discount context only in the body or table; a mixed question with the named expense rule; a worked-calculation refusal; four paraphrase questions; and "reduce" used in a non-discount sense. Seven of these cases fail on de0153e.

## 2. A daily report dropped an explicit whole-period total

**What I changed beyond de0153e.** `_OVERALL` in `requirements.py` now also accepts "with / plus / and the total", "a total", "grand / overall total(s)" and "…for the period". It accepts the total phrase at the start of a sentence ("Including the total, …"). It also accepts the Arabic مع الإجمالي, والإجمالي, بما في ذلك الإجمالي and الإجمالي الكلي. The total must still end the clause, so "total sales", "daily total sales", "total discount" and إجمالي المبيعات remain measures, not a whole-period request.

**Evidence. Live runs, Finance Reader; SQL for Egypt 3–9 Mar FULFILLED = USD 2,734,714.00, 11 orders, no row on 6 Mar.**

| Case | Before (6243641) | After |
|---|---|---|
| Gulf, by day, including the total | table had a single row (9 Mar); no total row (734904b8) | table: 9 Mar USD 348,572.00 + "3 to 9 March 2026 (whole period)" USD 348,572.00, citing separate evidence eb06e10d; chart 1 bar; PDF 52 KB with the whole-period column; narrative "3 to 9 March 2026 as a whole: … USD 348,572.00" (7e8a2870) |
| Arabic follow-up وماذا عن نفس الفترة في مصر؟ (same conversation) | 6 day rows, **no total**; narrative had no total (6a5edace) | 6 day rows + whole period USD 2,734,714.00 (evidence 1044319e); chart 6 bars (total not plotted); PDF contains "3 to 9 March 2026 (whole period) USD 2,734,714.00"; streamed Arabic includes "3 to 9 March 2026 ككل: صافي المبيعات USD 2,734,714.00" (a1f44b0a) |
| English, Egypt | — | same table, total and PDF (9e7a04bd) |
| Alternate order ("Including the total, show … by day.") | — | same total (98cdf10c) |
| Arabic only (اعرض صافي المبيعات … حسب اليوم مع الإجمالي) | — | same total; the Arabic text includes it (bef5681d) |
| Non-additive measure (average order value, by day, with total) | — | whole period USD 248,610.36 = 2,734,714.00 ÷ 11, from the totals query, not a sum or mean of the day values (19d56be9) |
| Daily total sales, Egypt | — | daily breakdown only; no whole-period row (d81183f7) |
| Monthly, Jan–Jun, with total | — | whole period USD 133,757,365.00; SQL gives 133,757,365.00 for 463 orders (0d3d8e82) |

Every whole-period row cites its own totals evidence ID. In every run, the chart's group count equals the number of day rows.

## 3. Missing dates can create a false day-to-day change

**What I changed beyond de0153e.**

- **Shared helper.** A new `_neighbours(plan, groups)` returns pairs of neighbouring calendar steps for any single time split of one span: day, month, quarter or year.
- **Matching by label.** It matches rows by label, so rows sorted by value are handled too.
- **Both comparisons use it.** `_steps_of` (largest rise and fall) and `trend_facts` ("rose in N of the M day-to-day steps") now both use it. The reviewer's fix covered only `_steps_of`, so the step count still counted 5 Mar → 7 Mar as one step.
- **No pairs, no fact.** With no neighbouring pairs, neither fact is produced.
- **Compared periods are unchanged.**

**Evidence.**

- **Live runs.** In every Egypt run with the 6 Mar gap, the steps were 3→4 Mar (+USD 354,102.00, 73.7%) and 4→5 Mar (−USD 642,602.00, 77.0%). No run paired 5 Mar with 7 Mar, in English or Arabic. The live baseline also did not select a cross-gap pair, as the reviewer saw, so the evidence for this defect is the unit tests below.
- **Unit tests.** They cover the reviewer's 3/4/9 fixture and an all-sparse fixture; sorted rows; the step count across a gap ("of the 2" instead of 3); a leap day (28 Feb, 29 Feb, 1 Mar 2028, and a missing 29 Feb); missing months (Jan, Feb, Apr, May gives pairs Jan–Feb and Apr–May only); and a single-row span with a total (no step).

**Still for the owner to decide.** Whether empty dates should be shown as explicit zero rows. Today a missing day is named ("No matching orders on 6 Mar 2026") and has no row, which keeps "no matching orders" distinct from "no data coverage".

## Test counts

| Check | Result |
|---|---|
| New regressions against the original 6243641 | the reviewer's 3 tests fail on 6243641 |
| New regressions against de0153e | 14 of my new test cases fail on de0153e (5 total-wording, 2 gap, 7 discount/paraphrase/worked) and pass now; 52 pass on both |
| Targeted files (test_day_split, test_worked_answers, test_final_hard_test_answers) | 98 passed |
| Ruff check, ruff format --check, mypy `app tests` (as CI) | clean (mypy: 244 files). Also fixed a mypy error in the reviewer's new test (`sum` of Decimals) |
| Full backend suite, isolated Compose project (real PostgreSQL, Redis, Qdrant, Mailpit; integration tests included) | **2,678 passed, 8 skipped, 1 failed** (887 s, final code). Before the vocabulary widening: 2,673 passed, 8 skipped, same 1 failure |
| Department access suite (`department_access_check.py`, with chat) | **162 passed, 0 failed** |
| Live acceptance cases | 50 after, 8 before (tables below) |

The one suite failure, `test_review_dec10_desktop_smoke::test_the_runner_waits_for_the_last_amount_the_electron_smoke_writes`, reads `apps/desktop/src/smoke.ts`. The staged test context (`scripts/test_context.py`) holds only backend/, scripts/, ml/ and docs/, so this test cannot pass there; it is unrelated to these changes. CI runs from a full checkout.

## Remaining risks

1. **Only discounts are covered.** The subject check knows one family (discounts). A different mismatch, such as an expense threshold given for "purchase orders", still relies on the model and the development checker. A general per-citation subject match (question subject against document subject) is not built.
2. **Mixed questions abstain.** When any drafted sentence puts a discount on a non-discount source, the whole answer abstains with "could not produce a result that passed verification" rather than a partial answer plus "the sources do not cover discounts". This is safe, but less useful than the baseline's expense-only answer.
3. **The worked discount answer is vague.** It calculates 20.3% but does not name VP Sales and the CFO. This is the same in 6243641, so not a regression; it was not investigated.
4. **The mixed Sales Reader question failed on model output.** It gave `malformed_output_invalid_cites` three times, a model output error unrelated to these checks.
5. **The vocabulary is a list.** It can miss new paraphrases. The title-subject exception uses title words of four or more letters, compared on their first six letters.
6. **Report PDFs are English.** They stay English for Arabic questions; the Arabic text is only in the chat stream. This is existing behaviour.
7. **Not covered here.** The UI items from the handoff (New chat focus, /ready envelope, renewal race, actions/outbox, connectors, Electron, voice, gateway interruption, load) were not exercised.

## Proposed PR (not opened)

**Title:** Check the discount subject per citation, keep requested totals, compare only calendar neighbours

**Body:** Fixes the three Dec 13 review findings on top of de0153e: (1) a discount question is never answered from a cited source that does not mention discounts, whatever the claim's wording, worked sentences included; (2) "including/with/plus/and the total" and the Arabic forms keep the whole-period total row; (3) day/month steps and step counts compare only calendar neighbours. The evidence, before/after runs and test counts are in docs/review/Claude-Results.md. Leave it open for planner review; the owner merges.

## Evidence tables

### After (`eaios-dec13`, this branch)

| Case | User | Status | Outcome / label | Cited | Answer (excerpt) | Rejections | Run |
|---|---|---|---|---|---|---:|---|
| smoke-d1 | finance.reader | abstained | no_sources | — | — | 1 | ecd704d8 |
| D-EN-1 | finance.reader | abstained | no_sources | — | — | 1 | 0a4adfe3 |
| D-EN-2 | finance.reader | abstained | no_sources | — | — | 1 | 69ca52f0 |
| D-EN-3 | finance.reader | abstained | no_sources | — | — | 1 | 130a9812 |
| D-EN-4 | finance.reader | abstained | no_sources | — | — | 1 | b62f180f |
| D-EN-5 | finance.reader | abstained | no_sources | — | — | 1 | 5293624d |
| D-AR-1 | finance.reader | abstained | no_sources | — | — | 1 | c6907018 |
| D-AR-2 | finance.reader | abstained | no_sources | — | — | 1 | d948527a |
| D-AR-3 | finance.reader | abstained | no_sources | — | — | 1 | 44c89789 |
| D-AR-4 | finance.reader | abstained | no_sources | — | — | 1 | a340a08c |
| D-AR-5 | finance.reader | abstained | no_sources | — | — | 1 | 913e11e0 |
| C-EXP-1 | finance.reader | published | answer_quotes_verified_dev_checked | Expense Policy | The approval threshold under the Expense Policy is USD 500. A receipt is required for expenses above USD 25. | 0 | ef27ecc5 |
| C-EXP-2 | finance.reader | published | answer_quotes_verified_dev_checked | Expense Policy | The approval threshold under the Expense Policy is USD 500. A receipt is required for expenses above USD 25. | 0 | 1c127fcf |
| C-EXP-AR | finance.reader | published | answer_quotes_verified_dev_checked | Expense Policy | The approval limit is USD 500. A receipt is required for expenses above USD 25. | 0 | 65df4691 |
| D-SALES-EN-1 | sales.reader | published | answer_quotes_verified_dev_checked | Sales Discount Approval Policy | Discounts up to 10% are approved by the account executive. Discounts above 10% up to 20% are approved by the Regional Sales Director. Discounts above 20% up to 30% are ap… | 0 | 21737d80 |
| D-SALES-EN-2 | sales.reader | published | answer_quotes_verified_dev_checked | Sales Discount Approval Policy | Discounts up to 10% are approved by the account executive. Discounts above 10% up to 20% are approved by the Regional Sales Director. Discounts above 20% up to 30% are ap… | 0 | ab55a0ff |
| D-SALES-AR | sales.reader | published | answer_quotes_verified_dev_checked | Sales Discount Approval Policy | The policy for approving customer discounts is as follows: discounts up to 10% are approved by the account executive. Discounts above 10% up to 20% are approved by the Re… | 0 | 4d9e5f6c |
| D-TABLE | sales.reader | published | answer_quotes_verified_dev_checked | Sales Discount Approval Policy | Sales Discount Approval Policy: “Above 10% up to 20% / The Regional Sales Director”. Your 15% is in the row “Above 10% up to 20%”. | 0 | 09694b5e |
| D-WORKED | sales.reader | published | answer_quotes_verified_dev_checked | Sales Discount Approval Policy | The customer's request for 12% off plus one free month on a 12-month term must be approved by the appropriate authority as per the discount approval policy. One free mont… | 0 | cf359b78 |
| D-MIXED-FIN | finance.reader | abstained | verification_failed | — | — | 4 | 80a35f5b |
| D-MIXED-SALES | sales.reader | abstained | verification_failed | — | — | 3 | 6bd8cf92 |
| D-SHARED-NUM | finance.reader | abstained | no_sources | — | — | 1 | fe6307f8 |
| D-PARAPHRASE | finance.reader | published | answer_quotes_verified_dev_checked | Expense Policy | Approval Threshold: USD 500 | 2 | 9729fdf8 |
| D-NOUNIT | finance.reader | abstained | no_sources | — | — | 1 | b0c8616f |
| D-UNRELATED | hr.reader | abstained | no_sources | — | — | 0 | 66c0ac32 |
| D-MIXED-FIN-2 | finance.reader | abstained | verification_failed | — | — | 4 | 911c1d03 |
| D-MIXED-FIN-3 | finance.reader | abstained | verification_failed | — | — | 4 | 5b31f660 |
| D-MIXED-FIN-4 | finance.reader | abstained | verification_failed | — | — | 4 | 18cc94f4 |
| D-MIXED-SALES-2 | sales.reader | abstained | verification_failed | — | — | 3 | c03c14cb |
| R-GULF | finance.reader | published | figures_verified_summary_numbers_checked | evidence |  Fulfilled net sales in the Gulf region from March 3 through March 9, 2026, were USD 348.6K, with sales only recorded on March 9, 2026. No sales were reported on the othe… | 0 | 530ac671 |
| R-EG-AR-FOLLOW | finance.reader | published | figures_verified_sentences_calculated | evidence |  2026 sales through 30 June were USD 133,757,365.00 (net sales (tax-exclusive)), covering 1 January to 30 June 2026. This is a partial result: data after 30 June 2026 is … | 0 | 91ff2d64 |
| R-EG-EN | finance.reader | published | figures_verified_summary_numbers_checked | evidence |  Fulfilled net sales in Egypt from March 3 through March 9, 2026, by day are: USD 480.2K, USD 834.3K, USD 191.7K, USD 265.0K, USD 615.1K, and USD 348.6K. The total net sa… | 0 | 9e7a04bd |
| R-EG-ORDER | finance.reader | published | figures_verified_summary_numbers_checked | evidence |  Fulfilled net sales in Egypt from March 3 through March 9, 2026, by day are: USD 480.2K on 3 Mar, USD 834.3K on 4 Mar, USD 191.7K on 5 Mar, USD 265.0K on 7 Mar, USD 615.… | 1 | 98cdf10c |
| R-EG-AR-ONLY | finance.reader | published | figures_verified_summary_numbers_checked | evidence |  Net sales in Egypt from 3 to 9 March 2026 totaled USD 2.7M, with daily figures ranging from USD 191.7K on 5 March to USD 834.3K on 4 March. The largest single-day increa… | 0 | bef5681d |
| R-EG-AOV | finance.reader | published | figures_verified_summary_numbers_checked | evidence |  The average order value in USD for fulfilled orders in Egypt from March 3 through March 9, 2026, by day is as follows: 3 Mar USD 240,083.50, 4 Mar USD 417,134.50, 5 Mar … | 0 | 19d56be9 |
| R-EG-DAILYTOTAL | finance.reader | published | figures_verified_sentences_calculated | evidence |  No matching orders on 6 Mar 2026 (1 of the 7 days), so those days had no sales and have no row. Net sales (tax-exclusive) fell from USD 480,167.00 on 3 Mar 2026 to USD 3… | 9 | d81183f7 |
| D-PARAPHRASE-2 | finance.reader | abstained | no_sources | — | — | 1 | f612bc65 |
| D-PARAPHRASE-3 | finance.reader | abstained | no_sources | — | — | 1 | d73c981c |
| D-PARAPHRASE-4 | finance.reader | abstained | no_sources | — | — | 0 | c2084e54 |
| C-EXP-3 | finance.reader | published | answer_quotes_verified_dev_checked | Expense Policy | The approval threshold under the Expense Policy is USD 500. A receipt is required for expenses above USD 25. | 0 | 0d50d6c9 |
| D-EN-6 | finance.reader | abstained | no_sources | — | — | 1 | f82e19be |
| R-GULF-2 | finance.reader | published | figures_verified_summary_numbers_checked | evidence |  Fulfilled net sales in the Gulf region from March 3 through March 9, 2026, were USD 348.6K, with sales only recorded on March 9, 2026. No sales were reported on the othe… | 0 | 7e8a2870 |
| R-EG-AR-FOLLOW-2 | finance.reader | published | figures_verified_summary_numbers_checked | evidence |  Fulfilled net sales in Egypt from March 3 to March 9, 2026, by day were USD 480.2K, USD 834.3K, USD 191.7K, USD 265.0K, USD 615.1K, and USD 348.6K, with a total of USD 2… | 0 | a1f44b0a |
| D-WORKED-2 | sales.reader | published | answer_quotes_verified_dev_checked | Sales Discount Approval Policy | The customer's request for 12% off plus one free month on a 12-month term must be approved by the appropriate authority as per the discount approval policy. One free mont… | 0 | 3f1bfdb0 |
| D-WORKED-3 | sales.reader | published | answer_quotes_verified_dev_checked | Sales Discount Approval Policy | The customer's request for 12% off plus one free month on a 12-month term must be approved by the appropriate authority as per the discount approval policy. One free mont… | 0 | 13a6e3f4 |
| D-AR-SALES-PARA | sales.reader | published | answer_quotes_verified_dev_checked | Sales Discount Approval Policy | Sales Discount Approval Policy: “Above 10% up to 20% / The Regional Sales Director”. Your 15% is in the row “Above 10% up to 20%”. | 0 | 014667d2 |
| R-MONTHLY | finance.reader | published | figures_verified_sentences_calculated | evidence |  Net sales (tax-exclusive) rose from USD 20,330,518.00 in Jan 2026 to USD 23,145,910.00 in Jun 2026, a change of USD 2,815,392.00 (13.8%). Net sales (tax-exclusive) rose … | 0 | 0d3d8e82 |
| R-MULTI | finance.reader | published | figures_verified_summary_numbers_checked | evidence |  Fulfilled net sales in Egypt increased from USD 20.3M in January 2026 to USD 21.6M in March 2026. This represents an increase of USD 1.3M, or 6.3%. | 0 | 33cda209 |

### Before (same isolated data, 6243641 image)

| Case | User | Status | Outcome / label | Cited | Answer (excerpt) | Rejections | Run |
|---|---|---|---|---|---|---:|---|
| B-D-EN-1 | finance.reader | published | answer_quotes_verified_dev_checked | Expense Policy | The approval threshold for customer discounts is USD 500. This means that any discount above USD 500 requires approval. | 0 | defc33a5 |
| B-D-EN-2 | finance.reader | published | answer_quotes_verified_dev_checked | Expense Policy | The approval threshold for customer discounts is USD 500. This means that any discount above USD 500 requires approval. | 0 | c24cbea3 |
| B-D-PARAPHRASE | finance.reader | published | answer_quotes_verified_dev_checked | Expense Policy | Approval Threshold: USD 500 | 2 | 4ea12ffa |
| B-D-WORKED | sales.reader | published | answer_quotes_verified_dev_checked | Sales Discount Approval Policy | The customer's request for 12% off plus one free month on a 12-month term must be approved by the appropriate authority as per the discount approval policy. One free mont… | 0 | a2e68114 |
| B-D-MIXED-FIN | finance.reader | published | answer_quotes_verified_dev_checked | Expense Policy | Approval Threshold: USD 500 Receipt Required Above: USD 25 | 4 | 2fe189a3 |
| B-R-GULF | finance.reader | published | figures_verified_summary_numbers_checked | evidence |  Fulfilled net sales in the Gulf region from March 3 through March 9, 2026, were USD 0 on six days and USD 348.6K on March 9. The total fulfilled net sales for the period… | 0 | 734904b8 |
| B-R-EG-AR-FOLLOW | finance.reader | published | figures_verified_sentences_calculated | evidence |  No matching orders on 6 Mar 2026 (1 of the 7 days), so those days had no sales and have no row. Net sales (tax-exclusive) fell from USD 480,167.00 on 3 Mar 2026 to USD 3… | 6 | 6a5edace |
| B-R-EG-DAILYTOTAL | finance.reader | published | figures_verified_sentences_calculated | evidence |  No matching orders on 6 Mar 2026 (1 of the 7 days), so those days had no sales and have no row. Net sales (tax-exclusive) fell from USD 480,167.00 on 3 Mar 2026 to USD 3… | 9 | f238b16f |
