# NileTech candidate review · 13 December 2026

**Status — candidate documents offline.** The application branch changes reporting rules and adds migration 0028_document_dataset. The [13 December validation](niletech-validation.md) used fresh databases and an isolated Compose project. The existing tenant and its files were left untouched. The [frozen inventory and recovery procedure](niletech-baseline.md) cover the original source. Its six vendored tables and old evaluation corpus stay unchanged.

## Rebuild and compare

Use the locked backend Python 3.13 development environment. Run these commands from backend/. Use fresh private output directories for every run. The source ZIP stays outside the checkout.

```sh
set -eu
umask 077
export EAIOS_REFERENCE_ZIP=../../reference-data/niletech-0.1.6.zip
python -m app.business_data.review_pack "$EAIOS_REFERENCE_ZIP" ../var/run-a
python -m app.business_data.review_pack "$EAIOS_REFERENCE_ZIP" ../var/run-b --previous ../var/run-a
diff -rq ../var/run-a/candidate ../var/run-b/candidate
cmp ../var/run-a/manifest.json ../var/run-b/manifest.json
python -m app.business_data.pilot_import "$EAIOS_REFERENCE_ZIP"
python -m pytest -q tests/unit/test_business* tests/unit/test_pilot* tests/unit/test_snapshot_reports.py tests/unit/test_policy* tests/unit/test_chat_routing.py
python -m app.evaluation check --base origin/main --git-history
python -m mypy app tests
ruff check .
ruff format --check .
```

The review pack verifies every ZIP member. It writes 27 candidate business records across eight departments plus two Arabic editions. Its manifest binds the content digest, version, owner role, purpose, effective date, linked records and proposed sharing. Manifest links are private review metadata. Never present a linked title or fact without checking the linked resource independently.

Keep the three CSV files, manifests, revision and connector exercises, and evaluation data outside searchable folders. Use the invoice reconciliation to trace any amount from order through issue date, due date, label and aging. The catalogue preserves 25 source SKUs and six provisional families. Blank billing units, periods and approved aliases await the product owner. Do not infer subscription lengths from suffixes. A missing exact counterparty match for each of the top five accounts means no verified renewal evidence. The R17 incident and delivery story is fictional.

## Controls and interpretation

| Check | Offline evidence |
| --- | --- |
| Aging at 30 June 2026 | 548 past due including 370 labelled OPEN. Of 189 labelled OVERDUE, 11 are current. Due today stays current. |
| Q1 2026 | 291 fulfilled orders. USD 80,934,385 before tax. The largest fulfilled order is traced to its February invoice. No city or sector inference. |
| Regional reconciliation | Unchanged EMEA 151,749,096, EUROPE 151,673,415, GULF 117,288,459 and NORTH_AFRICA 114,252,276. Total USD 534,963,246. |
| Country versus region | 23 customers in Egypt recorded in Europe. 59 overall geography exceptions. 1,560 orders have a different representative from the account owner. No reassignments. |
| Scale | Top five accounts contribute USD 30,039,668. Quantities and prices reconcile. Commercial plausibility requires contract periods and pricing review. |
| Safety | Policy evaluator exercised 754 identity and document combinations. These are proposed permissions. A mock API accepted a new file once and blocked drift. |
| Reproducibility | Two fresh builds matched byte for byte. The second comparison reported zero additions, edits, removals or permission changes. |

The report workflow uses the source invoice snapshot date, independent of later sales coverage. Ask for “invoices past due”, “invoices marked OVERDUE”, “OPEN invoices past due” or a specific issue quarter. An issue quarter filters the invoices whose **snapshot** status is measured. Historical balances and cash receipts cannot be determined. Unsupported scopes request clarification. Use “Sales for SKU NIL-0001”, “Sales for Integration Gateway family” or “Which customers are in Egypt but assigned to Europe?” for the other deterministic reports. The territory report includes customers with orders in the covered period.

## Disposable deployment after approval

1. Record the active revision, inventory, grants and baseline results as described in the recovery procedure. Check the intended model, gateway and index. Run the integration suite including `tests/integration/test_report_strict_regression.py`. Keep outbound providers disabled.
2. Review the synthetic narrative and document sharing with the department owners. A planned link never adds a grant. Keep the old parser commentary out of employee search. It is an immutable benchmark. Markdown is supported by the current parser. CSV is for private audit. Word, PowerPoint, scans, final report PDFs and Arabic display still need review before production use.
3. For a read-only preflight against the disposable API on localhost port 8000, run `python -m app.business_data.pilot_import "$EAIOS_REFERENCE_ZIP" --credentials ../var/dev-credentials.json`. It signs in as department administrators. To queue the reviewed set only after approval, append `--apply-reviewed-hash` followed by the exact fingerprint printed at preflight. Use one writer. Repeat preflight after indexing. All 13 eligible editions should say present. A partial failure is recoverable by rerunning preflight. Changes, duplicates, pending ingestion and permission drift stop the batch. A missing or unexpected dataset dependency flag also stops comparison of an existing edition. No automatic retirement or overwrite.
4. **Finance stays offline.** The 16 finance editions require both file access and current dataset.query permission. The offline policy checks both. Live upload alone cannot enforce that dependency after revocation. Migration 0028 adds an optional tenant-scoped dataset reference to documents. The upload field required_report_key resolves sales.fulfilled to its resource ID within the upload transaction. The application role cannot update this column. Search eligibility and individual reads evaluate both permissions. Existing uploads remain unbound. Upgrade every reader and worker before testing the first bound upload. Running older code against the new schema would skip this additional check. Verify search, citation replay, cached answers and attachments after revocation before enabling those editions. Run the new test_dataset_revocation_hides_derived_upload integration test. Downgrade refuses to drop the column while any bindings remain, including tombstones. Use the rehearsed pre-upgrade snapshot for rollback. A combined management answer must omit every inaccessible source. No existing identity receives broader access.
5. The isolated exercises illustrate policy revisions, an amended synthetic agreement, a draft decision, a local mail thread, minutes and repository references. Test effective versions separately before indexing them. Require approval for Mailpit and keep real delivery off. OAuth Drive is PDF-only. A repository file containing an issue reference does not establish issue search. Verify RTL presentation and translation parity on desktop.

## Evaluation and release

The 80 prompts in `backend/tests/pilot/questions.tsv` are separate from the pilot manifest. Freeze them before live runs and keep them out of the prompt tuning process. There are 10 per department, 14 Arabic prompts, eight multi-source requests, eight missing-evidence cases and nine denial cases. Use each department's reader except when a question specifies a different identity. Retest revocation with the same login and previous citation IDs.

Use `python tests/pilot/score.py` to list the question hash and case IDs. For each run, record mode (live), model, reviewer, index_id, prompt_hash, permissions_hash, retrieval_hash, questions_hash and results. Key results by case ID. Each row needs ordered ranked business IDs, citations as business IDs, latency_ms, evidence_ref, and boolean correct, supported, no_disclosure, current_access and abstained fields. Review actual answers and cited passages. Check the active version and language before mapping a citation to a business ID. Explicitly check snippets, file names and exported content for disclosure. Never store credentials in evidence.

Run `python tests/pilot/score.py before.json after.json`. It requires matching settings and human review, counts a multi-source hit only if all required records appear in the first five, and reports department results and median latency. A 90% overall retrieval rate among answerable questions is necessary. Critical finance, permission and missing-evidence failures block acceptance. Investigate any regression. The scorer lists lost correct answers and retrieval hits by case ID even when another improvement offsets the loss in department totals. A question marked as abstained cannot count as a correct answer to an answerable case. The scoring unit test uses contrived inputs to check the scorer and gives no live quality estimate.

Do not expand toward 400 for any employee until live acceptance, version freshness and access checks pass. Live acceptance has not passed. The 400-record candidate described in the [corpus record](niletech-corpus.md) was prepared and tested only in a private disposable project, as this gate allows. Then count existing usable documents once, add only distinct coverage in batches of 25–50, and repeat the checks. Before merging, rehearse restoration in an isolated stack and verify the original grants, active editions, index, totals and post-snapshot uploads. The live report checks and disposable recovery exercise cover only the scope in the [validation record](niletech-validation.md). Department review, a human-reviewed paired document evaluation and recovery of the existing tenant remain open. The AI-reviewed live runs are recorded in the [evaluation report](niletech-evaluation.md).
