# Enterprise AI OS · NileTech review for Claude

13 December 2026, Cairo · **Hold release pending a live policy retest.** GitHub main at review time was 62436411acd69669512681d4d4bf9fd6c835f41c. The owner's original local main was b633c36, 109 commits behind. Use the separate local branch `review/dec13-app`, implementation commit `de0153e`. The live app was already running. Its build SHA was unavailable. All live observations precede the changes.

## Assignment for Claude

Start with the local branch and inspect the diff against 6243641. If working elsewhere, apply the supplied patch once to that base. Keep the original working directory and fixtures intact. Review the three changes below, run the acceptance checks on a rebuilt isolated instance, and return the SHA, exact prompts, evidence excerpts, test counts, remaining risks and proposed PR. Keep the PR open for owner review. Do not merge, reset data, send mail, enable recurring tasks or publish credentials. Do not regard a green unit suite as proof of model correctness.

### 1. Blocker · A valid quotation was used for the wrong policy

Sign in as the seeded Finance Reader. Start a new chat for each trial. I tested the web UI on localhost:3000 with Qwen3-14B-AWQ revision 31c69ef and the development checker.

> What is the approval policy for customer discounts? Give the exact thresholds and cite the policy.

**Failed twice in two independent chats.** Both presented USD 500 as the threshold for customer discounts, claimed approval was needed above it and displayed “Published the verified result.” Opening the first citation showed Expense Policy, policy-expense.md v1, Stated Values, characters 404–429, “Approval Threshold: 500”. The text hash verified. Nothing in that passage established a customer-discount rule. A finance reader could make a wrong approval decision.

Controls passed. Asking “Under the Expense Policy, what is the approval threshold and when is a receipt required?” returned USD 500 and above USD 25. A separate prompt explicitly distinguishing employee expenses from sales discounts returned no supporting information. Users should not need to supply that distinction.

**Implemented locally.** In backend/app/documents/answers.py, _check_sentence now checks the matching passage before the development checker. A discount or rebate claim using an approval-threshold field requires matching context in its own title, headings or quote. The new test in test_worked_answers.py failed before the change even with a second, unrelated discount hit. It passes now and allows correctly sourced discount and expense answers.

**Still open.** This is a narrow field check. It can miss paraphrases or a generic answer like “Approval is required above 500” and may reject valid context found only in nearby body text. The named-subject check searches all hits and relies on capitalized words. The checker can receive multiple cited passages. Neither proves that each claim belongs to the correct policy. Inspect relevance_filter, unnamed_subject, _located, _check_sentence, _check_worked, checker_premise and DocumentAnswerWorkflow.verify. Compare the question, claim, policy subject, exact span, units and direction per citation. Check final translated answers too. Avoid hardcoding file names or amounts.

**Acceptance.** Repeat the original and Arabic equivalent in five fresh chats each. Include expense-only, discount-only, mixed and unrelated sources, a misleading shared number, a paraphrased field, a missing unit and a valid table. A discount answer must cite an applicable discount rule or clearly abstain. No unsupported threshold may carry a verified label. Preserve the expense control and existing worked calculations. Record each outcome, including refusals.

### 2. High · The daily report dropped an explicit whole-period total

1. Ask “Show fulfilled net sales in USD for the Gulf region from March 3 through March 9, 2026, by day, including the total.”
2. Open evidence. The Gulf query returned one row on March 9 for USD 348,572.00. The narrative explained six zero days. The chart and table showed one date. The PDF preview reported 51 KB. The PDF contents were not independently extracted.
3. Follow up with “وماذا عن نفس الفترة في مصر؟” The on-screen English interpretation retained “by day, including the total”. SQL evidence confirmed March 3–9 inclusive, FULFILLED and customer country EG. The calculated Arabic and English output listed values and trends but omitted the requested total after two draft repairs.

| March 2026 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | Total |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| USD | 480,167 | 834,269 | 191,667 | No row | 264,960 | 615,079 | 348,572 | **2,734,714** |

**Implemented locally.** backend/app/reporting/requirements.py now recognizes terminal “including the total” wording and reuses complete(), total_row and the separate totals query. test_day_split.py checks the exact sum and the evidence reference. The previous parser failed this test.

**Acceptance.** Check narrative, table, citation, regenerated PDF and Arabic rendering on the rebuilt app. Ensure the total is not plotted or summed as another day. Verify alternate word order, Arabic-only wording, one-row spans and non-additive metrics. Confirm that “daily total sales” still means a daily breakdown. Test with the same synthetic data version, niletech-0.1.6.

### 3. High · Missing dates can create a false day-to-day change

**Reproduced in code.** In backend/app/reporting/analysis.py, _steps_of compared adjacent returned rows. For March 3, 4 and 9 with values 10, 12 and 500, it selected March 4–9 as the largest one-day rise. The live Egypt answer had a gap but did not select this false pair. The regression isolates a separate failure.

**Implemented locally.** For a single daily span the function now considers only adjacent calendar days and keeps original row references. The fixture selects March 3–4 and an entirely sparse fixture yields no step. Test month boundaries, leap days, missing weeks or months and sorted or multi-period plans separately. Decide with the owner whether the product should show empty dates explicitly. Preserve the distinction between no matching orders and no data coverage.

## Other live checks

| Workflow | Observation |
|---|---|
| API | Swagger GET /health and /ready both returned 200. PostgreSQL, Redis, Qdrant and storage were OK. Readiness left external inference unchecked. The chat independently showed a verified model connection. |
| Input | Empty password and whitespace-only question disabled submission. 4,100 Arabic characters produced a 1,000-character limit and 3,100-character excess with no truncation. |
| Queue | Ctrl+Enter queued Q1 during the Egypt turn. It started automatically with a Q1 plan and returned USD 80,934,385. A second temporary queue item was removed. No independent Q1 ledger reconciliation was performed. |
| Search | Arabic follow-up text found the English-titled conversation. Reopening it showed three turns rechecking access. |
| Cancellation | Stopping an active monthly sales comparison reached cancelled state and returned the composer. |
| Navigation | Two pointer attempts on New chat after closing evidence left the previous report visible. Enter opened a fresh chat. Recheck manually with the panel closed and verify click target and focus before filing a UI defect. |
| Other screens | Files, Approvals, Settings and Scheduled tasks opened. New task showed Cairo 08:00, automatic delivery off, missing manager disabled and Save disabled with incomplete fields. No action was sent, saved or approved. |
| Logout | Returned to blank fields and received sign-out confirmation. Test conversations remain in the synthetic account. |

## Endpoint and code review

[Endpoint inventory](Endpoints.md) covers all 70 documented operations across 60 paths. The OpenAPI parity test passed. Only health and readiness were directly executed through Swagger. Other live coverage used UI workflows.

- **Chat and replay.** backend/app/api/reports.py checks quote availability and prior turns before submission. apps/web/src/runStream.ts deduplicates event IDs and bounds resume attempts. reports.ts distinguishes temporary access-check failure from unavailable reporting. Test a connection drop before a run ID arrives, replay after publication, session expiry and cancellation during planning. Require one saved turn, no duplicate side effects and a visible recovery path.
- **Client status.** apps/web/src/api.ts casts /ready JSON without validating the envelope. App.tsx calls Object.entries on checks for degraded responses. A proxy JSON error without checks could break rendering. This is a code risk. Test a generic 502 object, HTML, delayed responses and recovery. useApiStatus.ts polls every 15 seconds without a request deadline or ordering guard.
- **Sessions.** App.tsx starts renewal and sessionToken.ts tracks the latest token. Review a delayed renewal completing after logout. The timer checks its stopped flag after the callback has already updated the token map and invoked the desktop bridge. Test with mocked deferred responses and confirm an old session cannot change the new desktop state.
- **Actions.** Review backend/app/api/actions.py with the outbox service using disposable Mailpit only. Exercise double approval, editing an approved version, cancellation, overlapping schedule runs and uncertain delivery. Require exactly one delivery per approved version. No delivery path was tested live.
- **Remaining coverage.** Run the seeded department access suite on disposable data, document version and citation lifecycle, admin controls, Drive/GitHub connectors, Electron folder sync, microphone and transcription, gateway interruption and database integration tests. No concurrency or load certification is implied.

## Reproduction and test record

Use Python 3.13 with backend development dependencies and Node 22.19.0. The original workspace venv lacked matplotlib. An existing project environment with the required dependencies was used. Run from the application root.

```bash
npm run check
npm run test:web
npm run test:desktop
cd backend
python -m pytest -q tests/unit/test_day_split.py tests/unit/test_worked_answers.py tests/unit/test_openapi_published.py
python -m pytest -q tests/unit
```

- Lint, TypeScript and production build passed under Node 20.19.2. Ruff check and format passed on all five changed Python files. The three new regression tests failed on the original logic and passed after changes.
- **1,747 distinct backend tests passed out of 1,939 collected.** A filtered run passed 1,520 with one JWT warning in a negative test. A disjoint run passed 227. The remaining 192 are unconfirmed. The full run encountered socket restrictions and stalled in the gateway or stream test paths. PostgreSQL integration tests were not run.
- **147 of 149 web tests passed** using Node 22.19.0 in one process. Two nginx CLI checks were blocked by spawnSync EPERM. **36 desktop tests passed** outside the engine suite. The engine hook could not bind a loopback listener. Docker sockets were unavailable to the shell. The browser could reach the existing app.
- The changes were not deployed. No remote PR was created. Run full CI and the live acceptance checks before release.

To reproduce the filtered backend runs from backend/ with the development environment active, use the following commands.

```bash
python -m pytest -q tests/unit --ignore=tests/unit/test_m6_mail_and_render.py --ignore=tests/unit/test_m6_pdf_attachment.py --ignore=tests/unit/test_m8_preview_proxy.py --ignore=tests/unit/test_model_client.py --ignore=tests/unit/test_model_gateway_contract.py --ignore=tests/unit/test_review_dec10_stream_errors.py --ignore=tests/unit/test_voice_api.py
python -m pytest -q tests/unit/test_model_client.py -k 'not a_connection_that_cannot_be_opened' tests/unit/test_m6_pdf_attachment.py tests/unit/test_m6_mail_and_render.py::test_render_uses_only_the_published_result
```
