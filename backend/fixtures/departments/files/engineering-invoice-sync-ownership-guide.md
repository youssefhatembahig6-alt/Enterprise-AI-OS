# Invoice Sync Service — Service Ownership Guide

> **Synthetic demo document.** Fictional content written for the NileTech Solutions demo tenant of Enterprise AI OS (December 2026). It describes no real system, person or event.

**Service:** Invoice Sync Service (`invoice-sync`), service ID SVC-0412
**Owning team:** Platform Integrations team, Engineering department
**Document owner:** Engineering Manager, Platform Integrations
**Version:** 1.3, reviewed 2026-11-01

## What the service does

Invoice Sync copies approved customer invoices from the NileTech billing system into the
customers' ERP systems every 2 minutes and reports each invoice's sync status back to
billing. Customer Support and Finance read that status; neither team operates the service.

## Owning team

The **Platform Integrations team** owns `invoice-sync` end to end: code, releases,
on-call, capacity and its runbooks. No other team may deploy it. Changes from other
teams arrive as merge requests reviewed by a Platform Integrations engineer.

## Dependencies

| Dependency | Owner | What breaks without it |
|---|---|---|
| `ledger-db` (PostgreSQL 16) | Platform Data team | No invoice can be read or marked synced |
| `sync-queue` (Redis stream) | Platform Integrations | Jobs stop being scheduled; the backlog grows |
| ERP Export API | Systems Integration team | Invoices for that customer stay "Pending sync" |
| Notification service | Platform Core team | Customers get no "invoice delivered" email |

## Escalation route

1. **Primary on-call** for the PagerDuty rotation `invoice-sync-primary` (acknowledge within 5 minutes).
2. If the page is not acknowledged within **15 minutes**, it escalates to the **secondary on-call** (`invoice-sync-secondary`).
3. If neither responds within **30 minutes**, or the incident is Severity 1, the **Engineering Manager, Platform Integrations** is paged.
4. Severity 1 incidents lasting more than 1 hour are escalated to the **Head of Engineering**.

Incident chat: `#inc-invoice-sync`. Customer Support raises incidents through the
Support escalation policy, which routes them to step 1 of this route.
