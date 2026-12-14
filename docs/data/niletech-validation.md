# NileTech validation on 13 December 2026

The application ran against a new Compose project with separate volumes and image tags. The source ZIP, vendored tables, frozen evaluation fixtures and existing tenant volumes were unchanged. No pilot editions were queued. External mail and service connectors stayed disabled.

## Live checks

Docker Desktop ran PostgreSQL 17.6, Redis 7.4.5, Qdrant 1.15.4, SeaweedFS 3.96 and Mailpit 1.27.11. The API, frontend, two workers and scheduler passed their health checks. Alembic reached `0028_document_dataset`. The first import matched the source fingerprint for 120 customers, 25 products, 2,400 orders, 6,067 lines and 2,400 invoices. Repeating it inserted zero rows.

The gateway served Qwen3-14B-AWQ at revision `31c69efc29464b6bb0aee1398b5a7b50a99340c3`. The table combines interactive API checks on a disposable database and checks through the Compose workers. Only the first two rows included PDF download and digest verification through Compose.

| Finance reader request | Result |
| --- | --- |
| Q1 2026 net sales and fulfilled order count | USD 80,934,385.00 across 291 orders |
| Invoices past due on 30 June 2026, in Arabic | 548, USD 178,299,557.94 with both Western and Arabic-Indic digits |
| OPEN invoices past due | 370, USD 119,511,911.40 |
| Invoices marked OVERDUE | 189, USD 61,627,378.56 |
| Sales for SKU NIL-0001 | USD 45,620,401.00 |
| Sales for Integration Gateway family | USD 23,382,009.00 |
| Customers in Egypt assigned to Europe | 23 rows |
| Cash received in Q1 2026 | Abstained because payment history is missing |

The sales reader and explicitly denied reader received no figures or citations for the two Compose questions. Both PDF endpoints returned 404 for those readers. The isolation tenant had its report pack disabled by default. The integration suite separately exercises the empty dataset with that pack enabled.

The first Arabic run abstained on the translated phrase “were there” and a month-first date without a comma. Both variants passed after the parsing fix. The first Compose launch also revealed that an empty optional Drive root prevented startup. The API now treats the empty value as unconfigured and continues to reject invalid folder identifiers.

## Document and restoration checks

Three builds matched on candidate content and manifest. Each checked 754 access decisions. The live read-only preflight reported 13 proposed additions. A separate synthetic test file exercised the importer on a disposable API with fake inference. Repeating the import after ingestion found the existing edition. Altered content blocked the batch.

The recovery exercise used a stopped disposable API, a PostgreSQL custom-format dump and a copy of its filesystem object store. A new database used the original disposable roles. The sales fingerprint, grants, document rows, versions, report profiles and object digests matched before reindexing. An isolated Qdrant collection rebuilt from one test document returned the same cited passage. Q1, aging and denial checks passed again. A second exercise used an unbound fixture downgraded to revision 0027. After taking the snapshot, the test upgraded to 0028 and captured a late upload separately. Restoring 0027 and applying 0028 preserved the unbound document. Replaying the late file through the API gave it a fresh ID with the same version, filename, digest, department restrictions and grants. Finance retained access and sales was denied. These exercises used fake inference and a filesystem object store. They did not test recovery of the existing tenant or its SeaweedFS volume.

A separate integration test revoked dataset access during the same login. The document disappeared from search and listing. Citation, whole-document and file requests failed, replay withheld content, saved results were empty and a repeat question had no sources. A live gateway check with a synthetic review note also published a cited answer before revocation and blocked the original, citation, replay and repeated question afterward. A cross-tenant binding failed. The app role lacked update access to the binding. Downgrade with a retired bound document failed and left the revision and binding intact.

## Automated results

- All 2,025 backend unit tests passed. Ruff lint and formatting, strict mypy and the M7 evaluation history check passed.
- The initial integration sweep had 789 passes and one failure. The failing document test expected a bare invoice count to cite commentary. The corrected test explicitly requests commentary. Automatic report tests check the numeric question against SQL. The document-answer, history and strict-report rerun passed all 113 tests. Three newly collected cases also passed across the targeted runs, bringing coverage to 793 distinct integration tests. These totals combine the initial sweep and targeted reruns. The service run included Mailpit receipt persistence across restart.
- Frontend lint, type checking and production build passed. Web tests passed 169 of 169 and desktop tests passed 112 of 112. Both source and packaged Electron smoke tests passed on Linux with the mock backend. The local-folder smoke passed against the disposable real backend using fake embeddings. The Compose smoke passed with the live gateway configured.
- Warnings covered deprecated library APIs and short HMAC test keys in algorithm rejection tests. Windows, separate GPU benchmarks and a full visual RTL review were outside this run.

## Reproduction

Use the [release commands](niletech-release.md) for offline checks. For service tests, configure the disposable URLs and Mailpit restart command as in [CI](../../.github/workflows/ci.yml). Use a dedicated Mailpit instance. From the checkout root run the following with the locked Python environment and Node 22.19.

```sh
export EAIOS_REQUIRE_INTEGRATION=1 EAIOS_REQUIRE_MAILPIT_RESTART=1
(cd backend && EAIOS_REFERENCE_ZIP=../../reference-data/niletech-0.1.6.zip python -m pytest -q)
npm run check
npm run test:web
npm run test:desktop
python scripts/m5_desktop_smoke.py --disposable --out var/desktop-check.json
```

For the live smoke test, use fresh Compose volumes, a separate project name and separate image tags for the backend and frontend. Configure the pinned gateway, leave outbound providers disabled, migrate, seed development users and run `import-business-data` twice. Run `python scripts/smoke_stack.py --credentials PATH` with that project's private credentials file. Check the figures above in automatic chat mode and reopen each downloaded report under the denied identities. Readiness alone does not verify the model.

## Later the same day: pilot and 400-record runs

After the checks above, the 29 pilot editions were indexed in the disposable `nt13pilot` project and the 80 frozen questions ran live four times while answer failures were fixed (commits 433040b and de264b7). The 400-record candidate was then imported into a second disposable project, `nt400`. The [evaluation report](niletech-evaluation.md) has the measured results, the [corpus record](niletech-corpus.md) the build and import. On the final code, 2,047 backend unit tests passed, and Ruff, formatting and strict mypy passed. The integration results are in the evaluation report. Answers were reviewed by an AI model, not a human.

## Remaining release checks

Keep all 16 finance editions offline. Department review of the 13 other editions, a human-reviewed paired run of the 80 frozen prompts, RTL display review, and an existing-tenant recovery rehearsal including late uploads remain open. The frozen question file has SHA-256 `364cb07effc69e3ba3e35bccd5c807696915c4e265592a043a18940d48fcb1c6`. The AI-reviewed document scores in the evaluation report do not satisfy the human-review requirement, and no approval for expansion is claimed.
