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
- Nobody is using the app. Writes are stopped for the backup and the copy.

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

Rollback leaves the copies as they are and returns to the untouched originals. Anything written in the unified application after step 4 stays in the copies only.

```sh
cd ~/Documents/Grad-wt-local-app && export DOCKER_CONTEXT=default
docker compose down                                   # containers only; volumes stay
git checkout --detach 0cccb6c                         # the commit in the backup's manifest.json
python3 var/backups/niletech-unify-<time>/niletech_unify.py use-original
python3 scripts/dev.py up
python3 scripts/dev.py model-connect
```

`use-original` refuses while the checkout still contains migration 0028, so the original database is never started on code that would upgrade it. To prove the original is unchanged, stop the app services and compare inventories:

```sh
docker compose stop api worker worker-background scheduler frontend
python3 var/backups/niletech-unify-<time>/niletech_unify.py inventory --out /tmp/after.json
python3 var/backups/niletech-unify-<time>/niletech_unify.py compare var/backups/niletech-unify-<time>/inventory.json /tmp/after.json
```

If the original volumes are ever damaged, rebuild them from the backup into new volumes and run on those. Nothing existing is replaced:

```sh
python3 var/backups/niletech-unify-<time>/niletech_unify.py restore-volumes --dir var/backups/niletech-unify-<time> --prefix eaios-restored
NILETECH_VOLUME_PREFIX=eaios-restored python3 $U use-niletech      # on the branch code
```

## Afterwards

Keep the original volumes and the backup folder until the owner decides otherwise. Deleting them is a separate, explicit decision. The temporary test projects (`nt13pilot`, `nt400`, `ntlive`) live on the Docker Desktop engine and are not part of the application. Remove them with `docker --context desktop-linux compose -p <name> down -v` once their evidence has been kept.

## Rehearsal, 13 December 2026

The steps above were rehearsed on `ntlive`, a copy of the live application on the Docker Desktop engine. It was built from the live commit 0cccb6c with the live override file. The 13 December 08:33 UTC live database backup was restored into it: revision 0027, 88 active documents and 29 users. Its stored files were put back at their original keys from byte-identical local sources: 106 versions, covering every active document except the two Drive PDFs. Results are in the [readiness report](../data/niletech-unified-readiness.md).
