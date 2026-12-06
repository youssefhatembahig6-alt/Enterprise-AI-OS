# Customer Support — Escalation Policy

> **Synthetic demo document.** Fictional content written for the NileTech Solutions demo tenant of Enterprise AI OS (December 2026). It describes no real system, person or event.

**Owner:** Head of Customer Support
**Version:** 2.0, effective 2026-10-01

## Tiers

- **Tier 1** — triage, known issues, how-to answers.
- **Tier 2** — product specialists; reproduce defects and collect logs.
- **Engineering on-call** — reached only through Tier 2, using the owning team's escalation route.

## When to escalate

| Priority | Tier 1 → Tier 2 | Tier 2 → Engineering |
|---|---|---|
| P1 | immediately | within **30 minutes** of the ticket being opened |
| P2 | after 2 hours without a fix | after 8 business hours |
| P3 | after 2 business days | only with a confirmed defect |

For `invoice-sync` problems, Tier 2 pages the Platform Integrations primary on-call and
posts the ticket ID in `#inc-invoice-sync`.

## Management escalation

- The Support Duty Manager is informed of every P1 within 15 minutes.
- A service credit request above **USD 5,000** needs approval from the Head of Customer Support.
- A customer who asks for an executive contact is routed to their Customer Success Manager.
