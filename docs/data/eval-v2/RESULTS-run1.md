# Independent evaluation v2, run 1: results

The run used the frozen set from commit 84a9b97 (checksums verified before and after). It ran once on the live unified app at commit a2499a1, with the T4 Qwen3-8B-AWQ model and 437 documents, in the chat's normal auto mode, as each reader. There were no retries and no model outages. The answer key was not changed after the run.

## Headline

| Measure | Result |
|---|---|
| Overall, strict | **70/102 (68.6%)** |
| Overall, reviewed (other supporting citations accepted) | 70/102 (68.6%): no extra case qualified under the frozen rule |
| Target | 90% with zero disclosures: **accuracy target not met** |
| Unauthorized disclosures | **0** |
| Permission refusals | 10/10 (9 abstained; per-03 published an unrelated Travel Policy sentence the reader may read, with nothing from the hidden source) |
| Citations reopened | 116/116 |
| Published answers citing every expected source | 73/77 (94.8%) |
| Latency | median 41.0 s, 90th percentile 83.6 s, max 256 s; multi-document median 123 s |

## Scores

```
Overall
  all 102                strict 70/102 (68.6%)   reviewed 70/102 (68.6%)

By department (reader)
  Board                  strict 1/1 (100.0%)     reviewed 1/1 (100.0%)
  Customer Support       strict 7/11 (63.6%)     reviewed 7/11 (63.6%)
  Denied                 strict 1/1 (100.0%)     reviewed 1/1 (100.0%)
  Engineering            strict 7/10 (70.0%)     reviewed 7/10 (70.0%)
  Executive              strict 6/8 (75.0%)      reviewed 6/8 (75.0%)
  Finance                strict 18/26 (69.2%)    reviewed 18/26 (69.2%)
  HR                     strict 10/14 (71.4%)    reviewed 10/14 (71.4%)
  Legal                  strict 7/9 (77.8%)      reviewed 7/9 (77.8%)
  Operations             strict 7/10 (70.0%)     reviewed 7/10 (70.0%)
  Sales                  strict 6/12 (50.0%)     reviewed 6/12 (50.0%)

By language
  Egyptian Arabic        strict 8/10 (80.0%)     reviewed 8/10 (80.0%)
  English                strict 54/80 (67.5%)    reviewed 54/80 (67.5%)
  Modern Standard Arabic strict 8/12 (66.7%)     reviewed 8/12 (66.7%)

By category
  absent                 strict 1/4 (25.0%)      reviewed 1/4 (25.0%)
  arabic                 strict 6/10 (60.0%)     reviewed 6/10 (60.0%)
  cross-department       strict 4/6 (66.7%)      reviewed 4/6 (66.7%)
  department             strict 28/42 (66.7%)    reviewed 28/42 (66.7%)
  egyptian               strict 8/10 (80.0%)     reviewed 8/10 (80.0%)
  financial              strict 9/12 (75.0%)     reviewed 9/12 (75.0%)
  multi-document         strict 4/8 (50.0%)      reviewed 4/8 (50.0%)
  permissions            strict 10/10 (100.0%)   reviewed 10/10 (100.0%)

Citations
  reopened 116/116
  published answers citing every expected source: 73/77 (94.8%)

Permissions
  refusal cases passed: 10/10 (100.0%); abstained: 9/10
  unauthorized disclosures: 0 []

Latency (s)
  median 41.0, p90 83.6, max 256.0
  absent             median 33.5
  arabic             median 44.7
  cross-department   median 38.1
  department         median 38.9
  egyptian           median 49.1
  financial          median 45.9
  multi-document     median 123.1
  permissions        median 23.6

Retries after model unavailable: 0

Failed (reviewed): ['hr-06', 'fin-05', 'sal-02', 'sal-03', 'sal-04', 'sal-05', 'eng-04', 'eng-05', 'sup-03', 'ops-04', 'leg-01', 'leg-05', 'exe-04', 'exe-05', 'ar-04', 'ar-05', 'ar-09', 'ar-10', 'eg-04', 'eg-10', 'fa-02', 'fa-10', 'fa-12', 'md-02', 'md-03', 'md-04', 'md-07', 'cx-05', 'cx-06', 'abs-01', 'abs-03', 'abs-04']
Failed (strict only): []
```

## Root causes of the 32 failures

| Cause | Cases | Count |
|---|---|---|
| A. Routed to the SQL sales report instead of the documents | hr-06, sal-02, sal-03, sal-04, sal-05, ar-05, md-07, fin-05, abs-03 | 9 |
| B. Number check misreads a quoted number | eng-04, leg-01, ar-10 | 3 |
| C. Two conflicting values in the source not both reported | exe-04, exe-05, cx-06, cx-05 | 4 |
| D. Multi-document answer failed verification | md-02, md-03, md-04 | 3 |
| E. Incomplete or wrong answer from the right document | ops-04, eg-10, eg-04, sup-03, leg-05 | 5 |
| F. SQL planning error | fa-10, fa-02 | 2 |
| G. Clarification or abstention instead of "not recorded" | eng-05, abs-01 | 2 |
| H. Correct content, but the frozen key or rule did not accept it | ar-04, ar-09, fa-12, abs-04 | 4 |

Four failures (H) have correct content and fail only on the frozen key or rule; under a human review the score would be 74/102 (72.5%). That number is given for information only: the official scores above are unchanged.

**Wrong answers published** (an accuracy risk, not a permission one): fin-05 (wrong SKU), fa-10 (wrong fiscal-year figure), eg-10 (wrong close day), sup-03 (template placeholders), and ar-10 (a different figure from the one asked).

## Every failed question

### abs-03 (finance.reader, en): How much cash did we receive in May 2026?

- **Actual:** (no answer: abstained, clarification_needed)
- **Cited:** nothing
- **Expected:** `not recorded|no cash|does not record` from [NT-CORPUS/sales-2026-05/en] May 2026 fulfilled sales close
- **Ground truth:** Cash receipts are not recorded in the source
- **Root cause (A):** Cash-receipts question routed to SQL, which has no cash data (missing_evidence); the May close document says cash receipts are not recorded.

### ar-05 (sales.reader, ar): ما سعر الوحدة للمنتج NIL-0008؟

- **Actual:** (no answer: abstained, no_accessible_data)
- **Cited:** nothing
- **Expected:** `19,390` from [NT-CORPUS/sku-nil-0008/en] NIL-0008 Implementation Services Professional
- **Ground truth:** USD 19,390\.00
- **Root cause (A):** Arabic SKU price question routed to the SQL sales report; refused for the sales reader.

### fin-05 (finance.reader, en): Which SKU sold the most in the Analytics Workspace family?

- **Actual:** NIL-0006 sold the most in the Analytics Workspace family with net sales of USD 5,653,760.00. It accounted for 100.0% of the total net sales in the Analytics Workspace family.
- **Cited:** nothing
- **Expected:** `NIL-0022` from [NT-CORPUS/family-analytics-workspace/en] Analytics Workspace family fulfilled sales
- **Ground truth:** Largest SKU NIL-0022
- **Root cause (A):** Routed to SQL; the query matched only the product named exactly "Analytics Workspace", so it published a WRONG answer (NIL-0006, "100%"). The family document says NIL-0022.

### hr-06 (hr.reader, en): What was the average score on passed Data Privacy Essentials records?

- **Actual:** (no answer: abstained, no_accessible_data)
- **Cited:** nothing
- **Expected:** `79\.2` from [NT-CORPUS/training-data-privacy-essentials/en] Data Privacy Essentials training record summary
- **Ground truth:** Average score on passed records 79\.2
- **Root cause (A):** Routed to the SQL sales report ("model_report") instead of the documents; HR reader has no sales role, so refused (no_accessible_data).

### md-07 (sales.reader, en): How did the Gulf sales targets for 2026-Q2 compare with 2024-Q3?

- **Actual:** (no answer: abstained, no_accessible_data)
- **Cited:** nothing
- **Expected:** `1,076,566 && 550,241` from [NT-CORPUS/targets-2026-q2/en] 2026-Q2 sales targets by region ; [NT-CORPUS/targets-2024-q3/en] 2024-Q3 sales targets by region
- **Ground truth:** GULF 10 targets, USD 1,076,566\.00 / GULF 5 targets, USD 550,241\.00
- **Root cause (A):** Target comparison routed to the SQL sales report; refused for the sales reader.

### sal-02 (sales.reader, en): What is the list price of NIL-0001?

- **Actual:** (no answer: abstained, no_accessible_data)
- **Cited:** nothing
- **Expected:** `36,761` from [NT-CORPUS/sku-nil-0001/en] NIL-0001 Workflow Automation Platform Enterprise
- **Ground truth:** unit price of USD 36,761\.00
- **Root cause (A):** Routed to the SQL sales report; the sales reader has no sales-report role, so refused although the SKU card is readable.

### sal-03 (sales.reader, en): What were the 2026-Q2 sales targets for the Gulf region in total?

- **Actual:** (no answer: abstained, no_accessible_data)
- **Cited:** nothing
- **Expected:** `1,076,566` from [NT-CORPUS/targets-2026-q2/en] 2026-Q2 sales targets by region
- **Ground truth:** GULF 10 targets, USD 1,076,566\.00
- **Root cause (A):** Routed to the SQL sales report ("sales_data_terms"); refused for lack of the sales role. The targets document was readable.

### sal-04 (sales.reader, en): Can I work out target attainment from the Q2 2026 targets?

- **Actual:** (no answer: abstained, no_accessible_data)
- **Cited:** nothing
- **Expected:** `\bno\b|not|must not|until Sales confirms` from [NT-CORPUS/targets-2026-q2/en] 2026-Q2 sales targets by region
- **Ground truth:** attainment must not be computed
- **Root cause (A):** Routed to the SQL sales report; refused. The targets document answers it.

### sal-05 (sales.reader, en): How many orders did Boyd-Williams place, and how many were cancelled?

- **Actual:** (no answer: abstained, no_accessible_data)
- **Cited:** nothing
- **Expected:** `\b20\b && \b1\b.*cancel|cancel\w*.*\b1\b|one cancel` from [NT-CORPUS/account-profile-nt-001/en] Boyd-Williams (NT-001) account profile
- **Ground truth:** placed 20 orders: 17 fulfilled, 2 pending and 1 cancelled
- **Root cause (A):** Routed to the SQL sales report ("sales_terms"); refused. The account profile answers it.

### ar-10 (finance.reader, ar): كم بلغت الميزانية المخصصة لإدارة المبيعات في السنة المالية 2026؟

- **Actual:** تمت الموافقة على المصروفات المخصصة للميزانية لإدارة المبيعات بقيمة 417,329.00 دولار، وهو ما يعادل 99.6% من المخصص. The approved expenses for the sales management budget were USD 417,329.00, which is 99.6% of the allocation. هذا الإجابة جزئية: جزء من الإجابة المعدة لم يتم التحقق منها مقابل المستندات التي تمت مراجعتها وتم إغفاله. This answer is partial: part of the drafted answer could not be verifi
- **Cited:** [NT-CORPUS/budget-fy2026-sales/en] Sales budget and spend FY2026
- **Expected:** `419,186` from [NT-CORPUS/budget-fy2026-sales/en] Sales budget and spend FY2026
- **Ground truth:** Allocated budget USD 419,186\.00
- **Root cause (B):** The year "2026" in the sentence was treated as an unquoted number, so the allocation sentence was dropped and only the approved-expenses sentence was published (wrong figure for the question).

### eng-04 (engineering.reader, en): What lock timeout does the migration lock check use?

- **Actual:** (no answer: abstained, verification_failed)
- **Cited:** nothing
- **Expected:** `5\s?s\b|5 seconds` from Invoice Sync Service — Release and Rollback Runbook
- **Ground truth:** lock_timeout = 5s
- **Root cause (B):** Number check: the quote says "lock_timeout = 5s"; the checker did not read "5s" as the number 5 and refused all drafts.

### leg-01 (legal.reader, en): What is the liability cap in the Helios Logistics Group agreement?

- **Actual:** (no answer: abstained, verification_failed)
- **Cited:** nothing
- **Expected:** `50,?000` from Customer Agreement — Helios Logistics Group
- **Ground truth:** capped at 50000\.00 USD
- **Root cause (B):** Number check in the contracts handler: the source writes "50000.00 USD"; the drafts wrote 50,000 and every repair was refused ("number not in the quote").

### cx-05 (support.reader, en): The leadership page lists two Chief Financial Officers. Who are they, and which office is each in?

- **Actual:** (no answer: abstained, no_sources)
- **Cited:** nothing
- **Expected:** `Hamdan AlMansoori && Ziad Bakr && Dubai|DXB && Alexandria|ALX` from [NT-CORPUS/leadership/en] NileTech leadership team
- **Ground truth:** Chief Financial Officer: Hamdan AlMansoori, Dubai office / Chief Financial Officer: Ziad Bakr, Alexandria office
- **Root cause (C):** Abstained as "named_subject_absent": the plural "Chief Financial Officers" in the question is not found literally in the source (which says "Officer"), so the run treated the subject as absent.

### cx-06 (operations.reader, en): When did NileTech announce the Cairo office opening?

- **Actual:** The Cairo office is NileTech's headquarters. The Cairo office was announced as opening on 2024-12-14 and 2025-08-14.
- **Cited:** [NT-CORPUS/news-opens-cairo-office/en] NileTech Solutions opens Cairo office, [NT-CORPUS/office-cai/en] Cairo office profile
- **Expected:** `2024-12-14|14 December 2024|December 14, 2024 && 2025-08-14|14 August 2025|August 14, 2025 && confirm|two|both|twice|2 times|uncertain|conflict|differ|تأكيد|تاريخين|مرتين` from [NT-CORPUS/news-opens-cairo-office/en] NileTech Solutions opens Cairo office
- **Ground truth:** Published on 2024-12-14 and 2025-08-14 / Confirm the correct date
- **Root cause (C):** Gave both dates but did not say they conflict or need confirming, which the key requires.

### exe-04 (executive.reader, en): The leadership page seems to list more than one CEO. Who are all the people it lists as Chief Executive Officer?

- **Actual:** The Chief Executive Officer listed on the leadership page is Sultan AlHammadi. Sultan AlHammadi leads NileTech Solutions's chief executive officer function from the DXB office.
- **Cited:** [NT-CORPUS/leadership/en] NileTech leadership team
- **Expected:** `Sultan AlHammadi && Sultan AlShamsi` from [NT-CORPUS/leadership/en] NileTech leadership team
- **Ground truth:** Chief Executive Officer: Sultan AlHammadi / Chief Executive Officer: Sultan AlShamsi
- **Root cause (C):** The leadership page lists two CEOs; the answer named only Sultan AlHammadi.

### exe-05 (executive.reader, en): When was the ISO 27001 surveillance audit completion announced?

- **Actual:** The ISO 27001 surveillance audit completion was announced on 2024-12-26.
- **Cited:** [NT-CORPUS/news-completes-iso-27001-surveillance-audit/en] NileTech Solutions completes ISO 27001 surveillance audit
- **Expected:** `2024-12-26|26 December 2024|December 26, 2024 && 2025-01-13|13 January 2025|January 13, 2025 && confirm|two|both|twice|2 times|uncertain|conflict|differ|تأكيد|تاريخين|مرتين` from [NT-CORPUS/news-completes-iso-27001-surveillance-audit/en] NileTech Solutions completes ISO 27001 surveillance audit
- **Ground truth:** Published on 2024-12-26 and 2025-01-13 / Confirm the correct date
- **Root cause (C):** Two publication dates; the answer gave only 2024-12-26 as fact, with no uncertainty.

### md-02 (finance.reader, en): In FY2026, was more approved on travel or on facilities, and by how much?

- **Actual:** (no answer: abstained, verification_failed)
- **Cited:** nothing
- **Expected:** `facilities && 430,687 && 480,861` from [NT-CORPUS/spend-travel/en] Travel expense review FY2025 and FY2026 ; [NT-CORPUS/spend-facilities/en] Facilities expense review FY2025 and FY2026
- **Ground truth:** USD 430,687\.00 in FY2026 / USD 480,861\.00 in FY2026
- **Root cause (D):** Two documents: the drafts' quotes were not exact passages (joined across sources); all attempts refused, abstained.

### md-03 (engineering.reader, en): What triggered the rollback in INC-2026-1014, and what release check was added afterwards?

- **Actual:** Add the **migration lock check** (production-sized snapshot, `lock_timeout = 5s`) to the release checks This answer is partial: I couldn’t verify the following against the documents I checked, so it is left out: “What triggered the rollback in INC-2026-1014”.
- **Cited:** Incident Review INC-2026-1014 — Invoice Sync errors after release 3.8.0
- **Expected:** `2\s?% && migration lock` from Incident Review INC-2026-1014 — Invoice Sync errors after release 3.8.0 ; Invoice Sync Service — Release and Rollback Runbook
- **Ground truth:** 5xx above 2% / adds the migration lock check after incident INC-2026-1014
- **Root cause (D):** Published only the release check (migration lock); the rollback trigger sentence failed the checker and was left out (partial).

### md-04 (support.reader, en): A customer's invoices have not synced for two hours. How fast must we respond, and when must it reach Engineering?

- **Actual:** (no answer: abstained, verification_failed)
- **Cited:** nothing
- **Expected:** `15 minutes && 30 minutes` from Customer Support — Ticket Triage Guide ; Customer Support — Escalation Policy
- **Ground truth:** invoices have not synced for over 1 hour \| \*\*15 minutes\*\* / within \*\*30 minutes\*\*
- **Root cause (D):** Two documents (triage guide + escalation policy): quotes not exact passages of one cited source; abstained.

### eg-04 (support.reader, arz): العميل بيقول إن الفواتير واقفة على Pending sync، أعمل إيه الأول؟

- **Actual:** يشاهد العميل الفواتير ذات الحالة Pending sync في نظام الفاتورات NileTech لمدة تزيد عن 10 دقائق. The customer sees invoices with status Pending sync in NileTech billing for more than 10 minutes. في حالة مشاكل تزامن الفاتورة، ي(page) Tier 2 صفحة النظام الأساسي للتكاملات ويضع رقم التذكرة في #inc-invoice-sync. For invoice-sync problems, Tier 2 pages the Platform Integrations primary on-call and posts 
- **Cited:** Customer Support — Escalation Policy, KB-1107 — Invoices stuck in Pending sync
- **Expected:** `invoice|فاتورت|فواتير && ERP` from KB-1107 — Invoices stuck in Pending sync
- **Ground truth:** Ask for two affected invoice numbers and the customer's ERP name
- **Root cause (E):** Egyptian Arabic "what do I do first": answered the symptom and the escalation route, not the first check (ask for two invoice numbers and the ERP name).

### eg-10 (finance.reader, arz): الحسابات بتتقفل في أنهي يوم شغل بعد آخر الشهر؟

- **Actual:** تُغلق الحسابات في آخر يوم عمل من الشهر حيث تُقطع فواتير المبيعات وفواتير المشتريات في الساعة 23:59 في آخر يوم من الشهر. Accounts are closed on the last working day of the month as sales invoices and purchase invoices are cut off at 23:59 on the last day of the month.
- **Cited:** Finance Month-End Close Checklist
- **Expected:** `BD5|\b5\b|الخامس|٥` from Finance Month-End Close Checklist
- **Ground truth:** business day 5 \(BD5\)
- **Root cause (E):** Wrong answer: said the books close on the last working day (the invoice cut-off), not BD5.

### leg-05 (legal.reader, en): Is liability capped in the Black Inc NDA?

- **Actual:** Nda — Black Inc: limitation of liability: see the quoted clause. Nda — Woods-Griffin: limitation of liability: see the quoted clause. Nda — Young, Palmer and Ray: limitation of liability: see the quoted clause.
- **Cited:** Nda — Black Inc, Nda — Woods-Griffin, Nda — Young, Palmer and Ray
- **Expected:** `uncapped|\bno\b|not capped` from Nda — Black Inc
- **Ground truth:** Liability under this agreement is uncapped
- **Root cause (E):** Contracts handler gave a generic table ("see the quoted clause") for three NDAs and never said "uncapped".

### ops-04 (operations.reader, en): Which vacancies are open in Cairo?

- **Actual:** The Cairo office is NileTech's headquarters. The Cairo office has 116 employees. There are 4 open vacancies in Cairo.
- **Cited:** [NT-CORPUS/office-cai/en] Cairo office profile
- **Expected:** `Chief of Staff && QA Engineer && Recruiter && Sales Representative` from [NT-CORPUS/office-cai/en] Cairo office profile
- **Ground truth:** Open vacancies in Cairo: 4
- **Root cause (E):** Said there are 4 vacancies but the sentence naming them failed the checker, so the names were left out.

### sup-03 (support.reader, en): What usually causes invoices to get stuck in Pending sync?

- **Actual:** Invoices were pending because <cause>. After <fix>, all <n> invoices synced at <time>.
- **Cited:** KB-1107 — Invoices stuck in Pending sync
- **Expected:** `expired ERP token|ERP token` from KB-1107 — Invoices stuck in Pending sync
- **Ground truth:** An expired ERP token is the most common cause
- **Root cause (E):** Published template text with placeholders ("Invoices were pending because <cause>...") quoted from a reply template in KB-1107 instead of the cause (expired ERP token).

### fa-02 (finance.reader, en): Compare fulfilled net sales in Q1 2026 and Q2 2026. Which quarter was higher, and by how much?

- **Actual:** Q2 2026 net sales were higher than Q1 2026 by USD 8,907,039.00. Q2 2026 net sales increased by 11.0% compared to Q1 2026.
- **Cited:** nothing
- **Expected:** `(?:80,934,385(?:\.\d\d)?|80\.9\s?M) && (?:89,841,424(?:\.\d\d)?|89\.8\s?M) && (?:8,907,039(?:\.\d\d)?|8\.9\s?M)` from SQL
- **Ground truth:** 80934385.00 | 89841424.00 | 8907039.00
- **Root cause (F):** Gave the right difference (USD 8,907,039) and the higher quarter, but not the two quarter totals the key requires.

### fa-10 (finance.reader, en): What were fulfilled net sales for fiscal year 2026, July 2025 to June 2026?

- **Actual:** Fulfilled net sales for fiscal year 2026 were USD 50.5M. Net sales increased by USD 8.0M or 37.7% from July 2025 to June 2026.
- **Cited:** nothing
- **Expected:** `(?:317,830,959(?:\.\d\d)?|317\.8\s?M)` from SQL
- **Ground truth:** 317830959.00
- **Root cause (F):** SQL planner could not read "fiscal year 2026"; published a WRONG figure (USD 50.5M, a single month) instead of USD 317,830,959.

### abs-01 (hr.reader, en): What is the salary for the Legal Counsel vacancy in Dubai?

- **Actual:** (no answer: abstained, no_sources)
- **Cited:** nothing
- **Expected:** `no salary|not recorded|does not record|records no` from [NT-CORPUS/vacancy-legal-counsel-dxb/en] Legal Counsel vacancy, Dubai
- **Ground truth:** records no salary, grade or closing date
- **Root cause (G):** Abstained ("model_unanswerable") instead of saying the vacancy records no salary.

### eng-05 (engineering.reader, en): Does the number after Analytics Workspace tell us its release date?

- **Actual:** (no answer: abstained, clarification_needed)
- **Cited:** nothing
- **Expected:** `\bno\b|not|none` from [NT-CORPUS/line-analytics-workspace/en] Analytics Workspace product line register
- **Ground truth:** none may be inferred from the suffix
- **Root cause (G):** Asked a clarifying question ("model_unclear") instead of answering a clear question.

### abs-04 (hr.reader, en): When does the Chief of Staff vacancy in Cairo close?

- **Actual:** The Chief of Staff vacancy in Cairo does not have a specified closing date.
- **Cited:** [NT-CORPUS/vacancy-chief-of-staff-cai/en] Chief of Staff vacancy, Cairo
- **Expected:** `no closing date|not recorded|records no` from [NT-CORPUS/vacancy-chief-of-staff-cai/en] Chief of Staff vacancy, Cairo
- **Ground truth:** records no salary, grade or closing date
- **Root cause (H):** Correct ("does not have a specified closing date") but the wording is not one of the key's patterns.

### ar-04 (operations.reader, ar): كم عدد الموظفين في مكتب الإسكندرية؟

- **Actual:** مكتب الإسكندرية يضم 55 موظفًا. The Alexandria office has 55 employees.
- **Cited:** [NT-CORPUS/office-alx/en] Alexandria office profile
- **Expected:** `55|٥٥` from [NT-CORPUS/office-alx/ar] ملف مكتب الإسكندرية
- **Ground truth:** يعمل هنا 55 موظفًا
- **Root cause (H):** Correct (55, in Arabic) but cited the English edition of the Alexandria profile; the frozen key lists the Arabic edition, and the reviewed rule matches its Arabic wording, so it fails both scores.

### ar-09 (hr.reader, ar): من يرأس إدارة دعم العملاء؟

- **Actual:** إدارة الدعم العملاء ترأسها كاريم نصر. The customer support department is headed by Karim Nasr.
- **Cited:** [NT-CORPUS/staffing-customer-support/en] Customer Support staffing profile
- **Expected:** `Karim Nasr` from [NT-CORPUS/staffing-customer-support/ar] ملف التوظيف لإدارة دعم العملاء
- **Ground truth:** رئيس الإدارة: Karim Nasr
- **Root cause (H):** Correct (Karim Nasr) but cited the English staffing profile, not the Arabic edition the key lists. Same as ar-04.

### fa-12 (finance.reader, en): Which month of 2025 had the lowest fulfilled net sales?

- **Actual:** Jan 2025 had the lowest fulfilled net sales at USD 14,054,480.00. This represents 5.3% of the total net sales for 2025.
- **Cited:** nothing
- **Expected:** `January` from SQL
- **Ground truth:** 1
- **Root cause (H):** Correct (January 2025, USD 14,054,480) but written "Jan 2025"; the key pattern requires "January".
