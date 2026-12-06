# Incident Review INC-2026-1014 — Invoice Sync errors after release 3.8.0

> **Synthetic demo document.** Fictional content written for the NileTech Solutions demo tenant of Enterprise AI OS (December 2026). It describes no real system, person or event.

**Service:** Invoice Sync Service (`invoice-sync`), owned by the Platform Integrations team
**Date of incident:** 14 October 2026
**Severity:** 2
**Review held:** 16 October 2026

## Timeline (Cairo time)

- 10:05 — Release 3.8.0 starts its canary.
- 10:12 — 5xx error rate reaches 6.4%; requests time out while writing to `ledger-db`.
- 10:17 — The rollback trigger (5xx above 2% for 5 consecutive minutes) is met.
- 10:21 — The on-call Release Captain authorizes and starts the rollback to 3.7.4.
- 10:29 — Error rate back under 1%; the backlog drains by 10:40.

## Impact

1,240 invoices reached customer ERP systems up to 24 minutes late. No invoice was lost
or duplicated.

## Cause

Release 3.8.0 contained a migration that built a new index on the `invoices` table
without `CONCURRENTLY`. It held a write lock on the table for about 9 minutes, so sync
workers timed out. Staging had too few rows for the lock to be noticed.

## What went well

The rollback trigger fired as written and the Release Captain rolled back without
waiting for approval, as the runbook allows.

## Corrective actions

| Action | Owner | Due | Status |
|---|---|---|---|
| Add the **migration lock check** (production-sized snapshot, `lock_timeout = 5s`) to the release checks | Platform Integrations | 2026-11-01 | Done — runbook v2.1 |
| Page the Release Captain automatically when the 2% / 5-minute trigger is met | Platform Integrations | 2026-11-15 | Done |
