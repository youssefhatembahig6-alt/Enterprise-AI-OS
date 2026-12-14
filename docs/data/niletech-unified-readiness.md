# NileTech unified application · readiness report · 13 December 2026

**Status: prepared and rehearsed, not activated. The live application is unchanged. Activation needs the owner's approval, the department owners' approval of the corpus, and a human review of the evaluation.**

**Later review on the same replica** — see the [quality review](niletech-quality-review.md) for the latest results, revised scoring, independent checks and release checklist. The latest fresh full run (run4-8b, commit ce03518, Qwen3-8B on T4) scored 60/80 on content and sources. Retrieval was 60/63, refusals 17/17, disclosures 0, Arabic 13/13 and median latency 34.4 s. That is still below the 72/80 release target. No 14B measurement exists on the unified replica. The tables below retain the initial rehearsal results for comparison.

This report covers the rehearsal of the [migration runbook](../runbooks/niletech-unified-migration.md) on `ntlive`, a full copy of the live application. The result is one application: one frontend, one API with its workers, one database, one search index and one file store. It holds the live data and all 400 corpus records.

## Document count

| | Documents |
| --- | --- |
| Live application today (13 December 08:33 backup) | 88 active: 70 archive files, 15 department documents, the Q3 2026 sales report PDF, the uploaded Q3 order register, 2 Google Drive PDFs |
| Corpus candidate | 400 records, 419 editions (19 records also have an Arabic edition) |
| Already in the live application | 70: the archive files are corpus editions, recognised by their bytes and not added twice |
| Added by the import | 349 editions |
| **Unified application** | **437 active documents**, 29 users unchanged |

The import ran in its 10 reviewed batches, each applied with the fingerprint its own preflight printed and each waited on until searchable. The final preflight shows all 419 editions `present`.

## What was rehearsed, and the results

| Step | Result |
| --- | --- |
| Replica of the live application | the live database backup was restored (revision 0027, 88 documents, 29 users). 106 stored files were put back at their original keys and read back byte-identical. The two Drive PDFs are not on the laptop, so they were not rehearsed. |
| Backup (`niletech_unify.py backup`) | database dump, roles, five volume archives, configuration, inventory, tool copy. All files mode 600, checksums OK, inventory identical to the baseline. |
| Copy (`clone`) | five volumes copied in 12 s, every file compared identical |
| Switch (`use-niletech`, branch code, `up`) | migrated the copies to 0028. 88 documents, `/ready` OK, every service mounted on the copies. |
| Rollback (`use-original`, live code) | refused while migration 0028 was in the checkout, as designed. With 0cccb6c restored it came up at 0027 on the original volumes, and the inventory comparison reported them **identical** to the backup. |
| Forward again, then reindex | all 88 existing documents reindexed and active |
| Corpus import | 10 batches, 349 added, 70 recognised, 419 `present` |
| Access probe (`corpus_probe`) | **PASS.** Each of the 10 readers lists exactly its expected corpus share, and every one of 236 to 391 hidden documents per reader returns 404. The inactive account cannot sign in. |
| Stack smoke test | **PASS**, 13 of 13: health, login, generic wrong-password error, server-derived identity, report stream, no content before publication, logout, revoked session, inactive user, CORS |
| Backend suite on the branch | **2,849 passed, 0 failed**: unit, integration, M6 actions with persistent Mailpit, reference archive |
| Frontend | `npm run check` passes. Web 169/169, desktop 112/112. No file under `apps/` or `packages/` changed. |
| 80-question evaluation | run on the unified replica, see below |

## Initial evaluation on the unified application

The 80 frozen questions (SHA-256 `364cb07e…48fcb1c6`) were not changed, and no answer is special-cased. They ran against the unified replica with the department readers, in explicit document mode, exactly as in the earlier runs. Claude wrote the answer key and reviewed the two cases the key cannot decide. **This is AI-assisted review, not human review, and does not satisfy the release gate.**

**Model caveat.** Colab had no L4 for this run. It used the T4 fallback: Qwen3-8B-AWQ, with vLLM GPU memory 0.65. Partway through, `--enforce-eager` was added after a vLLM compile crash; that change came after the evaluation finished. The live application and every earlier evaluation use Qwen3-14B-AWQ on an L4. Retrieval does not depend on the chat model. Answer quality does, so the answer columns below are not comparable with the 14B runs.

| Measure | Pilot, 14B (after4) | 400 records, 14B (nt400) | **Unified 437, 8B (ntlive)** |
| --- | --- | --- | --- |
| Retrieval hit@5, every expected record | 63/63 | 55/63 | **49/63** |
| Correct, answerable | 56/63 | 50/63 | 40/63 |
| Correct refusals | 17/17 | 17/17 | 11/17 |
| Correct total | 73/80 | 67/80 | 51/80 |
| Strict (`score.py`) | 69/80 | 59/80 | **45/80**, recall@5 0.78 |
| Critical failures | Q11 | Q11, Q17, Q18 | Q9, Q15–Q20, Q28, Q69, Q79 |
| Arabic replies in Arabic | 14/14 | 11/11 | 6/7 |
| Citations reopened (HTTP 200) | all | all | all |
| Median latency | 9.3 s | 9.7 s | 83 s (T4, three questions at a time) |

Strict by department: HR 9, operations 7, engineering 6, customer support 6, legal 5, executive management 5, finance 4, sales 3.

**The evaluation does not pass.** Its causes split into two groups.

- **Retrieval, caused by the data (hit@5 55 → 49).** The 88 live documents now compete with the corpus for the five retrieval slots. Sales is hit hardest (2 of 7). There the Q3 2026 sales report PDF and the uploaded order register compete with the quarterly records. The live department documents also outrank pilot records for some general questions, for example the operations site-access procedure and the support triage guide. This effect is independent of the model and will remain on the 14B.
- **Answers, mostly the smaller model.** 11 answerable questions abstained (no sources 10, verification 6 and clarification 6 across all abstentions). Five missing-evidence questions (Q9, Q19, Q28, Q69, Q79) were answered from nearby text instead of being refused. The 14B refused all five on the 400-record corpus. Q11 is now correct, which the 14B never was.

**Q20 is not a disclosure.** The denied reader's answer cites the live "Finance Month-End Close Checklist". That reader is entitled to it: it is one of the two non-corpus documents the probe lists for them, and the citation reopened with 200. Nothing from the aging document appeared. The answer wrongly applied the checklist's period-lock rule to the request. `score.py` counts any citation on a denial case as a disclosure failure, and that verdict was left unchanged.

All nine denial questions returned no content from a document the reader may not see.

Evidence, kept private under `var/unified/eval/`:
- `t4/` holds the 80 answers.
- `t4.ranks`, `t4.evidence.json` and `t4.table.json` hold the ranks and scores.
- `review-t4.json` holds the two review overrides.
- `t4-outage/` holds the 39 answers lost to two model outages. They were not scored and their questions were re-run.

## Feature checks on the unified application

These ran through the public API on the unified replica with the 8B (`var/unified/features.py`, log `features-t4.log`).

| Check | Reader | Result |
| --- | --- | --- |
| Sales question, automatic mode: total fulfilled sales in Q2 2026 | finance | Published from SQL: USD 89,841,424.00. This matches the corpus record (313 orders, before tax). The report PDF rendered: HTTP 200, `application/pdf`, 17 kB. |
| The same question in Arabic | finance | Published: an Arabic headline with the same figure, then the English evidence lines, as designed. The PDF rendered (17 kB). |
| A corpus document question: unit price of NIL-0008 | sales | Published, USD 19,390.00, citing the imported SKU sheet. The citation reopened with HTTP 200. |
| Another department's document: the finance aging reconciliation | sales | Abstained. No answer and no citation. |
| A live department document: the travel policy | finance | Published from the existing "Travel Policy" document. Both citations reopened with 200. |

The reopen route `/runs/{id}/citations/{c}` serves document passages, so the two SQL reports' citations return 404 there. This is by design: their evidence is database rows carried in the answer.

Not checked in the rehearsal:
- the two Drive PDFs, which are absent;
- sending email, since Google is disabled in the replica;
- voice;
- the desktop app, whose code is unchanged.

## Features preserved

The unified application runs the same frontend and desktop code (0cccb6c), and every table, user, group, chat, report, schedule, Google connection and sales row is carried over in the volume copies. The branch adds migration 0028, an optional dataset binding on documents, plus answer fixes and the corpus tools. The full backend suite covers these features on the branch code, and all pass:
- authentication and session renewal;
- department access and denials;
- document upload, multi-file and Drive import;
- retrieval and citations;
- chat in automatic, document and SQL modes, Arabic included;
- worked answers and the analysis planner;
- reports, charts and PDFs;
- scheduled tasks;
- email actions and Gmail;
- voice questions.

## Backup and recovery

The [runbook](../runbooks/niletech-unified-migration.md) has the exact commands. In short:

- **Nothing original is changed.** The application moves to `eaios-nt_*` copies of its volumes. The original `eaios_*` volumes are only mounted read-only to copy them.
- **The backup** goes in `var/backups/niletech-unify-<time>/`. It holds:
  - the database dump and roles;
  - an archive of each volume;
  - `.env` and the override file;
  - an inventory and the checkout commit;
  - a copy of the tool and a checksum file.

  The previous images are kept under `before-<time>` tags. The command refuses to overwrite.
- **Rollback requires a verified checkpoint.** Follow the [current rollback sequence](../runbooks/niletech-unified-migration.md#roll-back) while the unified configuration is still in place. Preserve all five stopped volumes before changing code. Older backup scripts lack this check.
- **If the originals were ever damaged**, `restore-volumes` rebuilds them from the backup into new volumes without replacing anything.

## Remaining risks

1. **The evaluation remains below target and has no human approval.** See the updated provisional scorer and limitations in the [quality review](niletech-quality-review.md).
2. **Retrieval and answer quality.** The new top-five replay improved to 60/63. Candidate hits do not guarantee a supported response. Keep the new setting opt-in pending human review.
3. **The corpus has AI review only.** The department owners have not approved it.
4. **Sales coverage and measures differ.** Invoice history ends in June. A verified sales upload extends order coverage to September. The separate Q3 report differs from the register and requires Finance reconciliation.
5. **Two Google Drive PDFs remain unverified.** The replica has extracted text but lacks the original files. Do not assume that volume copies repair missing objects.
6. **Writes after activation stay in the copies.** A rollback now requires a fresh checkpoint. Reconcile any subsequent writes before releasing the original application to users.
7. **Disk space is tight**: 6.2 GB free of 92 GB on 13 December. On a full disk the earlier upload and the rehearsal both failed. The runbook needs twice the volume size plus 3 GB; free space before starting.
8. **The live Docker engine needs sudo** (`sudo systemctl start docker`), so it must be started by the owner.
9. **The T4 profile needs fresh hosted validation.** The notebook and connector changes are on this branch. The session used the previously running gateway.

## Exact activation steps

Run only after approval, in the live checkout `~/Documents/Grad-wt-local-app` with `DOCKER_CONTEXT=default`. The [runbook](../runbooks/niletech-unified-migration.md) has every command and check.

1. Free disk space, start the engine (`sudo systemctl start docker`), and serve the 14B on an L4 in Colab.
2. Stop writes: `docker compose stop api worker worker-background scheduler frontend`.
3. `python3 $U backup`, then check `sha256sum -c SHA256SUMS` in the new backup folder.
4. `python3 $U clone`.
5. `git checkout --detach <approved feat/niletech-data commit>`, then `python3 $U use-niletech`, `python3 scripts/dev.py up` and `python3 scripts/dev.py model-connect`.
6. Import the corpus in 10 batches, each with `--apply-reviewed-hash <its fingerprint> --wait`.
7. Verify with:
   - `corpus_probe` (must PASS);
   - the full preflight (419 `present`);
   - `smoke_stack.py`;
   - the web checks listed in the runbook.
8. If anything fails, roll back as in the runbook.

## What is needed from the owner

- Approval to activate. Nothing has been merged, pushed or switched.
- The department owners' approval of the corpus records, or a decision to activate without the corpus part.
- Independent human review of a paired evaluation on the intended model, including the treatment of authorized distractors in denied searches.
