# KB-1107 — Invoices stuck in "Pending sync"

> **Synthetic demo document.** Fictional content written for the NileTech Solutions demo tenant of Enterprise AI OS (December 2026). It describes no real system, person or event.

**Product area:** `invoice-sync`
**Audience:** Customer Support Tier 1 and Tier 2
**Last reviewed:** 2026-11-20

## Symptom

The customer sees invoices with status **Pending sync** in NileTech billing for more
than 10 minutes. Normally an approved invoice syncs within 2 minutes.

## Checks

1. Ask for two affected invoice numbers and the customer's ERP name.
2. In the admin console, open **Integrations → ERP connection** and check that the
   connection shows *Authorized*. An expired ERP token is the most common cause; the
   customer's ERP administrator must re-authorize it.
3. Check the status page for an open `invoice-sync` incident. If there is one, link the
   ticket to it and do not troubleshoot further.
4. If only one invoice is stuck, check that its currency is enabled in the customer's ERP.

## When to escalate

If **more than 50 invoices** for one customer stay in Pending sync for **over 30 minutes**,
set the ticket to P2 (P1 if no invoice has synced for over 1 hour) and escalate to Tier 2
under the Escalation Policy.

## Resolution note template

"Invoices were pending because <cause>. After <fix>, all <n> invoices synced at <time>."
