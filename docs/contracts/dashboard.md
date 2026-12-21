# Sales dashboard contract

Prepared 20 December 2026. The **Dashboard** page ("Sales overview"), its API, and the chat questions asked from it. Schema: [openapi.json](../openapi.json). It reads the same dataset under the same rules as the verified sales reports ([reports.md](reports.md), ADR [0201](../adr/0201-restricted-report-sql.md), [0202](../adr/0202-report-authorization-and-row-scope.md)); there is no second copy of the data and no new permission. Migrations 0040 and 0041 support separate summary sharing (see "Published summaries").

## Where each figure comes from

Source of every row: the tenant's sales dataset through the `reporting.*` views, which hold the imported company dataset plus the approved uploads **the caller may read**. An order number exists once: an upload that repeats an order the dataset already holds is refused when it is loaded, so no order is counted twice. Permission for every row: `dataset.query` on the report profile's dataset resource, evaluated on the server for each request.

Orders counted ("eligible"): status in the profile's `included_statuses` (NileTech: Fulfilled), `order_date` inside the period, one currency.

| Widget | Formula | When it cannot be shown |
| --- | --- | --- |
| Net sales | `sum(subtotal)` of eligible orders, before tax | — (a covered period without orders is 0.00) |
| Fulfilled orders | `count(*)` of eligible orders | — |
| Avg. order value | net sales ÷ orders, rounded half up to cents | no orders: not defined |
| Active customers | different `customer_id` of eligible orders, without the placeholder that stands for unnamed customers in uploads | some orders unnamed: "Known customers", with "Named on x of y orders"; none named: the **Tax** total takes its place |
| Daily net sales | net sales per `order_date`, beside the same day number of the comparison period; 7-day steps for long periods | a covered day without orders is 0.00; a day the shorter month does not have is empty, not zero |
| Sales by region | net sales per recorded order `region`, ranked; selecting one filters the page | no region recorded: net sales by calendar week (or month); some unrecorded: a "Region not recorded" row, included in the totals |
| Top products | order lines grouped by product name, as in the verified reports: `sum(quantity)`, `sum(line_total)` | lines missing on any order, or not adding up to the subtotals: the highest sales days, with the reason |
| Data insight | fixed rules over the figures above: the region with the largest change, else the top product's share, else the highest sales day | It compares sizes and never states a cause |

**Periods.** Default: the latest calendar month the caller's data covers in full. A range that is partly covered is reported for its covered days and labelled partial. At most 366 days.

**Comparison.** A whole calendar month is compared with the whole month before it (28–31 days, and the page names both); any other range with the same number of days immediately before it. No comparison when the data does not cover that period in full. No percentage when the earlier amount is zero: the reason is shown.

**A region needs every order to record one.** When any order of the chosen period has no region (uploaded files do not record it), a view filtered to one region is `region_unavailable`: those orders may belong to it, so its figure would be too low. When only the comparison period has such orders, the view is shown without a comparison and says why. A question about one region is refused for the same reason.

**Currency.** One currency per view. Others are offered as a selector; amounts are never converted or added. Amounts are exact decimal strings from the database to the browser, which formats them and never sums them.

**Labels.** "Updated" is when the figures were read. "Data to" is the last covered day. The page never says "live".

## API

All routes are `GET`, need `Authorization: Bearer <session token>`, take identity from the session, and answer with `Cache-Control: no-store`. Filters: `start` and `end` (both or neither), `region`, `currency`.

| Route | Returns |
| --- | --- |
| `/api/v1/dashboard/sales` | Scope, coverage, source, filter options, figures, series, breakdown, top rows, insight |
| `/api/v1/dashboard/sales/details?kind=products\|days&sort=&order=&page=&page_size=` | One sorted page of the table. `sort` is an allowlist; `page_size` is at most 50 |
| `/api/v1/dashboard/sales/evidence` | The figures of the view, definitions, reconciliation checks, the fixed queries that ran with their values, and the dataset fingerprint |
| `/api/v1/dashboard/sales/export.csv` | The view as UTF-8 CSV with its period, comparison, region, currency, source, coverage and read time. Cells starting with `= + - @`, a tab or a return are neutralised. `partial=true` marks the exported days as part of a longer period that was asked for. It names no order and no customer |

| Status | Code | Meaning |
| --- | --- | --- |
| 403 | `dashboard_restricted` | No current `dataset.query`. Also when the tenant has no sales data, so the answer does not say which |
| 403 | `capability_disabled` | The reporting pack is off for the tenant |
| 422 | `invalid_filter` | Dates, region, currency or sort not accepted |
| 503 | `reports_unavailable`, `dashboard_unavailable` | Reporting is not configured, or the read failed or changed half way; safe to retry |

`status` in a 200: `ready`, `empty` (covered, no orders), `period_unavailable`, `region_unavailable`, `no_data`.

## How a request is answered

1. Authorize `dataset.query` and read the caller's coverage. Each decision is audited as `dashboard.authorize`.
2. Run the fixed queries of `app/reporting/dashboard.py` as the restricted reporting role, in one `REPEATABLE READ, READ ONLY` transaction with the same tenant binding, row security and timeouts as a report. Every value is a bound parameter and every sort comes from an allowlist. No model writes or runs a dashboard query.
3. Check that days and regions (and products, when shown) add up to the totals. A view that does not reconcile is not served.
4. Authorize again and compare the data fingerprint. Access lost meanwhile is a refusal; changed data is a retry.

Nothing is cached on the server. The browser keeps the view in memory only, cancels a request when a filter changes, ignores late answers, and clears the figures on sign-out, account change or a refusal.

## Questions about a view

`POST /api/v1/chat` accepts `dashboard: {start, end, region?, currency, compare}`. These are **filters only**: no amount is accepted from the client. The server:

1. validates the filters, saves them with the run, and returns them in the run's first event, so the page shows what the answer was limited to;
2. adds the period and region to a question that names none (a month named without a year is the month on the page), then plans it as any sales question; the saved chat keeps the words that were typed;
3. authorizes again, and holds **every** plan, from the model or from the rules, to the view: its currency and region are always applied, and a plan for other days, another region, other order statuses or invoices is refused with the reason. It is never answered for the whole company instead;
4. computes and verifies the answer again from the database.

With no model, the rules plan questions about sales, orders, products, regions or days, and refuse anything else. It cannot be combined with `sources: "drive"` or consultant mode.

In the app, "Investigate with AI" opens a new chat with an editable question; nothing is sent until the employee sends it. The view is shown as chips that can be removed, belongs to that chat only, and leaves any other unsent question as it was. Opening the saved chat later brings the view back.

## Connector menu

The composer's **+** menu chooses the sources of the next question. It sends no request of its own.

| Mode | Choice | Sent with the question |
| --- | --- | --- |
| Normal | one of Company data or Google Drive; switching Drive off returns to Company data | `sources: "drive"` or nothing |
| Consultant | any of the sources the person may use | `consultant.sources`; with none selected the question is not sent |
| Dashboard view | the sales data, fixed; the note says how to leave the view | `dashboard` |

A source that needs attention shows its real state and, where the person can act, a link to the Connectors page. The menu never connects, disconnects, pauses or grants anything, and web search still asks for approval of its exact query.

## Follow-up to #115

For dashboard windows shorter than 28 days, common questions such as “What were net sales?” can use the existing verified rules before asking the model for a plan. A complete plan still goes through view limits, authorization and verification. Other wording and incomplete rule plans keep the existing model path. This optimization only removes planning calls. Translation and narrative generation can still require the gateway.

A question that requires product lines checks line coverage before joining products. The dashboard and the question share the same per-order reconciliation query. If lines are absent or totals disagree, the question explains the missing product detail in English or Arabic and suggests sales by day. This check runs only for authorized dashboard investigations. Normal access refusals are unchanged.

The language control in Sales overview and the connector picker switches those surfaces between English and Arabic. The default follows the browser language. The browser stores the display preference under `niletech.sales.language`. It contains no account or sales data. Filter keys, currency, product names, submitted questions, query evidence and the CSV contract retain their original values. Unrecognized service text falls back to English. Other workspace pages retain their existing language.

## Account dashboards

The single Dashboard entry opens `GET /api/v1/dashboard/views`. The authenticated,
private, no-store response contains only available reports, their periods, measures,
rows and source labels. The sales flag separately enables the existing Sales overview.
An empty catalog is a valid result. Department affects the starting tab. It never
grants access. Changing accounts, tenant or policy epoch resets the workspace.
Switching tabs or reports fetches the catalog again. The timestamp is the read
time. Each report displays its own effective date or period.

| View | Measures | Required access and coverage |
| --- | --- | --- |
| Executive | Up to 12 complete months of fulfilled net sales by currency, month-over-month percentage change, fulfilled and pending counts | The Sales dataset grant and reporting pack. A zero or absent previous value gives no percentage. |
| Executive | Committee priorities, owners and targets, expansion budget, planned roles, milestones and risks | Current readable committee and decision documents independently. These are plans. |
| Sales | Actual sales via the existing overview or regional targets by quarter | Actuals require dataset access. Readable target summaries only unlock targets. Assignment counts and totals must reconcile. No attainment ratio without a comparable accounting basis. |
| Finance | Face value of paid, open and overdue invoices for fulfilled orders, by currency. Outstanding equals open plus overdue | Same reporting grant. Uses invoice snapshot date even if later orders were uploaded. No cash receipt dates, partial payment assumptions or recognized revenue. Net sales remain on Sales. |
| HR | Headcount by employment type, present, remote and leave days, requests by start year, approved annual and sick days and pending counts | Current readable staffing profiles, attendance and leave summaries independently. Only aggregates across visible profiles. |
| Operations | Employees and open vacancies per office. Monthly order counts by status and fulfilled divided by total orders by order date | Operations department plus readable office profiles for staffing. Order metrics independently require reporting access. No inventory source. |
| Engineering | SKUs, catalog generations and Enterprise SKUs per product line; the October 2026 invoice sync incident (severity, late invoices, longest delay, timeline) | Current readable product line registers and the incident review. Generations are catalog labels, not releases. |
| Customer Support | Accounts per sales region, by country (UAE, Egypt), and how many are recorded in a country outside their region | Current readable regional support summaries. A summary whose countries do not add up to its accounts is left out. |
| Legal | Agreements and templates by type, with how many have uncapped liability, a notice period of 30 days or less, and payment terms of 60 days or more | Current readable agreements, so country-limited ones count only for accounts in that country. Counts only: no counterparty or document name in the table. Flags can overlap. |
| Administration | Accounts per department: total, active, inactive | `identity.admin`, counted only in the departments it covers (all of them for an unscoped administrator). The same accounts the admin pages list; no document or sales access. |

The SQL uses the existing restricted reporting views in a read-only snapshot,
with dataset access checked again before publishing. The document pack uses
current searchable uploads, existing document policy including dependent dataset
grants and a second read before publication. The reviewed canonical SHA-256 digests
in `backend/app/reporting/approved_editions.py` select known source formats. No
raw document text is bundled. Review the source, department, dates, extraction
rules and totals before registering a replacement digest for the same logical
key. Unknown editions are omitted. The reports use the original wording for
source titles and committee text. Controls support English and Arabic.

The additional reports are read-only. CSV export and scoped AI investigations
remain on Sales overview only.

### Published summaries

Administration alone grants no document or sales access. The owner can approve
a numeric summary for one named account. A live share recomputes on every read.
A one-time snapshot remains fixed. Both use the existing source account access.

The visible dashboard refreshes every 60 seconds, on returning to the tab, and
on manual refresh. A request after revocation omits the share. Already rendered
figures remain visible until the next refresh. A failed catalog read clears the
page. A report selector distinguishes direct, live shared and dated reports,
including when the period and currency are identical.

Apply migration 0041 before the API update. It preserves all previous snapshots.
To convert an approved source, recipient and topic, review the live preview
and apply it once. The new grant replaces that recipient's snapshot for the
same topic. No periodic owner command is needed. A downgrade deletes live grants
and retains remaining snapshots.

```bash
python -m app.cli publish-dashboard --tenant <tenant-id> --source <user-id> --recipient <user-id> --topic sales --live          # preview live access
python -m app.cli publish-dashboard --tenant <tenant-id> --source <user-id> --recipient <user-id> --topic sales --live --apply  # enable live access
python -m app.cli publish-dashboard --tenant <tenant-id> --source <user-id> --recipient <user-id> --topic sales --apply  # publish
python -m app.cli publish-dashboard --tenant <tenant-id> --recipient <user-id> --topic sales --revoke
```

It needs `MIGRATION_DATABASE_URL` (owner role), plus `DATABASE_URL` and `REPORT_DATABASE_URL`.

| Topic | Report | Recipient's department |
| --- | --- | --- |
| `executive` | Business performance | executive-management, finance |
| `sales` | Business performance, shown as Monthly sales | sales |
| `operations` | Order fulfillment | operations |
| `targets` | Regional targets | sales |
| `offices` | Office staffing | operations |
| `engineering` | Product portfolio | engineering |
| `support` | Account coverage | customer-support |
| `legal` | Agreement review | legal |
| `hr` | Workforce, Attendance, Leave requests | hr |


- **Access checks** use the authenticated tenant, current active source and recipient,
  department scope, recipient capability, country and clearance. Legal sharing requires
  matching countries. A direct or group denial in either Finance or Sales blocks
  ledger sharing. Other topics check their source department. Disabled packs,
  missing required data, self-sharing and unsupported topics do not produce reports.
- **Live grants** store no figures. The recipient row binds the source and target
  departments, countries and clearances, and the ledger dataset ID where applicable.
  Each read rechecks grants, pack, dataset and upload coverage or reviewed document
  access. Unrelated uploads and policy changes do not expire the grant. Changing
  a bound attribute hides it until the original scope returns or a new grant is issued.
  New document editions still require digest review. No contract titles, customer
  records or evidence links are shared. Live sharing grants no Sales API, export or
  chat access. The catalog marks these reports with `shared_live`.
- **One-time snapshots** retain their original 30-day and policy-epoch limits.
  Use them only for fixed reports. No snapshot becomes ongoing access automatically.
- **Audit and revocation** use the owner database login in `details.operator` and a
  separate source UUID for publication. A shared database login cannot identify a
  human operator. The read-only application has recipient-specific row security.
  Revocation deletes the approval. API clients cannot choose the source or recipient.
