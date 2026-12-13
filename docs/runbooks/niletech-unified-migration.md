# Moving the application to the NileTech data

**Status: prepared, not run on the live application. It needs the owner's approval.**

The result is one application: one frontend, one API with its workers, one database, one search index and one file store. It holds the NileTech business data and all 400 validated corpus records alongside everything the application already has. The original data is not changed. The application moves to copies of its volumes, and the originals stay on the laptop as the backup.

## What changes and what stays

| | Before | After |
| --- | --- | --- |
| Code | `main` at 0cccb6c (live checkout `Grad-wt-local-app`) | `feat/niletech-data`: 0cccb6c plus migration 0028, answer fixes, corpus tools |
| Database schema | 0027_google_connections | 0028_document_dataset (adds an optional dataset binding to documents) |
| Volumes in use | `eaios_postgres-data`, `_redis-data`, `_qdrant-data`, `_storage-data`, `_mailpit-data` | `eaios-nt_*` copies of those five |
| Documents | 88 active (70 archive files, 15 department documents, 1 uploaded sales register, 2 Drive files), as of the 13 December backup | the same 88, plus 349 corpus editions (27 pilot and 303 new records, 19 of them with Arabic editions). The 70 archive files count as corpus records and are not added twice. |
| Users, groups, chats, reports, schedules, Google connection, sales tables | as they are | carried over unchanged in the copies |
| Frontend and desktop code | 0cccb6c | identical (no file under `apps/` or `packages/` changed), so the desktop app needs no reinstall |

The original `eaios_*` volumes are only ever mounted read-only by the migration tools. They are never started again unless the rollback below is used.

## Before starting

- The owner has approved this run and the department owners have approved the corpus records (see [the corpus record](../data/niletech-corpus.md)). These approvals are not yet given.
- Colab serves the pinned model (`dev.py model-status` reports Connected). Indexing the new records needs it.
- Free disk space is at least twice the size of the five volumes plus 3 GB. Check with `df -h /` and `DOCKER_CONTEXT=default docker system df -v`. On 13 December the disk was full once during the rehearsal: free space first.
- Nobody is using the app. Keep employee traffic, connectors and scheduled deliveries paused throughout validation. Do not reopen writes until the owner accepts the cutover. Check for enough separate storage for the rollback checkpoint as well as the original backup.
- Use the reviewed migration tool throughout. Older backup scripts lack the checkpoint guard. Keep the script with the backup if changing checkouts.

Every command below runs in the live checkout, with the live Docker engine:

```sh
cd ~/Documents/Grad-wt-local-app
export DOCKER_CONTEXT=default
U=~/Documents/Grad/NileTech-Data/scripts/niletech_unify.py      # the migration tool
B=~/Documents/Grad/NileTech-Data/backend                         # corpus tools (their venv)
```

If the engine is stopped after a reboot, start it with `sudo systemctl start docker`.

## Activate

1. **Stop writes and record the state.**
   ```sh
   python3 $U status
   docker compose stop api worker worker-background scheduler frontend
   ```
2. **Back up the original.** This writes `var/backups/niletech-unify-<time>/`, which holds:
   - the database dump and roles;
   - an archive of each volume;
   - `.env` and `compose.override.yaml`;
   - an inventory, the checkout commit and a copy of the tool;
   - a checksum file.

   It also keeps the current images under `before-<time>` tags. It refuses to overwrite.
   ```sh
   python3 $U backup
   (cd var/backups/niletech-unify-* && sha256sum -c SHA256SUMS)
   ```
3. **Copy the volumes.** Each `eaios_*` volume is copied at rest to `eaios-nt_*`, and the copy is compared file by file. The command refuses if a copy already exists.
   ```sh
   python3 $U clone
   ```
4. **Switch the code and the configuration.** The branch is checked out in the NileTech-Data worktree, so check out its commit detached. Then point `.env` at the copies. That adds one marked block naming `infra/niletech/compose.unified.yaml` and keeps `.env.before-niletech`.
   ```sh
   git checkout --detach <reviewed feat/niletech-data commit>
   python3 $U use-niletech
   python3 scripts/dev.py up            # rebuilds, migrates the copies to 0028, starts
   python3 scripts/dev.py model-connect
   ```
   If the model stays unavailable while Colab is up, restart the app containers (container DNS after a reboot).
5. **Import the corpus, one batch at a time.** The preflight must show only `add` or `present`. The 70 archive files show `present`. Apply each batch with the fingerprint it printed, and wait for it to become searchable.
   ```sh
   cd $B && . .venv/bin/activate
   Z=../../reference-data/niletech-0.1.6.zip
   C=~/Documents/Grad/Enterprise\ AI\ OS/var/dev-credentials.json
   for n in 1 2 3 4 5 6 7 8 9 10; do
     f=$(python -m app.business_data.corpus_import $Z --credentials "$C" --batch $n | sed -n 's/.*fingerprint //p')
     python -m app.business_data.corpus_import $Z --credentials "$C" --batch $n --apply-reviewed-hash $f --wait || break
   done
   ```
6. **Verify** (all read-only):
   ```sh
   python -m app.business_data.corpus_probe $Z --credentials "$C"        # access, every reader
   python -m app.business_data.corpus_import $Z --credentials "$C"       # all 419 present
   cd ~/Documents/Grad-wt-local-app && python3 scripts/smoke_stack.py --credentials var/dev-credentials.json
   ```
   Then, in the web app, check these:
   - a finance sales question, Arabic and English;
   - a corpus document question, with its citation opened;
   - a denied question as the sales reader;
   - a report PDF;
   - a Drive-only question.

## Roll back

Keep traffic closed. The original database cannot represent all new records. If users have already written to the copies, a rollback preserves those writes in the checkpoint and stopped copies, but the old application will not show them. Review and reconcile the differences with the owners before reopening access. Prefer fixing forward when writes cannot be reconciled. Do not import an upgraded database dump into the old schema.

While the unified checkout and Compose override still exist, stop the services and capture all five volumes. Choose a new private directory on a disk with enough space. The command refuses a running stack, a changed volume mapping or an existing destination.

```sh
cd ~/Documents/Grad-wt-local-app && export DOCKER_CONTEXT=default
U=~/Documents/Grad/NileTech-Data/scripts/niletech_unify.py
C="$PWD/var/backups/unified-writes-$(date -u +%Y%m%dT%H%M%SZ)"
docker compose stop api worker worker-background scheduler frontend
python3 "$U" inventory --out "$C.inventory.json"
docker compose stop
python3 "$U" checkpoint --dir "$C"
(cd "$C" && sha256sum -c SHA256SUMS)
```

Stop on any failure. Verify the original backup and use its recorded commit. Run the following in the same shell, setting ORIGINAL to the verified original backup directory.

```sh
: "${ORIGINAL:?set ORIGINAL to the original backup directory}"
(cd "$ORIGINAL" && sha256sum -c SHA256SUMS)
docker compose down
git checkout --detach "$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["checkout"])' "$ORIGINAL/manifest.json")"
python3 "$U" use-original --checkpoint "$C"
docker compose up -d --wait postgres
python3 "$U" inventory --out "$C.original.json"
python3 "$U" compare "$ORIGINAL/inventory.json" "$C.original.json"
```

The switch refuses migration 0028, an invalid checkpoint, a running copy or any change to the volume contents since the checkpoint. Confirm the original inventory matches before starting application services. After reconciliation and approval, use `python3 scripts/dev.py up` and `python3 scripts/dev.py model-connect`. Keep the saved configuration private. A checkpoint can be restored with `restore-volumes` under a new prefix on the matching unified code.

If the original volumes are ever damaged, rebuild them from the backup into new volumes and run on those. Nothing existing is replaced:

```sh
python3 var/backups/niletech-unify-<time>/niletech_unify.py restore-volumes --dir var/backups/niletech-unify-<time> --prefix eaios-restored
NILETECH_VOLUME_PREFIX=eaios-restored python3 $U use-niletech      # on the branch code
```

## Afterwards

Keep the original volumes and the backup folder until the owner decides otherwise. Deleting them is a separate, explicit decision. The temporary test projects (`nt13pilot`, `nt400`, `ntlive`) live on the Docker Desktop engine and are not part of the application. Keep the rehearsal volumes until the owner explicitly authorizes their removal.

## Rehearsal, 13 December 2026

The steps above were rehearsed on `ntlive`, a copy of the live application on the Docker Desktop engine. It was built from the live commit 0cccb6c with the live override file. The 13 December 08:33 UTC live database backup was restored into it: revision 0027, 88 active documents and 29 users. Its stored files were put back at their original keys from byte-identical local sources: 106 versions, covering every active document except the two Drive PDFs. Results are in the [readiness report](../data/niletech-unified-readiness.md).

## Rollback rehearsal and local activation, 13 December 2026 (evening)

**Rollback rehearsal on the replica (`ntlive`, Docker Desktop): passed.** The replica's configuration was first set through `use-niletech`, so the marked block exists as it would on the laptop. Then the procedure above ran end to end:

- stop writes, then take an inventory;
- stop everything, then take a checkpoint (its `SHA256SUMS` verify);
- `compose down`;
- on a separate copy of commit 0cccb6c, run `use-original --checkpoint` (it re-verified the checkpoint first);
- start Postgres on the original volumes and take an inventory.

`compare` reported the restored inventory **identical** to the replica's original inventory: revision 0027, 88 active documents and 29 users. The rehearsal ran with `NILETECH_PROJECT=ntlive`. Its log and checkpoint are kept privately under `var/unified/rehearsal-*`.

**Drive originals.** The backup's storage archive was restored into a new volume and served by SeaweedFS with no network. Both Drive PDFs are present with the recorded sizes and SHA-256:

| File | Size | SHA-256 (first 12) |
| --- | ---: | --- |
| Expense-Guide.pdf | 29,400 bytes | c928980e021b |
| Travel-Policy.pdf | 29,402 bytes | 1ceef4177a4a |

Only the replica's storage, which was rebuilt from local sources, lacked them.

**Local activation, for development and testing, approved by the owner.**

1. **Backup:** `Grad-wt-local-app/var/backups/niletech-unify-20261213T204047Z`. All 12 checksums verify. It holds revision 0027, 88 active documents, 29 users and 2,792 sales orders. The images are kept as `before-niletech-unify-20261213T204047Z`.
2. **Copies:** all five volumes were cloned to `eaios-nt_*` and compared file by file with the originals.
3. **Other stacks:** the `m8val`, `m7acc`, `eaiostest` and `eaios-pdftest` projects and the `ntlive` replica were stopped. Nothing was removed.
4. **Switch:** the live checkout was detached at the reviewed commit, then `use-niletech` was run. The T4 settings were added: `MODEL_EXPECTED_GPU_MEMORY_UTILIZATION=0.65`, `DOCUMENT_RERANK=true` and `RETRIEVAL_PREFETCH=60`. The earlier configuration is kept as `.env.before-niletech` and `.env.before-t4-settings`.
5. **Start:** `dev.py up` migrated the copies to 0028. `dev.py model-connect` reports Connected to Qwen/Qwen3-8B-AWQ.
6. **Corpus import:** all 10 batches were applied with their reviewed fingerprints. The app now has 437 active documents, the import check shows all 419 editions present, and all 553 indexing jobs are done.
7. **Validation:**
   - the access probe passed for every reader, and every hidden document returned 404;
   - smoke 13/13;
   - Q2 and Q3 SQL sales in English and Arabic, with PDF 200;
   - SKU and incident citations reopen;
   - finance's reconciliation is refused for the sales reader;
   - the travel policy answers;
   - the web app on localhost:3000 shows Drive "2 PDFs" and Gmail connected.

The original `eaios_*` volumes have not been mounted since the clone. To return to them, follow **Roll back** above.
