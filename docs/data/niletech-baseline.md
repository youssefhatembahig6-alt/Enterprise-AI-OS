# NileTech 0.1.6 baseline and dry run

Captured 13 December 2026 against main at `0cccb6c740c019a3b0481ab86e6822afb55db63f` (PR #90). GitHub listed no open PRs at inspection. The repository migration head is `0027_google_connections`. The installed revision, current index, uploads and connector state remain unverified. This audit makes no changes to the tenant.

## Reproduce from backend/

Use the project's Python 3.13 development environment.

```sh
python -m app.business_data.baseline | diff -u ../docs/data/niletech-baseline.json -
python -m pytest -q tests/unit/test_business* tests/unit/test_policy* tests/unit/test_sales*reference.py
```

The [aggregate report](niletech-baseline.json) checks six sales tables against the pinned manifest. Other export counts come from that manifest. The complete owner archive also passed local verification, including its 70 files (60 contracts, eight policies, one report and one public document). Archive SHA-256 was `e220664ca64a21a78450fb1abcc649c45e1038a18064bc33aabadff866fb42d3`. The 200 source users are separate from the demo identities.

For a private replay, use a protected directory outside Git. The ZIP reader accepts only the pinned original. Never relax verification to accept a candidate.

```sh
set -eu
umask 077
work=$(mktemp -d)
for name in before replay; do
  python -m app.business_data.baseline --inventory ../../reference-data/niletech-0.1.6.zip > "$work/$name"
done
cmp "$work/before" "$work/replay"
python -m app.business_data.baseline --diff "$work/before" "$work/replay"
```

Two runs produced identical inventories of 11,083 identities and zero differences. For a proposed change, replace the second argument of --diff with the candidate inventory. Use the same table/id keys and record and access digests from inventory(). It compares six sales tables and document metadata, including source content hashes. Owner, department, classification, country and explicit ACL rows determine the document access digest. Removals or access changes exit 1 and require review. Inspect additions and content changes even on exit 0. Keep IDs, diffs and hashes private. This comparison cannot establish effective live permissions, group membership or index freshness.

## Metric decisions for review

As of 30 June 2026, USD. The following are offline controls pending owner review. No production reporting rules or frozen answers changed.

| Measure | Scope and control | Reviewer |
| --- | --- | --- |
| Gross order value | Sum total including tax once per order across all statuses, USD 782,841,352.74 | Sales |
| Net fulfilled sales | Sum subtotal by order date for FULFILLED only. Q1 2026 has 291 orders and USD 80,934,385.00. All eight quarters reconcile to quantity times unit price. | Sales |
| Invoice value | Sum amount once per invoice by issue date. Never sum after a line join. | Finance |
| Gross past due | OPEN or OVERDUE with due date strictly before snapshot, including cancelled orders. 370 + 178 = 548, USD 178,299,557.94. Due today stays current. Reject invalid dates. | Finance |
| Stored OVERDUE | 189 by label, including 11 current. Keep the source label for audits. | Finance |
| Geography | Preserve recorded region and separate country. Review 59 mismatches before remapping. | Sales |

Review 196 paid and 57 outstanding invoices on cancelled orders and 208 paid on pending orders. No inference of collectible balances, payment dates, historical outstanding balances or recognized revenue from these labels.

## Expected access and evidence

[Policy fixtures](../../backend/fixtures/policy_cases.toml) describe sales-reporting dataset.query. Check each document separately before combining evidence.

| Demo identity | Expected result |
| --- | --- |
| NileTech finance-reader | Allow query. No resource.read from this grant. |
| sales-reader, board-member, access-admin | Deny for missing capability |
| denied-reader, inactive-reader | Deny for explicit deny or inactivity respectively |
| isolation-test finance-reader | Deny NileTech access. Abstain on its own empty dataset. |

The [Q1 reference](sales-report-q1-2026.md) supports the finance answer above. The [frozen isolation case](../../backend/fixtures/evaluation/sales-q1-2026.toml) requires abstention without NileTech citations. These are expected results. Prior [M7 evidence](../evidence/m7-functional/2026-11-26-closeout.md) remains historical. Keep evaluation prompts and parser samples out of the employee index. The repository declares 15 department examples, 13 parser corpus entries and three legal examples. Do not add them to the archive count.

## Before any rollout

1. Capture the live migration revision, database fingerprint, uploads, source IDs, active versions, index status, ownership and grants by tenant. Separate Drive, GitHub and local sources. Repeat allowed and denied questions and retain citation evidence privately.
2. Pause writes and workers for a consistent database and object snapshot. Record index versions and post-snapshot uploads. Keep backups outside Git. Avoid reference pack replacement, which can retire other uploads and remove a Drive source.
3. Restore into an isolated stack with sync and outbound delivery disabled. Restore database, objects and grants together, then rebuild the index from active versions. Compare fingerprints, document hashes, permission decisions, citation reopening and the Q1 control before resuming.
4. Block rollout on unexplained differences or stale or unauthorized results. Isolate the candidate index and retain the previous version until a disposable restore succeeds. Live checks, restore rehearsal and owner approvals remain open.
