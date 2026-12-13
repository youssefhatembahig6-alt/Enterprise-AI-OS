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

The later version restricts company-wide quarterly fulfilled totals to an eligible, verified register header for the exact period and current version or the appropriate bound historical summary. Regional and multi-period requests remain separate. It also checks mismatched tax bases, preserves pre-tax and fulfillment wording in Arabic translation, and can quote a unique, dated portfolio aging count through the existing checker. Orders do not establish bank receipts.

## Release checks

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
