# NileTech 400-record corpus · 13 December 2026

**Status — private candidate, not approved.** The corpus was built and validated in disposable Compose projects only. No existing tenant, volume, original archive or `eaios` Docker project was changed. Department review of the new records is still required before any of them reach employees. Nothing here claims that approval.

## What the corpus contains

Every business record is counted once. Two builds from the pinned archive match byte for byte.

| Collection | Records | Source and sharing |
| --- | --- | --- |
| Archive documents | 70 | The archive's own files, byte for byte, shared as [`scripts/reference_pack_documents.py`](../../scripts/reference_pack_documents.py) shares them. Contracts are Legal-only and limited to their country. The payroll register has no grant. |
| Pilot records | 27 | The reviewed candidates of `app.business_data.pilot`, unchanged, with their two Arabic editions. |
| New records | 303 | Computed only from archive tables by `app.business_data.corpus`. |
| **Total** | **400 records, 419 editions** | 19 Arabic editions. 78 records are bound to the `sales.fulfilled` dataset. |

New records by department:

| Department | Records | Content |
| --- | --- | --- |
| Sales | 153 | 120 account profiles (country, region, owner, order counts by status, products, contract match, territory flags, no amounts). 25 SKU sheets. 8 quarterly target notes that warn the target basis is unverified. |
| Finance | 85 | 24 monthly sales closes, 32 region-quarter tie-outs and 6 product-family totals, all dataset-bound. 16 department budget reviews and 7 expense-category reviews, Finance-only but unbound. |
| HR | 38 | 8 staffing profiles with Arabic editions, 8 course summaries, 8 leave summaries, 2 review-cycle distributions, 11 vacancies shared with all staff, 1 attendance summary. |
| Executive management | 13 | Leadership team, 6 announcement topics (the archive repeats some announcements with different dates, which each record flags), 6 service lines with Arabic editions. |
| Engineering | 6 | Product line registers. The source has no release dates or versions, and each record says so. |
| Customer support | 4 | Regional support coverage with account lists. |
| Operations | 4 | 3 office profiles with Arabic editions, 1 source role catalogue. |

Cross-department links connect account profiles to the product register and contracts, monthly closes to quarterly tie-outs, budgets to expense categories and policies, vacancies to offices and staffing, and support coverage to account profiles. A link is review metadata. It never adds a grant.

### Guarantees checked by every build

- Every amount comes from source rows. Monthly, regional and family amounts are read back from the rendered text and reconcile with the pinned quarterly controls. The monthly booked value matches the archive's monthly revenue table.
- No salary figure, review text or individual leave appears in a new record. The build fails if a salary amount appears in any new body.
- Finance-derived records are shared only with the finance reader, with the explicit deny for the denied reader. Sales-derived figures also require current `dataset.query`.
- The application's policy engine decided 10,894 identity and edition pairs across both tenants. Each decision matched an expectation computed independently from the identity facts.
- Arabic editions share version, date, status, department, permissions and every number with their English edition.
- Archive files keep their content digests. Unique bodies, resolvable links and searchable text are checked for every edition.

## Rebuild, compare and import

Run from `backend/` with the locked Python 3.13 environment. Keep outputs private and outside searchable folders.

```sh
set -eu
umask 077
export EAIOS_REFERENCE_ZIP=../../reference-data/niletech-0.1.6.zip
python -m app.business_data.corpus "$EAIOS_REFERENCE_ZIP" ../var/corpus-a
python -m app.business_data.corpus "$EAIOS_REFERENCE_ZIP" ../var/corpus-b
diff -r ../var/corpus-a/candidate ../var/corpus-b/candidate
cmp ../var/corpus-a/manifest.json ../var/corpus-b/manifest.json
(cd ../var/corpus-a && sha256sum -c --quiet SHA256SUMS)
python -m pytest -q tests/unit/test_corpus.py
```

Each output holds `candidate/` (419 Markdown editions), `manifest.json` (provenance, sources, permissions, dataset binding and digest per edition), `SHA256SUMS`, `validation.json` (counts, access matrix, manifest digest) and `batches.json` (10 import batches of 40 records, archive and pilot first). The 13 December manifest digest is `59daa526c51e624fed338463e80d956900f3a35b34d72391e4357d7dfb267361`.

Import only into a disposable stack, one writer, one batch at a time:

```sh
python -m app.business_data.corpus_import "$EAIOS_REFERENCE_ZIP" --credentials CREDS --batch 1
python -m app.business_data.corpus_import "$EAIOS_REFERENCE_ZIP" --credentials CREDS --batch 1 \
  --apply-reviewed-hash FINGERPRINT_PRINTED_ABOVE
```

The preflight signs in as department administrators and lists each edition as add, present, pending, changed, duplicate, permissions or blocked. Anything but add or present stops the batch. The import never replaces a document or changes its sharing. Repeat the preflight until the batch is present before starting the next one.

## Running the isolated environments

Two disposable Compose projects exist on the Docker Desktop engine (context `desktop-linux`). Each has its own volumes, image tags and private settings under the git-ignored `var/` folder. Both use host ports 8000 (API) and 3000 (frontend), so only one can run at a time. Neither touches the `eaios` project.

| Project | Contents | Wrapper | Sign-in file |
| --- | --- | --- | --- |
| `nt13pilot` | 29 pilot editions, sales tables | `sh var/check13/compose` | `var/check13/login/dev-credentials.json` |
| `nt400` | 419 editions of the 400-record candidate, sales tables | `sh var/check400/compose` | `var/check400/login/dev-credentials.json` |

To switch to the expanded corpus, from the checkout root:

```sh
sh var/check13/compose stop     # keeps the pilot volumes
sh var/check400/compose start   # or: sh var/check400/start for a fresh project
curl -s localhost:8000/ready
```

Open <http://localhost:3000>, use the organization `niletech`, and sign in with a reader from that project's private sign-in file: for example the finance reader for dataset and Finance records, or the sales reader for account profiles. The Colab model gateway must be serving the pinned model. Readiness does not check it.

To return to the pilot, swap the two commands: stop `nt400`, then start `nt13pilot`. The pilot came back from this swap with its 29 documents and passed `scripts/smoke_stack.py`. To remove the expanded environment entirely, run `sh var/check400/compose down -v`. That deletes only `nt400` volumes. The source archive (`e220664c…fb42d3`), the original `eaios` project and its volumes, and every pilot volume are never written by either project.

## Release gates still open

The release gates in the [candidate review](niletech-release.md) still apply. Department owners must review the new records and their sharing. The 80-question evaluation has an AI-written answer key and AI review, not human review. It does not pass on either corpus, and the expanded corpus scores lower than the pilot because derived records compete with their sources (see the [evaluation report](niletech-evaluation.md)). Recovery of the existing tenant has not been rehearsed. Until these are closed, the corpus stays a private candidate.
