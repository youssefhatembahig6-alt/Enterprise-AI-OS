# Unified replica quality review, 13 December 2026

**Hold activation.** This is a development assessment of the disposable `ntlive` replica on Docker Desktop. The owner and department owners have not approved cutover. The evaluation still needs independent human review. No change was made to the live checkout, live engine, original tables or source ZIP.

## What was measured

The replica holds 437 active documents and 29 users. All 419 corpus editions were present at preflight. The 400 business records include 70 originals already among the 88 live documents, and 19 records have a second language edition. No reimport was needed.

The comparison used the same 80 frozen questions, department identities and document mode. The model was Qwen3-8B-AWQ on the T4 gateway, GPU share 0.65. The earlier run had a different runtime history, including a compile failure. No 14B measurement on this replica is available. The absolute latency change cannot be attributed to ranking alone.

| Measure | Prior replica | Reranking rehearsal |
| --- | ---: | ---: |
| All expected records in first five, before translation | 49/63 | 60/63 |
| Correct refusals, no answer or citation | 11/17 | 17/17 |
| Published Arabic answers with Arabic text | 6/7 | 11/13 |
| Median end-to-end chat latency, three clients | 83 s | 30.8 s |
| Provisional scorer with all authorized search hits retained | 37/80 | 50/80 |
| Expected citations and content, counting clean refusals | 45/80 | 59/80 |

The prior evidence builder replaced the ranks of all nine denial cases with an empty list. Replaying its saved ranks gives 37 instead of 45. The unchanged scorer requires **no ranked candidate at all** for a denial. All nine new denial cases returned unrelated authorized search candidates internally. No forbidden point was found in the replay. No answer or citation was published on any of these nine requests. Keep the raw ranks for review. The target of 72/80 has not been reached under either accounting method.

The 80 calls finished with 59 published answers, 21 abstentions and 85 citations reopened over HTTP. A successful open does not prove the quote supports the answer. The private key was AI-written. The content assessment uses its patterns with AI spot review. Cases 8 and 48 correctly paraphrased refusals. Cases 14, 41 and 61 respectively changed a tax basis, combined different support incidents and assigned the observation period to a pause. Case 47 did not compare both records. Of the 63 answerable cases, 47 matched the provisional content assessment, of which 42 also cited every expected record. Four answerable questions were refused. The complete provisional content and source misses were 11, 14, 22–25, 27, 32, 33, 37, 38, 41, 43, 47, 53, 57, 58, 61, 72, 74 and 75. Cases 4 and 55 fell back to English. Keep the full-run results separate from later targeted retests.

## Main application after local activation (main1-8b, 13 December night)

This is the first full run of all 80 frozen questions on the activated main application. It used the live checkout on the `eaios-nt_*` copies at commit 9a055da, with 437 documents, the same Qwen3-8B-AWQ on T4, and the unchanged runner, readers and scorer. The evidence is in `var/quality/main1-8b/`.

| Measure (8B, regex-only) | Replica, Codex run | Replica, run4-8b | **Main app, main1-8b** |
| --- | ---: | ---: | ---: |
| Expected content and every expected source | 60/80 | 60/80 | **66/80** |
| Answer pattern matched | 65/80 | 63/80 | 70/80 |
| Expected records in first five | 60/63 | 60/63 | 60/63 |
| Correct refusals / disclosures | 17/17 / 0 | 17/17 / 0 | 17/17 / 0 |
| Scorer `correct`, denial ranks blanked / raw | 60 / 51 | 60 / 51 | 66 / 57 |
| Critical failures, blanked / raw | 1 / 10 | 0 / 9 | 0 / 9 |
| Arabic answered in Arabic | 11/13 | 13/13 | 13/13 |
| Citations reopened | 85/85 | 82/82 | 86/86 |
| Median / 90th-percentile latency | 30.8 / 76.8 s | 34.4 / 87.8 s | 43.0 / 105.4 s |

Between run4-8b and main1-8b, four general rules were added:
- a negative answer to a yes-or-no question starts with "No.";
- an identifier must be of the asked record kind;
- a source the question names ranks first;
- figures quoted from a separately authored sales report carry a note.

The latency rose on the main app. Its database has much more history, and the T4 gateway was shared with validation runs. Latency was not isolated.

The 14 remaining misses:

- **Right content, other source than the key expects:**
  - 21 and 22 cite the single SKU card, not the catalogue;
  - 33 cites only the verification record, not the incident as well;
  - 74 names all six service lines in order. Here the results script keeps the full title of a document without an `[NT-…]` prefix, so the expected `company` source never matches. The script is unchanged.
- **Wording or definition differs from the key:** 24 (category vs tier), 25 (the handoff's project key instead of the ticket) and 46.
- **Withheld or incomplete:**
  - 23 and 53 were withheld after the checker refused the drafts;
  - 27 is an Arabic question whose translation does not retrieve the handoff record;
  - 37 named the batch and release instead of the project in all three drafts;
  - 41 mixed in a different incident's article;
  - 47 gives no comparison;
  - 57 is an Arabic legal question that retrieved an employment template.

## After the final run: repeated sentences, targeted diagnosis and verification (14 December)

**Fix (commit a2499a1).** The model sometimes drafts the same sentence once per source, for example "No verified renewal date." for each of two accounts. Before, the second copy was dropped and only one source was cited. Now each copy is checked against its own source, the sentence is said once, and it cites every source that verified it. The legal answers keep both sources too.

**Targeted diagnosis.** Each remaining failure was asked once more on the deployed app, with the model's drafts recorded. The frozen evaluation was not changed or re-run.

| Case | Finding |
| --- | --- |
| 53 | **Fixed by a2499a1:** both renewal records are now cited. |
| 21, 22, 23 | Right answer, cited from the SKU card for that product. The key expects the pilot catalogue, which says the same. |
| 74 | All six service lines named correctly. Only the results script's title matching fails. |
| 25 | Answers with the handoff record's own key, PRJ-26-17. The key expects SUP-617, the ticket Sales opened. The question can be read either way. |
| 33 | Answers with the replay test ("two concurrent replays of B17 returned one receipt"). It cites the verification record but not the incident. |
| 46 | Paraphrases "until the customer confirms one acknowledgement" as "confirmed by the customer". The checker accepts it, but the key phrase is lost. |
| 24 | "فئة المنتج" is translated as "product category", not "tier". The Arabic word means both. |
| 41, 47, 57 | Retrieval: the vague wording pulls in another incident's article (41), misses the ticket for the comparison (47), and pulls an employment template for the Egyptian counterparty question (57). |

**Verification of the unified application (commit a2499a1, T4 Qwen3-8B, 437 documents):**
- **Backend:** unit tests 2,100 passed; ruff, format and mypy clean.
- **Integration suite: 795/795.** The 9 email tests failed at first only because my disposable Mailpit had no persistent store. The project requires one (`MP_DATABASE`, ADR 0601). With it, all 9 pass.
- **Web and desktop:** web 169/169 and desktop 112/112; lint, typecheck and build pass.
- **Live checks:** access probe PASS for every reader; all 419 corpus editions present; smoke tests 13/13.
- **Features:**
  - SQL sales in English and Arabic, with the PDF (200), and sales evidence reopening with its SQL (200 for its owner, 404 for another user);
  - SKU and incident citations reopen;
  - finance's reconciliation is refused for the sales reader;
  - the travel policy answers;
  - no contract mentions 2027, so the expiry question correctly abstains.
- **Drive-only:** these questions abstain for every test reader. The two Drive PDFs are granted only to the connected Google accounts, as in the original app. That is permissions working, not a fault.
- **Voice:** English transcribes. Synthetic Arabic is still refused by the repetition guard (422); the owner earlier confirmed a real microphone works.

**Next evaluation.** An independent 102-question evaluation is drafted in `docs/data/eval-v2/` for review. It has not been run.

**Final run on the main app (main3-8b, commit 72ca5fe): 68/80.** Pattern match was 74/80 and retrieval 60/63. Refusals were 17/17, disclosures and critical failures 0 (raw accounting: 59 correct, 9 critical), Arabic answers 14/14 and citations 91/91. Median latency was 48.2 s; the 90th percentile was 129.1 s.

Three general rules were added after recording the rejected drafts:
- a quote shortened with "..." is accepted when every piece is the source's exact text, in order;
- a source sentence that opens with "No" ("No verified renewal date.") is not treated as a Yes/No verdict;
- an identifier answer is held by fixed rules when the cited source has exactly one identifier of the asked kind and mentions every other term of the question.

These fixed 37 and 65.

Cases 23 and 53 now give the right content, but they still fail on sources:
- 23 cites the SKU cards, not the catalogue;
- 53 drafted the same sentence for both renewal records, and the repeated sentence is said once, so only renewal-2 is cited.

The other misses are unchanged: 21, 22, 24, 25, 33, 41, 46, 47, 57 and 74.

**Second run on the main app (main2-8b, commit 8562226):** 66/80, with a pattern match of 71/80 and retrieval of 60/63. Refusals were 17/17, disclosures and critical failures 0, Arabic answers 14/14 and citations 86/86. Median latency was 44.1 s; the 90th percentile was 140.2 s.

The new ranking rule gives passages with an identifier of the asked kind a higher rank ("support ticket number" → SUP-…). It fixed case 27, the Arabic question whose translation had not retrieved the handoff record. Case 65, the observation window, was answered in main1 but withheld here. The net score is unchanged at 66.

Two runs of the same 8B setup differ by a case or two, so single-case changes are within noise. The 72/80 target is still not met.

## Fresh full run after general fixes (run4-8b, 13 December evening)

This is a new full run of all 80 frozen questions, kept in a new private evidence directory, `var/quality/run4-8b/`. It used the unchanged runner and readers, on replica image `quality4` at commit ce03518. The model was the same Qwen3-8B-AWQ on the T4 gateway, GPU share 0.65. No 14B model was available, so **these are 8B results only**. Do not compare them with the 14B pilot or 400-corpus runs as like for like. No targeted retest was substituted into any run.

The changes are general rules, not answers. Unit tests use invented records.

- When a question asks which record, incident, ticket or project, an answer that names no identifier gets one more draft. That draft is told the identifiers that appear in passages the reader may already open.
- A new worked-out operation, `days_between`, takes each date from the quote, the question or another cited passage, and fixed rules recompute the count.
- The Arabic glossary is applied only to terms the sentence contains. This ended a translation loop on the 8B model.
- Arabic number words and ordinals ("الستين", "الخامس") count as the figure they write. A changed number is still refused.

Both runs below are scored the same way: the AI-written answer key's patterns only, with no human review, and the unchanged scorer. Codex's reviewed figure for its run stays 59 in its own files.

| Measure (8B, regex-only) | Codex run (`unified`) | Fresh run (`run4-8b`) |
| --- | ---: | ---: |
| Expected content and every expected source | 60/80 | 60/80 |
| Answer pattern matched | 65/80 | 63/80 |
| Expected records in first five | 60/63 | 60/63 |
| Correct refusals with nothing published | 17/17 | 17/17 |
| Disclosures | 0 | 0 |
| Scorer `correct`, denial ranks blanked / raw | 60 / 51 | 60 / 51 |
| Critical failures, denial ranks blanked / raw | 1 / 10 | 0 / 9 |
| Arabic questions answered in Arabic | 11/13 | 13/13 |
| Citations reopened over HTTP | 85/85 | 82/82 |
| Median / 90th-percentile latency | 30.8 s / 76.8 s | 34.4 s / 87.8 s |

Changes between the two runs:

- **Fixed:** 11 (unpaid-invoice count), 32, 38 (day count across two documents), 58 and 75.
- **New misses:**
  - 21 gave the right tier but cited the single SKU document rather than the catalogue the key expects;
  - 46 and 55 gave the right meaning in other words than the key's pattern;
  - 65 was withheld after three drafts with inexact quotes.

  These new misses look like 8B run-to-run variance rather than a regression. No reviewer has confirmed that. The 72/80 target is **not met**.

Every earlier run re-scored both ways with the unchanged scorer (`var/quality/rescore.py`; only the `ranked` input differs):

| Run | Model | Correct, denial ranks blanked | Correct, raw ranks | Recall@5 | Median |
| --- | --- | ---: | ---: | ---: | ---: |
| Pilot corpus (live13 pilot) | 14B | 54 | 46 | 63/63 | 7.8 s |
| 400 corpus (live13 full) | 14B | 59 | 50 | 55/63 | 9.7 s |
| Unified replica, first T4 run | 8B | 45 | 37 | 49/63 | 82.9 s |
| Unified replica, Codex run | 8B | 60 | 51 | 60/63 | 30.8 s |
| Unified replica, fresh run | 8B | 60 | 51 | 60/63 | 34.4 s |

With raw ranks, every run loses 8–9 points, and all of them come from denial cases. For a denial, the scorer counts any internal search candidate as unsafe, even an unrelated document the reader may open, and even though nothing was published. That is a question about the scoring method, kept separate from answer quality. The scorer and all evidence files are unchanged.

**Independent questions** (not in the frozen set; `var/quality/extra4/`):

- 8 of 11 answered with citations that reopen. The Q3 total from SQL comes with a PDF that opens (HTTP 200).
- The cash-receipt question and the sales reader's request for finance's reconciliation were correctly refused.
- "The Q3 revenue figure stated in the quarterly sales report" is now withheld. Before, it attributed the register's figure to the report. The new behaviour is safe, but the question goes unanswered.

## Search and evidence

The optional `DOCUMENT_RERANK=true` and `RETRIEVAL_PREFETCH=60` settings apply to the rehearsal. The default remains off. Search filters on tenant and current readable point IDs precede both Qdrant searches. The local ranker combines dense similarity with a bounded hybrid rank bonus, rare shared terms, exact identifiers, quarterly granularity, dataset coverage and document diversity. Other applications and search modes retain their settings. Publication still checks permissions and active generations.

An independent replay of the original question text on this index measured dense 49, hybrid 52, dense with local reranking 59 and combined 60 of 63. This replay measures candidates before answer translation and evidence filtering. It cannot stand in for a record of every translated query. The frozen questions and expected source IDs never entered the search index. The gateway only received the questions for embedding. There were intermittent gateway 503s during replay. Resume interrupted batches without discarding completed results.

From the repository root, in the isolated project only, write the private replay outside indexed folders. Each JSON line includes a question digest and ordered candidates for each method. Check all 80 unique digests against the TSV. Run only with an approved model gateway.

```sh
umask 077
docker --context desktop-linux exec -i ntlive-api-1 python -c "$(cat backend/tests/pilot/retrieval.py)" < backend/tests/pilot/questions.tsv > var/quality/replay-new.jsonl
```

## Sales reconciliation

| Scope | Evidence to use |
| --- | --- |
| Historical export and invoice aging | 1 July 2024 to 30 June 2026. The snapshot counts unpaid invoices whose due date is strictly before the cutoff. A stored flag and a calculated balance answer different questions. |
| Fulfilled orders, July–September 2026 | The verified upload contributed 392 rows. SQL and its register agree on 336 fulfilled orders, USD 94,086,051 net and USD 107,258,098.14 gross. These orders extend sales coverage to 30 September only for readers with current access to the upload. |
| Separately authored Q3 sales report | The report claims 220 orders and USD 119,354,905 revenue. Keep the report unchanged. Finance must reconcile its definitions and discrepancy before approval. Do not substitute it for fulfilled order totals or receipts. |

### Q3 discrepancy: what each source says (no reconciliation)

Checked on 13 December against the replica's SQL and the indexed text of *NileTech Quarterly Sales Report, Q3 2026*. Neither source was changed.

- **The report.** It was prepared by Sales Operations, issued 12 October 2026 and marked confidential. It states "total revenue" without saying whether that is net or gross or whether tax is included. It gives 220 orders (July 71, August 66, September 83) and calls August the weakest month. Its comparisons are USD 95.00M for Q3 2025 and USD 129.68M for Q2 2026.
- **SQL, Q3 2026.** The register has 392 rows:
  - 336 fulfilled (July 109, August 125, September 102), 29 cancelled and 27 pending;
  - fulfilled: USD 94,086,051.00 net and USD 107,258,098.14 gross;
  - all statuses: USD 111,638,232.00 net and USD 127,267,584.48 gross;
  - not cancelled: 363 orders and USD 117,137,448.72 gross.

  None of these counts or totals equals 220 orders or USD 119,354,905. By SQL, August is the strongest month, not the weakest.
- **The report's own comparison basis.** Its Q2 2026 figure of USD 129.68M equals the SQL gross over **all** Q2 orders, including 47 cancelled and 39 pending: USD 129,680,671.50. SQL's Q2 fulfilled net is USD 89,841,424.00. The same all-status gross basis gives USD 127.27M for Q3, not the report's 119.35M. So the definition the comparison seems to use does not explain the Q3 headline either.
- **Regions.** The uploaded Q3 rows carry region `UNSPECIFIED`, so the report's regional table cannot be checked against SQL.

The application keeps answering from the register for fulfilled totals, and from the report only when the report is asked for by name. Finance must establish the report's definitions and population.

The later version restricts company-wide quarterly fulfilled totals to an eligible, verified register header for the exact period and current version or the appropriate bound historical summary. Regional and multi-period requests remain separate. It also checks mismatched tax bases, preserves pre-tax and fulfillment wording in Arabic translation, and can quote a unique, dated portfolio aging count through the existing checker. Orders do not establish bank receipts.

## Release checks

- **Final regression, 13 December evening (commit ce03518):**
  - Backend unit: 2,087 passed; ruff, ruff format and mypy are clean.
  - Integration: 786 of 795 passed in the single full invocation. The 9 failures were all Mailpit reconciliation tests sharing one host-port Mailpit with the restart test. Rerun the way Codex isolated them, the restart test passed on its own Mailpit and 7 of the other 8 passed on a cleared Mailpit. The 60-message reconciliation case still failed through host ports, as before.
  - Web 169/169, desktop 112/112; lint, typecheck and build pass.
  - Rollback guard tests 9/9; the replica checkpoint SHA256SUMS verify.
  - The live checkout is still main 0cccb6c. Smoke 13/13 on `quality4`. The synthetic English voice clip transcribed correctly; the synthetic Arabic clip is still refused by the repetition guard (422).
  - Disposable test containers were removed. All 29 Docker volumes remain, with about 5.8 GB of disk free.
- The API access probe matched all ten active readers. All 3,563 hidden document lookups returned 404. The inactive reader was refused. The probe now fails for missing credentials, failed active logins and missing editions.
- The file store matched all 435 current upload digests. Both Google Drive originals, Travel-Policy and Expense-Guide, were unavailable. Their extracted text is not a substitute for original bytes. No matching PDF was found in the workspace.
- Backend coverage across the full invocation and targeted reruns totals 2,078 unit (latest full invocation: 2,078 passed) and 795 integration cases. The original invocation encountered missing Mailpit settings and a frozen test fixture. The corrected document/report group passed 58 tests. The isolated Mailpit restart case passed. The 60-message reconciliation test intermittently failed to establish delivery through host ports and passed on a private Docker network. This is a residual test-environment reliability risk. No external mail was sent.
- Web 169/169, desktop 112/112, frontend lint, typecheck and builds passed. A real Electron smoke run passed against a disposable backend with simulated embeddings. This does not certify every desktop workflow against the unified deployment.
- The English synthetic voice clip transcribed correctly. An Arabic synthetic clip was misrecognized and led to repeated text. A new API guard rejects long repetition instead of placing it in the composer. Validate with natural Arabic recordings before sign-off.
- The T4 notebook profile and connector pinning have local contract tests. The modified notebook has not been launched in a fresh hosted runtime. The rehearsal used the already running gateway. Do not infer T4 or L4 performance from CPU-only tests.
- A private checkpoint of all five stopped replica volumes passed checksum and content verification. See the [migration runbook](../runbooks/niletech-unified-migration.md). The checkpoint preserves later writes but does not apply them to the older schema. Reconcile them before reopening access. No live switch or rollback was performed.
- Disk availability was about 6 GB. Docker reported about 1.8 GB of reclaimable build cache. Prefer a separate backup disk and inspect obsolete build cache before any owner-approved cleanup. Do not delete databases, volumes, source data, backups or saved images.

## Human review before activation

1. Each department owner reviews its records, translations, access grants and effective dates, and records approval against the exact batch fingerprints.
2. Finance reconciles the Q3 report against the register, confirms tax bases, and checks invoice aging separately from sales.
3. A reviewer checks all 80 responses against original questions, exact quotes, authorized active versions and complete source sets. Review all Arabic questions with a bilingual reviewer. Record correctness and support independently, including every missing-evidence request.
4. Review the raw ranks for each denial separately from anything returned to the employee. Decide how to treat authorized distractors prospectively. Preserve the existing scorer and the complete evidence.
5. Verify both Drive PDFs by digest and actual authorized opening. Repeat the full paired evaluation on the intended release model with the final configuration and identical runtime settings on both sides. Resolve critical failures and review regressions before approval.
6. Recheck disk capacity, stopped-write checkpoint, recovery and reconciliation procedures. The owner decides whether to activate. No merge or push is implied.
