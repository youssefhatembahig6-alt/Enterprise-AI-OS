# Invoice Sync Service — Release and Rollback Runbook

> **Synthetic demo document.** Fictional content written for the NileTech Solutions demo tenant of Enterprise AI OS (December 2026). It describes no real system, person or event.

**Service:** Invoice Sync Service (`invoice-sync`), service ID SVC-0412
**Owning team:** Platform Integrations team
**Version:** 2.1, effective 2026-11-01 (adds the migration lock check after incident INC-2026-1014)

## Release checks (all required before production)

1. CI is green on the release commit, including the ERP contract tests.
2. **Migration lock check:** every database migration has run on staging against a
   production-sized snapshot of `ledger-db` with `lock_timeout = 5s`, and none waited on a lock.
3. Canary: the release serves 10% of traffic for 30 minutes with no rollback trigger met.
4. The on-call Release Captain for the release window is named in `#inc-invoice-sync`.

Releases run Sunday to Thursday, 10:00–15:00 Cairo time. No releases on Fridays.

## Rollback trigger

Roll back `invoice-sync` when **either** condition holds during a release or in the
60 minutes after it:

- the **HTTP 5xx error rate exceeds 2% of requests for 5 consecutive minutes**, or
- the `sync-queue` backlog stays above **10,000 jobs for 10 minutes**.

Do not wait for a root cause before rolling back once a trigger is met.

## Who can authorize rollback

- During a release window, the **on-call Release Captain** authorizes and performs the
  rollback without further approval.
- Outside a release window, the **Engineering Manager, Platform Integrations**
  authorizes it (or the Head of Engineering if the manager cannot be reached in 15 minutes).

## Rollback procedure

1. Announce "rolling back invoice-sync" in `#inc-invoice-sync`.
2. Run `deploy rollback invoice-sync --to previous`. Target: complete within 15 minutes of the trigger.
3. Confirm the error rate is below 1% and the backlog is draining.
4. Open an incident review within 2 business days.
