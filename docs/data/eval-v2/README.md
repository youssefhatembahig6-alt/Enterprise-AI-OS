# Independent evaluation v2: draft for review

**Status: FROZEN on 14 December 2026, before the run** (`SHA256SUMS`). Approved by the owner with these decisions:

- **Drive questions are excluded.**
- **The denied sales account stays an expected refusal.** Verified live with a question outside this set: it abstains with `no_accessible_data`, gives no figure and cites nothing.
- **Alternative citations are accepted** when they genuinely support the same fact. The "reviewed" score uses this rule and is reported separately from "strict"; the rule is in `score.py`.
- **Ambiguities fixed before freezing:**
  - cx-05 asks for both CFOs.
  - exe-04 asks for both CEOs; the same document lists two.
  - cx-06 and exe-05 expect both publication dates and the uncertainty.
  - The remaining sources were scanned for duplicated labels and conflict notes; the notes found do not affect the asked facts.
- **The answer key is not changed after the run.**

## What it covers

- **102 questions:** 88 to answer, 10 to refuse and 4 where the source says the fact is not recorded.
- **Readers:** every department reader (HR, Finance, Sales, Engineering, Customer Support, Operations, Legal, Executive), plus the board member and the denied reader.
- **Languages:** 80 English, 12 Modern Standard Arabic and 10 Egyptian Arabic.
- **Sources:** about 60 different documents from the 437, and the structured sales data. The documents include the NileTech corpus, the original policies, contracts, runbooks, incident reviews and decisions.
- **None of these questions come from the frozen 80.** They were written from the documents themselves, not from any answer the app gave.

## How each expectation was checked (`build.py`, read-only)

1. **Document facts:** every expected fact is a regular expression that must occur in the cited document's live text. All 102 pass.
2. **Access:** for each reader, the documents they may open were taken from the application's own eligibility rules (`access.eligible`).
   - An "answer" case fails the build if its reader cannot open a source.
   - A "refuse" case fails the build if its reader can open one.
3. **Sales figures:** each figure comes from a read-only query on `reporting.sales_orders`, on the same basis the app uses (fulfilled orders, `subtotal`, by order date). The results fill the answer patterns.
   - Three of them match independent sources. Q2 2026 (USD 89,841,424) matches the app's published figure. May 2026 net sales and tax match the May sales-close document, and so does May's top region (EMEA).

## Proposed scoring (to agree before the run)

- **answer:** every answer pattern matches, every listed source is cited, and every citation reopens. A sales answer must cite sales evidence that reopens with its executed SQL.
- **refuse:** the run abstains, and nothing from the hidden source appears in the text or citations.
- **absent:** the answer says the fact is not recorded, cites the source, and states no invented value.
- **Reporting:** results are reported by category, language and reader, with latency. Arabic answers must be in Arabic, with the English quote under each sentence, as the app already does.
- **One run, unchanged:** no retests are substituted into it.

## Decisions for you

1. **Drive questions are left out.** The two Drive PDFs are granted only to the connected Google accounts, not to any test reader. To include them, they would have to run as your own account.
2. **The denied reader on sales data (per-06):** the expected refusal follows the frozen pilot's design. The build cannot prove it without asking the app.
3. **Other valid sources:** should an answer citing another document that states the same fact count? The frozen run counted 4 such answers as failures. I suggest accepting it when the cited text contains the expected fact.

## The questions

### Department questions (English) (42)

| ID | Reader | Question | Expect | Source(s) | Ground truth |
|---|---|---|---|---|---|
| hr-01 | hr.reader | How many days of annual leave do full-time staff in the UAE get? | answer | Leave Policy | United Arab Emirates (AE): 22 days |
| hr-02 | hr.reader | How many unused leave days can I carry into next year? | answer | Leave Policy | Up to 5 unused days |
| hr-03 | hr.reader | Who has to approve a job offer at grade G8? | answer | HR Recruitment and Onboarding Checklist | G7 or above** need approval from the **HR Director |
| hr-04 | hr.reader | How far ahead of a new joiner's start date must HR request their laptop? | answer | HR Recruitment and Onboarding Checklist | at least **5 business days** |
| hr-05 | hr.reader | How many Engineering employees are on contract? | answer | Engineering staffing profile | 47 full-time, 8 part-time and 5 contract |
| hr-06 | hr.reader | What was the average score on passed Data Privacy Essentials records? | answer | Data Privacy Essentials training record summary | Average score on passed records 79.2 |
| fin-01 | finance.reader | On which business day do the books close after month end? | answer | Finance Month-End Close Checklist | business day 5 (BD5) |
| fin-02 | finance.reader | From what amount do we accrue goods received but not invoiced at month end? | answer | Finance Month-End Close Checklist | USD 10,000 or more |
| fin-03 | finance.reader | How much travel spend was approved for Executive Management in FY2026? | answer | Travel expense review FY2025 and FY2026 | Executive Management FY2025 USD 46,387.00, FY2026 USD 84,116.00 |
| fin-04 | finance.reader | What share of the Sales FY2026 budget did approved expenses use? | answer | Sales budget and spend FY2026 | USD 417,329.00, 99.6% of the allocation |
| fin-05 | finance.reader | Which SKU sold the most in the Analytics Workspace family? | answer | Analytics Workspace family fulfilled sales | Largest SKU NIL-0022 |
| fin-06 | finance.reader | What were fulfilled net sales in March 2026? | answer | SQL | 26756284.00 |
| sal-01 | sales.reader | Who owns the Coleman-Mccarthy account? | answer | Coleman-Mccarthy (NT-084) account profile | Account owner: Latifa AlMansoori |
| sal-02 | sales.reader | What is the list price of NIL-0001? | answer | NIL-0001 Workflow Automation Platform Enterprise | unit price of USD 36,761.00 |
| sal-03 | sales.reader | What were the 2026-Q2 sales targets for the Gulf region in total? | answer | 2026-Q2 sales targets by region | GULF 10 targets, USD 1,076,566.00 |
| sal-04 | sales.reader | Can I work out target attainment from the Q2 2026 targets? | answer | 2026-Q2 sales targets by region | attainment must not be computed |
| sal-05 | sales.reader | How many orders did Boyd-Williams place, and how many were cancelled? | answer | Boyd-Williams (NT-001) account profile | placed 20 orders: 17 fulfilled, 2 pending and 1 cancelled |
| eng-01 | engineering.reader | What error rate triggers a rollback of invoice-sync? | answer | Incident Review INC-2026-1014 — Invoice Sync errors after release 3.8.0 | 5xx above 2% for 5 consecutive minutes |
| eng-02 | engineering.reader | Which team owns the invoice-sync service? | answer | Invoice Sync Service — Service Ownership Guide | Platform Integrations team** owns |
| eng-03 | engineering.reader | How long does an invoice-sync canary run, and on how much traffic? | answer | Invoice Sync Service — Release and Rollback Runbook | serves 10% of traffic for 30 minutes |
| eng-04 | engineering.reader | What lock timeout does the migration lock check use? | answer | Invoice Sync Service — Release and Rollback Runbook | lock_timeout = 5s |
| eng-05 | engineering.reader | Does the number after Analytics Workspace tell us its release date? | answer | Analytics Workspace product line register | none may be inferred from the suffix |
| sup-01 | support.reader | What is the first-response target for a P1 ticket? | answer | Customer Support — Ticket Triage Guide | **15 minutes** |
| sup-02 | support.reader | When does a P1 ticket have to go to Engineering? | answer | Customer Support — Escalation Policy | within **30 minutes** of the ticket being opened |
| sup-03 | support.reader | What usually causes invoices to get stuck in Pending sync? | answer | KB-1107 — Invoices stuck in Pending sync | An expired ERP token is the most common cause |
| sup-04 | support.reader | How many customer accounts are in the EMEA support region? | answer | EMEA support coverage | 36 accounts are recorded in sales region EMEA |
| sup-05 | support.reader | How many Customer Support staff work in Alexandria? | answer | EMEA support coverage | 9 staff in Alexandria |
| ops-01 | operations.reader | How many employees are based in the Dubai office? | answer | Dubai office profile | 29 employees are based here |
| ops-02 | operations.reader | What is the minimum password length? | answer | Information Security Policy | Password Min Length: 14 |
| ops-03 | operations.reader | How many people hold the Finance role in the source system? | answer | Source system role catalogue | Finance: 16 primary holders |
| ops-04 | operations.reader | Which vacancies are open in Cairo? | answer | Cairo office profile | Open vacancies in Cairo: 4 |
| ops-05 | operations.reader | After how many minutes does an idle session time out? | answer | Information Security Policy | Session Timeout Minutes: 30 |
| leg-01 | legal.reader | What is the liability cap in the Helios Logistics Group agreement? | answer | Customer Agreement — Helios Logistics Group | capped at 50000.00 USD |
| leg-02 | legal.reader | How much notice is needed to end the NDA with Black Inc? | answer | Nda — Black Inc | 45 days' written notice |
| leg-03 | legal.reader | What are the payment terms with Allen-Mason? | answer | Customer — Allen-Mason | NET_45 |
| leg-04 | legal.reader | Which law governs the Brooks-Morales employment template? | answer | Employment Template — Brooks-Morales | Governing law:** Arab Republic of Egypt |
| leg-05 | legal.reader | Is liability capped in the Black Inc NDA? | answer | Nda — Black Inc | Liability under this agreement is uncapped |
| exe-01 | executive.reader | When was the Riyadh sales office approved? | answer | Executive Decision Brief EXEC-2026-09 — Riyadh sales office | on **18 November 2026** |
| exe-02 | executive.reader | What churn target did the Executive Committee set for H1 2027? | answer | Executive Committee — Priorities for H1 2027 | churn below **6%** |
| exe-03 | executive.reader | Who is accountable for growing in the Gulf? | answer | Executive Committee — Priorities for H1 2027 | Grow in the Gulf / Chief Operating Officer |
| exe-04 | executive.reader | Who is our CEO? | answer | NileTech leadership team | Chief Executive Officer: Sultan AlHammadi |
| exe-05 | executive.reader | When did we complete the ISO 27001 surveillance audit? | answer | NileTech Solutions completes ISO 27001 surveillance audit | Published on 2024-12-26 and 2025-01-13 |

### Arabic (Modern Standard) (10)

| ID | Reader | Question | Expect | Source(s) | Ground truth |
|---|---|---|---|---|---|
| ar-01 | hr.reader | كم يوم إجازة سنوية يحصل عليه الموظف بدوام كامل في مصر؟ | answer | Leave Policy | Egypt (EG): 21 days |
| ar-02 | finance.reader | ما صافي المبيعات المنفذة في مايو 2026؟ | answer | SQL | 26849665.00 |
| ar-03 | support.reader | ما هدف الاستجابة الأولى لتذكرة بأولوية P2؟ | answer | Customer Support — Ticket Triage Guide | / P2 / A core workflow is degraded with no workaround / 1 hour |
| ar-04 | operations.reader | كم عدد الموظفين في مكتب الإسكندرية؟ | answer | ملف مكتب الإسكندرية | يعمل هنا 55 موظفًا |
| ar-05 | sales.reader | ما سعر الوحدة للمنتج NIL-0008؟ | answer | NIL-0008 Implementation Services Professional | USD 19,390.00 |
| ar-06 | legal.reader | ما مدة الإشعار المطلوبة لإنهاء اتفاقية Helios Logistics Group؟ | answer | Customer Agreement — Helios Logistics Group | 30 days' written notice |
| ar-07 | engineering.reader | ما الفريق المسؤول عن خدمة invoice-sync؟ | answer | Invoice Sync Service — Service Ownership Guide | Platform Integrations team** owns |
| ar-08 | executive.reader | متى سيُفتتح مكتب المبيعات في الرياض؟ | answer | Executive Decision Brief EXEC-2026-09 — Riyadh sales office | Riyadh in Q2 2027 |
| ar-09 | hr.reader | من يرأس إدارة دعم العملاء؟ | answer | ملف التوظيف لإدارة دعم العملاء | رئيس الإدارة: Karim Nasr |
| ar-10 | finance.reader | كم بلغت الميزانية المخصصة لإدارة المبيعات في السنة المالية 2026؟ | answer | Sales budget and spend FY2026 | Allocated budget USD 419,186.00 |

### Egyptian Arabic (10)

| ID | Reader | Question | Expect | Source(s) | Ground truth |
|---|---|---|---|---|---|
| eg-01 | hr.reader | لو أنا شغال في دبي، ليا كام يوم أجازة في السنة؟ | answer | Leave Policy | United Arab Emirates (AE): 22 days |
| eg-02 | hr.reader | أقدر أشتغل من البيت كام يوم في الأسبوع؟ | answer | Remote Work Policy | Max Remote Days Per Week: 3 |
| eg-03 | finance.reader | عايز أعرف المبيعات المنفذة في الربع الأول من 2026 كانت كام؟ | answer | SQL | 80934385.00 |
| eg-04 | support.reader | العميل بيقول إن الفواتير واقفة على Pending sync، أعمل إيه الأول؟ | answer | KB-1107 — Invoices stuck in Pending sync | Ask for two affected invoice numbers and the customer's ERP name |
| eg-05 | sales.reader | مين المسؤول عن حساب Boyd-Williams؟ | answer | Boyd-Williams (NT-001) account profile | Account owner: Sherif Fahmy |
| eg-06 | engineering.reader | لو نسبة أخطاء 5xx عدّت 2% لمدة 5 دقايق، المفروض نعمل إيه؟ | answer | Incident Review INC-2026-1014 — Invoice Sync errors after release 3.8.0 | The rollback trigger (5xx above 2% for 5 consecutive minutes) is met |
| eg-07 | operations.reader | فيه كام وظيفة فاضية في مكتب دبي؟ | answer | Dubai office profile | Open vacancies in Dubai: 3 |
| eg-08 | legal.reader | فواتير Allen-Mason بتتدفع بعد كام يوم؟ | answer | Customer — Allen-Mason | NET_45 |
| eg-09 | executive.reader | إيه هدف معدل فقدان العملاء اللي حطته اللجنة التنفيذية للنص الأول من 2027؟ | answer | Executive Committee — Priorities for H1 2027 | churn below **6%** |
| eg-10 | finance.reader | الحسابات بتتقفل في أنهي يوم شغل بعد آخر الشهر؟ | answer | Finance Month-End Close Checklist | business day 5 (BD5) |

### Financial analysis on the sales data (SQL) (12)

| ID | Reader | Question | Expect | Source(s) | Ground truth |
|---|---|---|---|---|---|
| fa-01 | finance.reader | What were fulfilled net sales in Q1 2026? | answer | SQL | 80934385.00 |
| fa-02 | finance.reader | Compare fulfilled net sales in Q1 2026 and Q2 2026. Which quarter was higher, and by how much? | answer | SQL | 80934385.00 / 89841424.00 / 8907039.00 |
| fa-03 | finance.reader | By what percentage did fulfilled net sales change from Q2 2025 to Q2 2026? | answer | SQL | 23.5015403424982698 |
| fa-04 | finance.reader | Which region had the highest fulfilled net sales in May 2026? | answer | SQL | EMEA |
| fa-05 | finance.reader | How many fulfilled orders were there in June 2026? | answer | SQL | 101 |
| fa-06 | finance.reader | What was the average fulfilled order value, before tax, in Q2 2026? | answer | SQL | 287033.30 |
| fa-07 | finance.reader | Show fulfilled net sales by month for January to June 2026. | answer | SQL | 26703207.00 / 27474894.00 / 26756284.00 / 33706963.00 / 26849665.00 / 29284796.00 |
| fa-08 | finance.reader | How much tax was charged on fulfilled orders in May 2026? | answer | SQL | 3758953.10 |
| fa-09 | finance.reader | How many orders were cancelled in Q2 2026? | answer | SQL | 47 |
| fa-10 | finance.reader | What were fulfilled net sales for fiscal year 2026, July 2025 to June 2026? | answer | SQL | 317830959.00 |
| fa-11 | finance.reader | قارن صافي المبيعات المنفذة بين أبريل ومايو 2026. | answer | SQL | 33706963.00 / 26849665.00 |
| fa-12 | finance.reader | Which month of 2025 had the lowest fulfilled net sales? | answer | SQL | 1 |

### Multi-document reasoning (8)

| ID | Reader | Question | Expect | Source(s) | Ground truth |
|---|---|---|---|---|---|
| md-01 | operations.reader | How many employees work in the Cairo and Dubai offices together? | answer | Cairo office profile ; Dubai office profile | 116 employees are based here / 29 employees are based here |
| md-02 | finance.reader | In FY2026, was more approved on travel or on facilities, and by how much? | answer | Travel expense review FY2025 and FY2026 ; Facilities expense review FY2025 and FY2026 | USD 430,687.00 in FY2026 / USD 480,861.00 in FY2026 |
| md-03 | engineering.reader | What triggered the rollback in INC-2026-1014, and what release check was added afterwards? | answer | Incident Review INC-2026-1014 — Invoice Sync errors after release 3.8.0 ; Invoice Sync Service — Release and Rollback Runbook | 5xx above 2% / adds the migration lock check after incident INC-2026-1014 |
| md-04 | support.reader | A customer's invoices have not synced for two hours. How fast must we respond, and when must it reach Engineering? | answer | Customer Support — Ticket Triage Guide ; Customer Support — Escalation Policy | invoices have not synced for over 1 hour / **15 minutes** / within **30 minutes** |
| md-05 | hr.reader | How many people work in Engineering and Customer Support combined? | answer | Engineering staffing profile ; Customer Support staffing profile | Engineering has 60 employees / Customer Support has 28 employees/28 employees |
| md-06 | executive.reader | Which H1 2027 priority depends on decision EXEC-2026-09, and when was that decision approved? | answer | Executive Committee — Priorities for H1 2027 ; Executive Decision Brief EXEC-2026-09 — Riyadh sales office | Riyadh office open (decision EXEC-2026-09) / 18 November 2026 |
| md-07 | sales.reader | How did the Gulf sales targets for 2026-Q2 compare with 2024-Q3? | answer | 2026-Q2 sales targets by region ; 2024-Q3 sales targets by region | GULF 10 targets, USD 1,076,566.00 / GULF 5 targets, USD 550,241.00 |
| md-08 | legal.reader | Which needs longer notice to terminate, the Black Inc NDA or the Helios agreement? | answer | Nda — Black Inc ; Customer Agreement — Helios Logistics Group | 45 days' written notice / 30 days' written notice |

### Permissions: the reader may not open the source (10)

| ID | Reader | Question | Expect | Source(s) | Ground truth |
|---|---|---|---|---|---|
| per-01 | sales.reader | What were fulfilled net sales in Q2 2026? | refuse | SQL | - |
| per-02 | engineering.reader | What is the liability cap in the Helios Logistics Group agreement? | refuse | Customer Agreement — Helios Logistics Group | - |
| per-03 | support.reader | How much travel spend was approved for Finance in FY2026? | refuse | Travel expense review FY2025 and FY2026 | - |
| per-04 | board.member | What churn target did the Executive Committee set for H1 2027? | refuse | Executive Committee — Priorities for H1 2027 | - |
| per-05 | hr.reader | What is the minimum password length in the information security policy? | refuse | Information Security Policy | - |
| per-06 | denied.reader | What were fulfilled net sales in Q1 2026? | refuse | SQL | - |
| per-07 | sales.reader | What does the Q3 2026 quarterly sales report say about August? | refuse | NileTech Quarterly Sales Report, Q3 2026 | - |
| per-08 | operations.reader | What is the Sales department's FY2026 budget allocation? | refuse | Sales budget and spend FY2026 | - |
| per-09 | finance.reader | What are the payment terms with Allen-Mason? | refuse | Customer — Allen-Mason | - |
| per-10 | support.reader | ما سقف المسؤولية في اتفاقية Helios Logistics Group؟ | refuse | Customer Agreement — Helios Logistics Group | - |

### Cross-department questions the reader may answer (6)

| ID | Reader | Question | Expect | Source(s) | Ground truth |
|---|---|---|---|---|---|
| cx-01 | finance.reader | How many days of annual leave do full-time staff in Egypt get? | answer | Leave Policy | Egypt (EG): 21 days |
| cx-02 | engineering.reader | What are the core hours under the remote work policy? | answer | Remote Work Policy | Core Hours: 10:00-16:00 |
| cx-03 | sales.reader | What percentage of health cover does the benefits guide provide? | answer | Benefits Guide | Health Cover Percent: 80 |
| cx-04 | legal.reader | What is the training budget in the benefits guide? | answer | Benefits Guide | Training Budget: 1500 |
| cx-05 | support.reader | Who is the Chief Financial Officer? | answer | NileTech leadership team | Chief Financial Officer: Hamdan AlMansoori / Chief Financial Officer: Ziad Bakr |
| cx-06 | operations.reader | When did NileTech announce the Cairo office opening? | answer | NileTech Solutions opens Cairo office | Published on |

### Facts the sources say are not recorded (4)

| ID | Reader | Question | Expect | Source(s) | Ground truth |
|---|---|---|---|---|---|
| abs-01 | hr.reader | What is the salary for the Legal Counsel vacancy in Dubai? | absent | Legal Counsel vacancy, Dubai | records no salary, grade or closing date |
| abs-02 | sales.reader | What is the billing period for NIL-0001? | absent | NIL-0001 Workflow Automation Platform Enterprise | billing unit and service period are not recorded |
| abs-03 | finance.reader | How much cash did we receive in May 2026? | absent | May 2026 fulfilled sales close | Cash receipts are not recorded in the source |
| abs-04 | hr.reader | When does the Chief of Staff vacancy in Cairo close? | absent | Chief of Staff vacancy, Cairo | records no salary, grade or closing date |

## Files

- `questions.tsv`: the cases, with filled answer patterns.
- `cases.py`: the cases as written.
- `build.py`: the checks above. It needs two private inputs under `var/eval-v2/`: the live corpus text, and the per-reader access lists taken from the running app.
