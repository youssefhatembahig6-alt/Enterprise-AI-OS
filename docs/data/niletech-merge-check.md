# Local merge review, 14 December 2026

**Hold the merge.** Local development and testing are approved. Department sign-off on the corpus is still outstanding. The independent evaluation remains frozen at [70/102](eval-v2/RESULTS-run1.md). No new overall score is claimed.

The local feature branch contains the [unified migration](../runbooks/niletech-unified-migration.md) and candidate fixes through `f18fbbd`. Remote main was `0cccb6c` at review. The running application on port 3000 still uses the detached checkout at `a2499a1`. Changing main does not change its containers, configuration or volumes.

## Financial checks

The candidate compiles an explicit fiscal year into one continuous period. It requests clarification for unbounded fiscal years, partial coverage or extra filters it cannot preserve. The test uses a different fiscal calendar and independently sums all fulfilled rows. Both the live read-only query and the candidate's reopened SQL evidence give USD 317,830,959.00 for 1,140 fulfilled orders from 1 July 2025 through 30 June 2026.

The [Q3 source discrepancy](niletech-quality-review.md#q3-discrepancy-what-each-source-says-no-reconciliation) remains open for Finance. The Q3 register contains 336 fulfilled orders and USD 94,086,051 net. The separate PDF states 220 orders and USD 119,354,905 in revenue. Preserve both sources. Finance must establish the population and definition used by the report before sign-off.

## Targeted verification

A temporary loopback API ran the candidate with inline dispatch, the connected Qwen3-8B-AWQ gateway, the existing development copies, normal chat mode and the assigned readers. These requests created test history and audit entries. The deployed Celery path and merged build still need their own checks. An earlier preview refused the close-day and invoice questions. The revised ranking favors the closing rule over adjacent deadlines and cause statements over templates.

| Question | Candidate answer | Reopened evidence |
| --- | --- | --- |
| fin-05 | NIL-0022, USD 12,692,608.00 | Analytics Workspace family summary |
| fa-10 | USD 317,830,959.00 | Executed SQL |
| eg-10 and fin-01 | Business day 5 after month end | Month-end checklist |
| sup-03 | Expired ERP token | Two KB-1107 citations |
| ar-10 | Allocated budget USD 419,186.00 | FY2026 Sales budget and spend |

These are known regression cases. The tests leave the answer key and the original run untouched. The five previously incorrect answers passed strict scoring with six of six citations reopening. Local test outputs and access review records stay under ignored `var/premerge/`.

The final candidate ran the five regressions, an English close-day control and all ten permission questions once each. A private copy of the unchanged scorer used the corresponding unmodified rows. It scored 16/16 with all ten citations reopening and no unauthorized disclosures. Eight permission questions received outright refusals. The other two received unrelated permitted material, the Travel Policy in per-03 and the Benefits Guide and Alexandria office profile in per-08. Neither disclosed the hidden amount. Keep these as answer-quality issues.

The smoke tests used the T4 gateway while another preview was running. Their durations are not a controlled latency comparison. Both temporary APIs have been stopped. The usual web endpoint returned HTTP 200 and API readiness passed.

## Access and recovery

- The live application reported 437 active documents, all with active generations. Of these, 78 require dataset permission. The access probe matched the independent policy for all 419 corpus editions. Every one of the 3,563 hidden-document reads returned 404. The inactive identity could not sign in.
- The private review index lists versions, content hashes, departments and baseline reader visibility for all 437 titles. The 102-question baseline names 45 titles. Thirty-seven documents have no reader among the evaluation identities. Review their expected denials or identify an authorized test reader before proposing positive cases.
- All seven frozen checksums and all 12 checksums in the original live backup passed. A fresh network-isolated PostgreSQL restore from the original volume archive matched the saved inventory, including 56 table counts, document and user digests, revision 0027, 88 active documents, 29 users and 2,792 sales orders. Nine rollback unit tests passed. Earlier replica testing covered the full volume switch. No live rollback was attempted.
- Before any actual rollback, preserve subsequent writes using the [checkpoint procedure](../runbooks/niletech-unified-migration.md#roll-back). The original snapshot predates the additional documents and chat activity.

## Engineering checks

Ruff, formatting, strict mypy and the M7 evaluation history check passed. The initial backend pass ran during development and recorded three close-date regressions and nine mail-related failures. The date guard now leaves explicit calendar calculations to the calculation verifier. The disposable Mailpit service needs a persistent database during restart and matching SMTP and HTTP ports. The corrected run passed 2,226 tests including all unit tests, all mail actions, document answers, dataset revocation and sales coverage. The remaining 679 integration tests passed separately. The dataset revocation case was deselected in the second group because it passed in the first. All 2,905 backend tests passed across the two groups. Dependency deprecation warnings and a test JWT key-length warning remain.

## Reproduction

From the backend directory with disposable integration services configured as in CI, run the following commands. Use a persistent Mailpit database for the restart test. Use the development API for the read-only corpus probe.

```bash
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy app tests
.venv/bin/python -m app.evaluation check --git-history
.venv/bin/python -m pytest -q
.venv/bin/python -m app.business_data.corpus_probe ../../reference-data/niletech-0.1.6.zip --credentials "$NILETECH_CREDENTIALS"
```

From the repository root, run `npm test -w @eaios/web`, `npm run build -w @eaios/web` and `npm test -w @eaios/desktop`. On an export of the commit, lint, type checks, the production build, 169 web tests and 112 desktop tests passed. The working copy passed 170 web tests including the extra test in the four existing uncommitted web edits.

After approval, refresh main, review the final diff, merge, test the merged checkout and confirm the deployed revision and volume names. Tag only a verified build. Start `feat/ai-quality-improvements` from that build and keep broader evaluation work separate from the frozen baseline.
