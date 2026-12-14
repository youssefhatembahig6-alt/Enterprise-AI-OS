# Q3 2026 sales figures: where each one comes from

Checked on 14 December 2026 against the live database (schema 0028), the two stored files and the scripts that made them. Neither source was changed.

## The two figures

| | Separate report | Sales register (SQL) |
| --- | --- | --- |
| Document | *NileTech Quarterly Sales Report, Q3 2026* (`NileTech_Sales_Report_Q3_2026.pdf`) | *NileTech-sales-orders-Q3-2026* (`NileTech-sales-orders-Q3-2026.pdf`), loaded into `sales_orders` |
| Stored bytes, SHA-256 | `a4e117f9…f413a6` | `e197a857…c27c1c` |
| Made by | `test-docs/make_q3_2026_sales.py`, 6 Dec 2026 06:18 (SHA-256 `cb1418f2…56f79`) | `test-docs/make_sales_orders_q3_q4_2026.py`, 6 Dec 2026 08:10 (SHA-256 `2afa6d85…bc996`) |
| How the figures were made | Typed into the script as fixed numbers: 12 month-by-region amounts and three order counts (71, 66, 83) | 392 orders drawn at random from the pack's product prices, 14% tax, about 79% fulfilled |
| Orders | 220 | 392 rows: 336 fulfilled, 29 cancelled, 27 pending |
| Amount | "Total revenue" USD 119,354,905 | Fulfilled net USD 94,086,051.00; fulfilled gross USD 107,258,098.14; all-status net USD 111,638,232.00; all-status gross USD 127,267,584.48 |
| Time range | July to September 2026 | 1 July to 30 September 2026 (stated period; the import's coverage is verified) |
| Tax | Not stated | Net excludes the 14% tax; gross includes it |
| Status filter | Not stated | Each status recorded per order |
| Access | Confidential, Sales, `sales-team` group only. **No current account can read it** (the only group member, sales.reader, has internal clearance) | Finance dataset grant (`dataset.query`) |

Both files in the application are byte-identical to the files in `Grad/test-docs`. Their figures were never derived from each other. The report's comparison figures (Q3 2025 USD 95.00M, Q2 2026 USD 129.68M) come from the pack's `monthly_revenue` table, which sums **all statuses including tax** (Q2 2026: USD 129,680,671.50 over 399 orders, 47 cancelled and 39 pending). The report's own Q3 headline does not use that basis either: the same basis gives USD 127.27M for Q3.

**Conclusion.** No definition, filter, tax treatment or period reconciles the two figures. They are two unrelated made-up test documents created two hours apart for upload testing. The difference is not a business finding.

## What the application says (live, 14 December, T4 Qwen3-8B)

| Question (finance.reader, normal chat) | Answer | Basis |
| --- | --- | --- |
| What were fulfilled net sales in Q3 2026? | USD 94,086,051.00 | Register, fulfilled, before tax |
| What was total revenue in Q3 2026? | USD 94,086,051.00, called "total revenue" | Same figure; the answer did not say it covers fulfilled orders only (fixed in `5d70ac7`, below) |
| What were gross sales including tax in Q3 2026, all statuses? | USD 127.3M | Register, all statuses, tax included |
| How much cash did we actually collect in Q3 2026? | Refused: "Dated payment records … are missing. An invoice status cannot establish when cash arrived" | Correct. No Q3 order has an invoice, and invoices carry no payment date |

**Fix `5d70ac7`.** When a question says *revenue* (English or Arabic) and the answer gives net sales of fulfilled orders, a fixed sentence now follows the figures: revenue here means net sales before tax of fulfilled orders in the sales register, pending and cancelled orders are left out, and it is not cash received. Other status filters and measures are unchanged.

The four terms are now kept apart this way:
- **Reported revenue:** only what a document states, quoted and cited from that document.
- **Fulfilled net sales:** the register's default.
- **Gross sales:** tax included, on request.
- **Cash collections:** refused, because no dated payment records exist.

## Decision for the owner

Recommended: keep both files unchanged, and treat the register as the record for Q3 order figures. Mark the separate report as a made-up test document, either in its title or by withdrawing it from search, so it is never read as a Finance-approved revenue figure. If the report should stay searchable, also decide who may read it, since no account can at present. The application needs no further change for either choice.
