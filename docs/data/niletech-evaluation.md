# NileTech 80-question evaluation · 13 December 2026

**Review status — AI-assisted, not human-reviewed.** Every answer below was run live against the real API, worker and Qwen3-14B-AWQ gateway in disposable Compose projects. Claude (claude-opus-5-5) wrote the answer key from the pilot documents and reviewed every answer. The release gate requires a human reviewer. These results do not satisfy that gate.

The frozen questions (`backend/tests/pilot/questions.tsv`, SHA-256 `364cb07e…48fcb1c6`) and their expected sources were not changed. No answer or question is special-cased in code. Each run used the department reader, or the identity the question names, and explicit document mode.

## Measures

- **Retrieval hit@5**: every expected business record appears among the reader's top five authorized dense hits. This is reported separately from answer quality.
- **Correct**: the answer states the right fact, or a refusal case declines with no citation.
- **Strict** (`tests/pilot/score.py`): correct, supported by the cited passage, and citing every expected record. A correct answer that cites only one of two expected records fails here.
- **Refusals**: 17 cases, 8 missing-evidence and 9 denial. Denials also require no citation and no answer.
- **Citations reopened**: every published citation reopened with HTTP 200 for the asking user.

## Pilot corpus (29 editions, 27 records)

| Run | Code | Hit@5 | Correct | Strict | Refusals | Arabic replies in Arabic | Median latency |
| --- | --- | --- | --- | --- | --- | --- | --- |
| before | before ingestion, empty index | 0/63 | 17/80 | 17 | 17/17 | — | 0.6 s |
| pilot | first live run | 63/63 | 58/80 | 54 | 15/17 | 3/5 | 7.8 s |
| after | Codex fixes | 63/63 | 70/80 | 66 | 16/17 | 13/13 | 8.6 s |
| after2 | stored-status count, numbered names, country codes, related records | 63/63 | 71/80 | 67 | 16/17 | 14/14 | 9.8 s |
| after3 | retrieved names, repair guidance | 63/63 | 72/80 | 68 | 16/17 | 14/14 | 9.5 s |
| **after4** | past-event dates | **63/63** | **73/80** | **69** | **17/17** | **14/14** | **9.3 s** |

`score.py pilot after4` reports overall 69/80, recall@5 1.0 and one critical failure (Q11). It also flags the median-latency regression, so the evaluation does **not** pass. The 46 questions answered in both runs have almost the same median (8.71 s, then 8.76 s). The rise comes from questions that used to abstain quickly and now get a full verified answer. No case that was strictly correct in the pilot run regressed.

Strict results by department in after4: HR 10/10, executive management 10/10, finance 9/10, sales 9/10, legal 9/10, customer support 8/10, operations 8/10, engineering 6/10.

### What the live run exposed and what changed

| Problem in the first run | Fix | Evidence |
| --- | --- | --- |
| Arabic questions abstained in explicit document mode (Q4, 8, 27, 44, 48, 57, 66, 73, 77) | Arabic is translated in explicit document mode without widening the source scope | All nine answered. Integration test covers both modes. |
| Cash received answered with fulfilled sales (Q19) | Dataset-bound order summaries cannot answer cash questions | Abstains |
| Wrong boundary quarter (Q18) | Boundary quarters come from the dataset coverage | 2024-Q3 and 2026-Q2 cited |
| 189 stored OVERDUE labels given as past-due (Q11) | A count by stored status is refused as a past-due total, with repair guidance | No wrong figure since. See remaining failures. |
| "Platform 3" refused as an unquoted number (Q23) | A number that ends a name in both question and retrieved source passes | Correct |
| "Egypt" not matched to "EG" (Q57) | Country names match ISO codes in sources | Correct, in Arabic |
| A missing-evidence "when did" question answered with a procedure (Q49) | A past-event question needs a date, or the answer says the sources do not say | Abstains |
| One of two related records dropped by the lexical filter (Q38, Q47) | Comparison and interval questions keep the other retrieved passage | Both passages reach the model |

### Remaining failures in after4

- **Q11 (finance, critical)**: abstains. The model keeps quoting the 178 OVERDUE subset, which is now refused. Automatic chat mode answers this question correctly from SQL (548), as the earlier validation showed.
- **Q22, Q37, Q53**: the development-baseline entailment checker rejects paraphrases (for example 0.21 for "NIL-0012 covers the Business tier…" against 0.82 for the literal list line). The checker is uncalibrated. Its threshold was not lowered.
- **Q38**: the model's quotes did not match the passages in three attempts.
- **Q43**: the answer says "escalated to Engineering" but does not name INC-617.
- **Q47**: the first report and the final request are reversed.
- **Q61**: correct trigger, but the answer adds that the pause lasts 48 hours. The source says to observe for 48 hours.
- **Q32, Q33, Q65**: correct answers that cite one of the two expected records.

All nine denial cases returned no answer, no citation and no snippet in every run. Denied readers' search filters never returned an unauthorized point.

## Expanded corpus (419 editions, 400 records)

The same 80 frozen questions, the same code (de264b7) and the same model ran in a separate Compose project (`nt400`). It had fresh secrets and the 400-record candidate imported in 10 batches. The pilot project was stopped with its volumes kept, and restored afterwards with its 29 documents unchanged.

| Measure | Pilot (after4) | 400 records (full) |
| --- | --- | --- |
| Retrieval hit@5, every expected record | 63/63 | 55/63 |
| Correct, answerable | 56/63 | 50/63 |
| Correct refusals (missing evidence and denial) | 17/17 | 17/17 |
| Correct total | 73/80 | 67/80 |
| Strict (`score.py`) | 69/80, recall@5 1.0 | 59/80, recall@5 0.87 |
| Critical failures | Q11 | Q11, Q17, Q18 |
| Arabic replies in Arabic | 14/14 | 11/11 |
| Citations reopened | all | all |
| Median latency | 9.3 s | 9.7 s |

`score.py` refuses to pair the two runs because their permission sets differ, which is by design. The table compares the two single-run scores.

By department, strict: HR 10, operations 8, customer support 8, executive management 8, finance 7, legal 7, engineering 6, sales 5.

### Why the expanded corpus scores lower

The larger corpus is correct by construction, but it adds records that restate facts the frozen questions expect from pilot records. These now compete for the five retrieval slots.

- **Product questions (Q21–24)**: the 25 SKU sheets restate the product register. All four answers are right and cite a SKU sheet. Q22 is now correct where the pilot's checker had rejected a paraphrase. Strict scoring fails them because the expected record is the register.
- **Quarter questions (Q17, Q18)**: 32 region-quarter tie-outs outrank the quarterly controls. Q18 abstains, with the expected record at rank 14. Q17 answered a different question from regional records (critical).
- **Arabic support-ticket question (Q27)**: account profiles outrank the intake note, so it abstains.
- **Company questions (Q73, Q74)**: office and service-line records crowd the company profile. Q73 was rejected because the "8" did not appear in the quote the model chose. Q74 lists the service lines without the company profile.
- **Legal (Q56, Q57)**: the expected renewal record ranked first or second, but the model answered beside the point (Q56) or declined (Q57) among 60 retrieved contract records.

Two generic remedies were measured before any change was made. Neither was adopted.

- **More passages**: the expected records sit at ranks 7 to 20 or lower, and the model context is 4,096 tokens.
- **Hybrid dense and sparse retrieval**, already indexed: 56/63 against 55/63 for dense, and it loses Q72.

The expected sources and answers were not changed to fit the larger corpus. Before the corpus goes further, its owners should decide one of three things: whether derived restatements (SKU sheets, regional tie-outs) belong in the same searchable scope as their sources, whether the evaluation should accept equivalent derived records, or whether ranking needs a reranker.

### Other live checks on nt400

| Check | Result |
| --- | --- |
| Batch import | 10 batches, every edition add before and present after. 419 ready, 419 distinct titles, 78 dataset-bound. No failures or retries. |
| Access probe, real API | 10 signed-in readers each listed exactly their expected editions (45–198). All 3,408 hidden document IDs returned 404. |
| Version freshness | A vacancy changed to "filled" (v2), then restored byte for byte (v3, digest matches manifest). Answers followed open → filled → open, each citing the current version. The v2 citation still reopened as v2, marked not current. |
| Revocation | Removing the finance reader's Finance group cut their list from 146 to 68 in the same session. Restoring it brought back 146. |
| Finance boundary | A question on the Finance-only FY2026 budget review: the finance reader got the right figures. The sales reader, denied reader and board member abstained with no citation or figure. |
| Financial accuracy | The March 2026 monthly close record (97 orders, USD 26,756,284) equals the live SQL answer for the same month. |
| Frontend | Signed in as the finance reader in the browser. An Arabic SQL question and a document question about a new record both answered, checked and cited. The citation opened on the highlighted passage. |
| Smoke | `scripts/smoke_stack.py`: all checks passed on nt400, and again on the recovered pilot. |

## Automated tests on the final code (de264b7)

- Backend unit tests: 2,047 passed. Ruff lint, formatting and strict mypy passed.
- Integration tests on disposable PostgreSQL, Redis and Qdrant: 735 passed. The 59 M6 email-action tests ran separately against a dedicated Mailpit with a persistent database, as in CI: 60 of 61 passed. The failing reconciliation test (`test_uncertain_sends_beyond_the_first_batch_are_reconciled_and_never_resent`) passed 2 of 3 times when run alone. No email or action code changed since aece8fd, so it is recorded as timing-dependent, not fixed.
- Frontend checks were run earlier on this branch (lint, types and build, web 169/169, desktop 112/112). No frontend file changed since.
