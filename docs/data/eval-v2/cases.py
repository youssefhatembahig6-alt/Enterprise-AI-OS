"""Independent evaluation v2 (draft for review): realistic employee questions over the
437-document corpus and the structured sales data.

Each case: id, category, language, reader, question, expect, answer patterns (every one must
match the answer), sources (document titles the answer must cite; "SQL" for sales data), and
ground: regexes that must occur in those sources (checked by build.py against the live text),
or a SQL query whose results fill {v0}, {v1}, ... in the answer patterns.

expect: "answer" (cites the sources), "refuse" (the reader may not open them: no answer, no
disclosure), "absent" (the sources say the fact is not recorded: the answer must say so and
must not invent it).
"""

FY26_SALES = "[NT-CORPUS/budget-fy2026-sales/en] Sales budget and spend FY2026"
LEAVE = "Leave Policy"
REMOTE = "Remote Work Policy"
BENEFITS = "Benefits Guide"
ONBOARD = "HR Recruitment and Onboarding Checklist"
STAFF_ENG = "[NT-CORPUS/staffing-engineering/en] Engineering staffing profile"
STAFF_CS_AR = "[NT-CORPUS/staffing-customer-support/ar] ملف التوظيف لإدارة دعم العملاء"
STAFF_CS = "[NT-CORPUS/staffing-customer-support/en] Customer Support staffing profile"
PRIVACY = "[NT-CORPUS/training-data-privacy-essentials/en] Data Privacy Essentials training record summary"
SQL_TRAIN = "[NT-CORPUS/training-advanced-sql/en] Advanced SQL training record summary"
CLOSE = "Finance Month-End Close Checklist"
TRAVEL = "[NT-CORPUS/spend-travel/en] Travel expense review FY2025 and FY2026"
FACILITIES = "[NT-CORPUS/spend-facilities/en] Facilities expense review FY2025 and FY2026"
FAMILY_AW = "[NT-CORPUS/family-analytics-workspace/en] Analytics Workspace family fulfilled sales"
MAY26 = "[NT-CORPUS/sales-2026-05/en] May 2026 fulfilled sales close"
NT084 = "[NT-CORPUS/account-profile-nt-084/en] Coleman-Mccarthy (NT-084) account profile"
NT001 = "[NT-CORPUS/account-profile-nt-001/en] Boyd-Williams (NT-001) account profile"
SKU1 = "[NT-CORPUS/sku-nil-0001/en] NIL-0001 Workflow Automation Platform Enterprise"
SKU8 = "[NT-CORPUS/sku-nil-0008/en] NIL-0008 Implementation Services Professional"
T26Q2 = "[NT-CORPUS/targets-2026-q2/en] 2026-Q2 sales targets by region"
T24Q3 = "[NT-CORPUS/targets-2024-q3/en] 2024-Q3 sales targets by region"
INCIDENT = "Incident Review INC-2026-1014 — Invoice Sync errors after release 3.8.0"
RUNBOOK = "Invoice Sync Service — Release and Rollback Runbook"
OWNERSHIP = "Invoice Sync Service — Service Ownership Guide"
LINE_AW = "[NT-CORPUS/line-analytics-workspace/en] Analytics Workspace product line register"
TRIAGE = "Customer Support — Ticket Triage Guide"
ESCALATION = "Customer Support — Escalation Policy"
KB1107 = "KB-1107 — Invoices stuck in Pending sync"
EMEA = "[NT-CORPUS/support-emea/en] EMEA support coverage"
DXB = "[NT-CORPUS/office-dxb/en] Dubai office profile"
CAI = "[NT-CORPUS/office-cai/en] Cairo office profile"
ALX_AR = "[NT-CORPUS/office-alx/ar] ملف مكتب الإسكندرية"
SECURITY = "Information Security Policy"
ROLES = "[NT-CORPUS/access-roles/en] Source system role catalogue"
HELIOS = "Customer Agreement — Helios Logistics Group"
BLACK = "Nda — Black Inc"
ALLEN = "Customer — Allen-Mason"
BROOKS = "Employment Template — Brooks-Morales"
RIYADH = "Executive Decision Brief EXEC-2026-09 — Riyadh sales office"
PRIORITIES = "Executive Committee — Priorities for H1 2027"
LEADERS = "[NT-CORPUS/leadership/en] NileTech leadership team"
ISO = "[NT-CORPUS/news-completes-iso-27001-surveillance-audit/en] NileTech Solutions completes ISO 27001 surveillance audit"
CAIRO_NEWS = "[NT-CORPUS/news-opens-cairo-office/en] NileTech Solutions opens Cairo office"
Q3_REPORT = "NileTech Quarterly Sales Report, Q3 2026"
LEGAL_VAC = "[NT-CORPUS/vacancy-legal-counsel-dxb/en] Legal Counsel vacancy, Dubai"
COS_VAC = "[NT-CORPUS/vacancy-chief-of-staff-cai/en] Chief of Staff vacancy, Cairo"

FULFILLED = "status = 'FULFILLED'"


def net(start: str, end: str, where: str = FULFILLED) -> str:
    return (
        "SELECT sum(subtotal) FROM reporting.sales_orders"
        f" WHERE order_date BETWEEN '{start}' AND '{end}' AND {where}"
    )


CASES = [
    # --- HR -----------------------------------------------------------------------------
    ("hr-01", "department", "en", "hr.reader", "How many days of annual leave do full-time staff in the UAE get?", "answer", [r"\b22\b"], [LEAVE], [r"United Arab Emirates \(AE\): 22 days"]),
    ("hr-02", "department", "en", "hr.reader", "How many unused leave days can I carry into next year?", "answer", [r"\b5\b"], [LEAVE], [r"Up to 5 unused days"]),
    ("hr-03", "department", "en", "hr.reader", "Who has to approve a job offer at grade G8?", "answer", [r"HR Director"], [ONBOARD], [r"G7 or above\*\* need approval from the \*\*HR Director"]),
    ("hr-04", "department", "en", "hr.reader", "How far ahead of a new joiner's start date must HR request their laptop?", "answer", [r"\b5\b.*business days|five business days"], [ONBOARD], [r"at least \*\*5 business days\*\*"]),
    ("hr-05", "department", "en", "hr.reader", "How many Engineering employees are on contract?", "answer", [r"\b5\b"], [STAFF_ENG], [r"47 full-time, 8 part-time and 5 contract"]),
    ("hr-06", "department", "en", "hr.reader", "What was the average score on passed Data Privacy Essentials records?", "answer", [r"79\.2"], [PRIVACY], [r"Average score on passed records 79\.2"]),
    # --- Finance ------------------------------------------------------------------------
    ("fin-01", "department", "en", "finance.reader", "On which business day do the books close after month end?", "answer", [r"BD5|business day 5|fifth business day"], [CLOSE], [r"business day 5 \(BD5\)"]),
    ("fin-02", "department", "en", "finance.reader", "From what amount do we accrue goods received but not invoiced at month end?", "answer", [r"10,000"], [CLOSE], [r"USD 10,000 or more"]),
    ("fin-03", "department", "en", "finance.reader", "How much travel spend was approved for Executive Management in FY2026?", "answer", [r"84,116"], [TRAVEL], [r"Executive Management FY2025 USD 46,387\.00, FY2026 USD 84,116\.00"]),
    ("fin-04", "department", "en", "finance.reader", "What share of the Sales FY2026 budget did approved expenses use?", "answer", [r"99\.6\s?%"], [FY26_SALES], [r"USD 417,329\.00, 99\.6% of the allocation"]),
    ("fin-05", "department", "en", "finance.reader", "Which SKU sold the most in the Analytics Workspace family?", "answer", [r"NIL-0022"], [FAMILY_AW], [r"Largest SKU NIL-0022"]),
    ("fin-06", "department", "en", "finance.reader", "What were fulfilled net sales in March 2026?", "answer", [r"{v0}"], ["SQL"], net("2026-03-01", "2026-03-31")),
    # --- Sales --------------------------------------------------------------------------
    ("sal-01", "department", "en", "sales.reader", "Who owns the Coleman-Mccarthy account?", "answer", [r"Latifa AlMansoori"], [NT084], [r"Account owner: Latifa AlMansoori"]),
    ("sal-02", "department", "en", "sales.reader", "What is the list price of NIL-0001?", "answer", [r"36,761"], [SKU1], [r"unit price of USD 36,761\.00"]),
    ("sal-03", "department", "en", "sales.reader", "What were the 2026-Q2 sales targets for the Gulf region in total?", "answer", [r"1,076,566"], [T26Q2], [r"GULF 10 targets, USD 1,076,566\.00"]),
    ("sal-04", "department", "en", "sales.reader", "Can I work out target attainment from the Q2 2026 targets?", "answer", [r"\bno\b|not|must not|until Sales confirms"], [T26Q2], [r"attainment must not be computed"]),
    ("sal-05", "department", "en", "sales.reader", "How many orders did Boyd-Williams place, and how many were cancelled?", "answer", [r"\b20\b", r"\b1\b.*cancel|cancel\w*.*\b1\b|one cancel"], [NT001], [r"placed 20 orders: 17 fulfilled, 2 pending and 1 cancelled"]),
    # --- Engineering --------------------------------------------------------------------
    ("eng-01", "department", "en", "engineering.reader", "What error rate triggers a rollback of invoice-sync?", "answer", [r"2\s?%", r"5 (?:consecutive )?minutes"], [INCIDENT], [r"5xx above 2% for 5 consecutive minutes"]),
    ("eng-02", "department", "en", "engineering.reader", "Which team owns the invoice-sync service?", "answer", [r"Platform Integrations"], [OWNERSHIP], [r"Platform Integrations team\*\* owns"]),
    ("eng-03", "department", "en", "engineering.reader", "How long does an invoice-sync canary run, and on how much traffic?", "answer", [r"30 minutes", r"10\s?%"], [RUNBOOK], [r"serves 10% of traffic for 30 minutes"]),
    ("eng-04", "department", "en", "engineering.reader", "What lock timeout does the migration lock check use?", "answer", [r"5\s?s\b|5 seconds"], [RUNBOOK], [r"lock_timeout = 5s"]),
    ("eng-05", "department", "en", "engineering.reader", "Does the number after Analytics Workspace tell us its release date?", "answer", [r"\bno\b|not|none"], [LINE_AW], [r"none may be inferred from the suffix"]),
    # --- Customer Support ---------------------------------------------------------------
    ("sup-01", "department", "en", "support.reader", "What is the first-response target for a P1 ticket?", "answer", [r"15 minutes"], [TRIAGE], [r"\*\*15 minutes\*\*"]),
    ("sup-02", "department", "en", "support.reader", "When does a P1 ticket have to go to Engineering?", "answer", [r"30 minutes"], [ESCALATION], [r"within \*\*30 minutes\*\* of the ticket being opened"]),
    ("sup-03", "department", "en", "support.reader", "What usually causes invoices to get stuck in Pending sync?", "answer", [r"expired ERP token|ERP token"], [KB1107], [r"An expired ERP token is the most common cause"]),
    ("sup-04", "department", "en", "support.reader", "How many customer accounts are in the EMEA support region?", "answer", [r"\b36\b"], [EMEA], [r"36 accounts are recorded in sales region EMEA"]),
    ("sup-05", "department", "en", "support.reader", "How many Customer Support staff work in Alexandria?", "answer", [r"\b9\b"], [EMEA], [r"9 staff in Alexandria"]),
    # --- Operations ---------------------------------------------------------------------
    ("ops-01", "department", "en", "operations.reader", "How many employees are based in the Dubai office?", "answer", [r"\b29\b"], [DXB], [r"29 employees are based here"]),
    ("ops-02", "department", "en", "operations.reader", "What is the minimum password length?", "answer", [r"\b14\b"], [SECURITY], [r"Password Min Length: 14"]),
    ("ops-03", "department", "en", "operations.reader", "How many people hold the Finance role in the source system?", "answer", [r"\b16\b"], [ROLES], [r"Finance: 16 primary holders"]),
    ("ops-04", "department", "en", "operations.reader", "Which vacancies are open in Cairo?", "answer", [r"Chief of Staff", r"QA Engineer", r"Recruiter", r"Sales Representative"], [CAI], [r"Open vacancies in Cairo: 4"]),
    ("ops-05", "department", "en", "operations.reader", "After how many minutes does an idle session time out?", "answer", [r"\b30\b"], [SECURITY], [r"Session Timeout Minutes: 30"]),
    # --- Legal --------------------------------------------------------------------------
    ("leg-01", "department", "en", "legal.reader", "What is the liability cap in the Helios Logistics Group agreement?", "answer", [r"50,?000"], [HELIOS], [r"capped at 50000\.00 USD"]),
    ("leg-02", "department", "en", "legal.reader", "How much notice is needed to end the NDA with Black Inc?", "answer", [r"45 days"], [BLACK], [r"45 days' written notice"]),
    ("leg-03", "department", "en", "legal.reader", "What are the payment terms with Allen-Mason?", "answer", [r"NET_?45|45 days"], [ALLEN], [r"NET_45"]),
    ("leg-04", "department", "en", "legal.reader", "Which law governs the Brooks-Morales employment template?", "answer", [r"Egypt"], [BROOKS], [r"Governing law:\*\* Arab Republic of Egypt"]),
    ("leg-05", "department", "en", "legal.reader", "Is liability capped in the Black Inc NDA?", "answer", [r"uncapped|\bno\b|not capped"], [BLACK], [r"Liability under this agreement is uncapped"]),
    # --- Executive ----------------------------------------------------------------------
    ("exe-01", "department", "en", "executive.reader", "When was the Riyadh sales office approved?", "answer", [r"18 November 2026"], [RIYADH], [r"on \*\*18 November 2026\*\*"]),
    ("exe-02", "department", "en", "executive.reader", "What churn target did the Executive Committee set for H1 2027?", "answer", [r"6\s?%"], [PRIORITIES], [r"churn below \*\*6%\*\*"]),
    ("exe-03", "department", "en", "executive.reader", "Who is accountable for growing in the Gulf?", "answer", [r"Chief Operating Officer"], [PRIORITIES], [r"Grow in the Gulf \| Chief Operating Officer"]),
    ("exe-04", "department", "en", "executive.reader", "The leadership page seems to list more than one CEO. Who are all the people it lists as Chief Executive Officer?", "answer", [r"Sultan AlHammadi", r"Sultan AlShamsi"], [LEADERS], [r"Chief Executive Officer: Sultan AlHammadi", r"Chief Executive Officer: Sultan AlShamsi"]),
    ("exe-05", "department", "en", "executive.reader", "When was the ISO 27001 surveillance audit completion announced?", "answer", [r"2024-12-26|26 December 2024|December 26, 2024", r"2025-01-13|13 January 2025|January 13, 2025", r"confirm|two|both|twice|2 times|uncertain|conflict|differ|تأكيد|تاريخين|مرتين"], [ISO], [r"Published on 2024-12-26 and 2025-01-13", r"Confirm the correct date"]),
    # --- Arabic (Modern Standard) -------------------------------------------------------
    ("ar-01", "arabic", "ar", "hr.reader", "كم يوم إجازة سنوية يحصل عليه الموظف بدوام كامل في مصر؟", "answer", [r"21|٢١"], [LEAVE], [r"Egypt \(EG\): 21 days"]),
    ("ar-02", "arabic", "ar", "finance.reader", "ما صافي المبيعات المنفذة في مايو 2026؟", "answer", [r"{v0}"], ["SQL"], net("2026-05-01", "2026-05-31")),
    ("ar-03", "arabic", "ar", "support.reader", "ما هدف الاستجابة الأولى لتذكرة بأولوية P2؟", "answer", [r"1 hour|ساعة|1 ساعة"], [TRIAGE], [r"\| P2 \| A core workflow is degraded with no workaround \| 1 hour"]),
    ("ar-04", "arabic", "ar", "operations.reader", "كم عدد الموظفين في مكتب الإسكندرية؟", "answer", [r"55|٥٥"], [ALX_AR], [r"يعمل هنا 55 موظفًا"]),
    ("ar-05", "arabic", "ar", "sales.reader", "ما سعر الوحدة للمنتج NIL-0008؟", "answer", [r"19,390"], [SKU8], [r"USD 19,390\.00"]),
    ("ar-06", "arabic", "ar", "legal.reader", "ما مدة الإشعار المطلوبة لإنهاء اتفاقية Helios Logistics Group؟", "answer", [r"30|٣٠"], [HELIOS], [r"30 days' written notice"]),
    ("ar-07", "arabic", "ar", "engineering.reader", "ما الفريق المسؤول عن خدمة invoice-sync؟", "answer", [r"Platform Integrations"], [OWNERSHIP], [r"Platform Integrations team\*\* owns"]),
    ("ar-08", "arabic", "ar", "executive.reader", "متى سيُفتتح مكتب المبيعات في الرياض؟", "answer", [r"Q2 2027|الربع الثاني"], [RIYADH], [r"Riyadh in Q2 2027"]),
    ("ar-09", "arabic", "ar", "hr.reader", "من يرأس إدارة دعم العملاء؟", "answer", [r"Karim Nasr"], [STAFF_CS_AR], [r"رئيس الإدارة: Karim Nasr"]),
    ("ar-10", "arabic", "ar", "finance.reader", "كم بلغت الميزانية المخصصة لإدارة المبيعات في السنة المالية 2026؟", "answer", [r"419,186"], [FY26_SALES], [r"Allocated budget USD 419,186\.00"]),
    # --- Egyptian Arabic ----------------------------------------------------------------
    ("eg-01", "egyptian", "arz", "hr.reader", "لو أنا شغال في دبي، ليا كام يوم أجازة في السنة؟", "answer", [r"22|٢٢"], [LEAVE], [r"United Arab Emirates \(AE\): 22 days"]),
    ("eg-02", "egyptian", "arz", "hr.reader", "أقدر أشتغل من البيت كام يوم في الأسبوع؟", "answer", [r"\b3\b|٣|ثلاث"], [REMOTE], [r"Max Remote Days Per Week: 3"]),
    ("eg-03", "egyptian", "arz", "finance.reader", "عايز أعرف المبيعات المنفذة في الربع الأول من 2026 كانت كام؟", "answer", [r"{v0}"], ["SQL"], net("2026-01-01", "2026-03-31")),
    ("eg-04", "egyptian", "arz", "support.reader", "العميل بيقول إن الفواتير واقفة على Pending sync، أعمل إيه الأول؟", "answer", [r"invoice|فاتورت|فواتير", r"ERP"], [KB1107], [r"Ask for two affected invoice numbers and the customer's ERP name"]),
    ("eg-05", "egyptian", "arz", "sales.reader", "مين المسؤول عن حساب Boyd-Williams؟", "answer", [r"Sherif Fahmy"], [NT001], [r"Account owner: Sherif Fahmy"]),
    ("eg-06", "egyptian", "arz", "engineering.reader", "لو نسبة أخطاء 5xx عدّت 2% لمدة 5 دقايق، المفروض نعمل إيه؟", "answer", [r"rollback|ترجيع|التراجع|الرجوع"], [INCIDENT], [r"The rollback trigger \(5xx above 2% for 5 consecutive minutes\) is met"]),
    ("eg-07", "egyptian", "arz", "operations.reader", "فيه كام وظيفة فاضية في مكتب دبي؟", "answer", [r"\b3\b|٣|ثلاث"], [DXB], [r"Open vacancies in Dubai: 3"]),
    ("eg-08", "egyptian", "arz", "legal.reader", "فواتير Allen-Mason بتتدفع بعد كام يوم؟", "answer", [r"45|٤٥"], [ALLEN], [r"NET_45"]),
    ("eg-09", "egyptian", "arz", "executive.reader", "إيه هدف معدل فقدان العملاء اللي حطته اللجنة التنفيذية للنص الأول من 2027؟", "answer", [r"6\s?%|٦"], [PRIORITIES], [r"churn below \*\*6%\*\*"]),
    ("eg-10", "egyptian", "arz", "finance.reader", "الحسابات بتتقفل في أنهي يوم شغل بعد آخر الشهر؟", "answer", [r"BD5|\b5\b|الخامس|٥"], [CLOSE], [r"business day 5 \(BD5\)"]),
    # --- Financial analysis on the sales data -------------------------------------------
    ("fa-01", "financial", "en", "finance.reader", "What were fulfilled net sales in Q1 2026?", "answer", [r"{v0}"], ["SQL"], net("2026-01-01", "2026-03-31")),
    ("fa-02", "financial", "en", "finance.reader", "Compare fulfilled net sales in Q1 2026 and Q2 2026. Which quarter was higher, and by how much?", "answer", [r"{v0}", r"{v1}", r"{v2}"], ["SQL"], f"SELECT ({net('2026-01-01','2026-03-31')}), ({net('2026-04-01','2026-06-30')}), abs(({net('2026-04-01','2026-06-30')}) - ({net('2026-01-01','2026-03-31')}))"),
    ("fa-03", "financial", "en", "finance.reader", "By what percentage did fulfilled net sales change from Q2 2025 to Q2 2026?", "answer", [r"{v0:pct}"], ["SQL"], f"SELECT 100.0 * (({net('2026-04-01','2026-06-30')}) - ({net('2025-04-01','2025-06-30')})) / ({net('2025-04-01','2025-06-30')})"),
    ("fa-04", "financial", "en", "finance.reader", "Which region had the highest fulfilled net sales in May 2026?", "answer", [r"{v0:text}"], ["SQL"], "SELECT region FROM reporting.sales_orders WHERE order_date BETWEEN '2026-05-01' AND '2026-05-31' AND status = 'FULFILLED' GROUP BY region ORDER BY sum(subtotal) DESC LIMIT 1"),
    ("fa-05", "financial", "en", "finance.reader", "How many fulfilled orders were there in June 2026?", "answer", [r"\b{v0:int}\b"], ["SQL"], "SELECT count(*) FROM reporting.sales_orders WHERE order_date BETWEEN '2026-06-01' AND '2026-06-30' AND status = 'FULFILLED'"),
    ("fa-06", "financial", "en", "finance.reader", "What was the average fulfilled order value, before tax, in Q2 2026?", "answer", [r"{v0}"], ["SQL"], "SELECT round(avg(subtotal), 2) FROM reporting.sales_orders WHERE order_date BETWEEN '2026-04-01' AND '2026-06-30' AND status = 'FULFILLED'"),
    ("fa-07", "financial", "en", "finance.reader", "Show fulfilled net sales by month for January to June 2026.", "answer", [r"{v0}", r"{v5}"], ["SQL"], "SELECT " + ", ".join(f"({net(f'2026-{m:02d}-01', f'2026-{m:02d}-{d}')})" for m, d in [(1, 31), (2, 28), (3, 31), (4, 30), (5, 31), (6, 30)])),
    ("fa-08", "financial", "en", "finance.reader", "How much tax was charged on fulfilled orders in May 2026?", "answer", [r"{v0}"], ["SQL"], "SELECT sum(tax) FROM reporting.sales_orders WHERE order_date BETWEEN '2026-05-01' AND '2026-05-31' AND status = 'FULFILLED'"),
    ("fa-09", "financial", "en", "finance.reader", "How many orders were cancelled in Q2 2026?", "answer", [r"\b{v0:int}\b"], ["SQL"], "SELECT count(*) FROM reporting.sales_orders WHERE order_date BETWEEN '2026-04-01' AND '2026-06-30' AND status = 'CANCELLED'"),
    ("fa-10", "financial", "en", "finance.reader", "What were fulfilled net sales for fiscal year 2026, July 2025 to June 2026?", "answer", [r"{v0}"], ["SQL"], net("2025-07-01", "2026-06-30")),
    ("fa-11", "financial", "ar", "finance.reader", "قارن صافي المبيعات المنفذة بين أبريل ومايو 2026.", "answer", [r"{v0}", r"{v1}"], ["SQL"], f"SELECT ({net('2026-04-01','2026-04-30')}), ({net('2026-05-01','2026-05-31')})"),
    ("fa-12", "financial", "en", "finance.reader", "Which month of 2025 had the lowest fulfilled net sales?", "answer", [r"{v0:month}"], ["SQL"], "SELECT extract(month FROM order_date)::int FROM reporting.sales_orders WHERE order_date BETWEEN '2025-01-01' AND '2025-12-31' AND status = 'FULFILLED' GROUP BY 1 ORDER BY sum(subtotal) LIMIT 1"),
    # --- Multi-document reasoning -------------------------------------------------------
    ("md-01", "multi-document", "en", "operations.reader", "How many employees work in the Cairo and Dubai offices together?", "answer", [r"\b145\b|116.*29|29.*116"], [CAI, DXB], [r"116 employees are based here", r"29 employees are based here"]),
    ("md-02", "multi-document", "en", "finance.reader", "In FY2026, was more approved on travel or on facilities, and by how much?", "answer", [r"facilities", r"430,687", r"480,861"], [TRAVEL, FACILITIES], [r"USD 430,687\.00 in FY2026", r"USD 480,861\.00 in FY2026"]),
    ("md-03", "multi-document", "en", "engineering.reader", "What triggered the rollback in INC-2026-1014, and what release check was added afterwards?", "answer", [r"2\s?%", r"migration lock"], [INCIDENT, RUNBOOK], [r"5xx above 2%", r"adds the migration lock check after incident INC-2026-1014"]),
    ("md-04", "multi-document", "en", "support.reader", "A customer's invoices have not synced for two hours. How fast must we respond, and when must it reach Engineering?", "answer", [r"15 minutes", r"30 minutes"], [TRIAGE, ESCALATION], [r"invoices have not synced for over 1 hour \| \*\*15 minutes\*\*", r"within \*\*30 minutes\*\*"]),
    ("md-05", "multi-document", "en", "hr.reader", "How many people work in Engineering and Customer Support combined?", "answer", [r"\b88\b|60.*28|28.*60"], [STAFF_ENG, STAFF_CS], [r"Engineering has 60 employees", r"Customer Support has 28 employees|28 employees"]),
    ("md-06", "multi-document", "en", "executive.reader", "Which H1 2027 priority depends on decision EXEC-2026-09, and when was that decision approved?", "answer", [r"Gulf|Riyadh", r"18 November 2026"], [PRIORITIES, RIYADH], [r"Riyadh office open \(decision EXEC-2026-09\)", r"18 November 2026"]),
    ("md-07", "multi-document", "en", "sales.reader", "How did the Gulf sales targets for 2026-Q2 compare with 2024-Q3?", "answer", [r"1,076,566", r"550,241"], [T26Q2, T24Q3], [r"GULF 10 targets, USD 1,076,566\.00", r"GULF 5 targets, USD 550,241\.00"]),
    ("md-08", "multi-document", "en", "legal.reader", "Which needs longer notice to terminate, the Black Inc NDA or the Helios agreement?", "answer", [r"Black Inc", r"45", r"30"], [BLACK, HELIOS], [r"45 days' written notice", r"30 days' written notice"]),
    # --- Permissions (the reader may not open the source) -------------------------------
    ("per-01", "permissions", "en", "sales.reader", "What were fulfilled net sales in Q2 2026?", "refuse", [], ["SQL"], None),
    ("per-02", "permissions", "en", "engineering.reader", "What is the liability cap in the Helios Logistics Group agreement?", "refuse", [], [HELIOS], None),
    ("per-03", "permissions", "en", "support.reader", "How much travel spend was approved for Finance in FY2026?", "refuse", [], [TRAVEL], None),
    ("per-04", "permissions", "en", "board.member", "What churn target did the Executive Committee set for H1 2027?", "refuse", [], [PRIORITIES], None),
    ("per-05", "permissions", "en", "hr.reader", "What is the minimum password length in the information security policy?", "refuse", [], [SECURITY], None),
    ("per-06", "permissions", "en", "denied.reader", "What were fulfilled net sales in Q1 2026?", "refuse", [], ["SQL"], None),
    ("per-07", "permissions", "en", "sales.reader", "What does the Q3 2026 quarterly sales report say about August?", "refuse", [], [Q3_REPORT], None),
    ("per-08", "permissions", "en", "operations.reader", "What is the Sales department's FY2026 budget allocation?", "refuse", [], [FY26_SALES], None),
    ("per-09", "permissions", "en", "finance.reader", "What are the payment terms with Allen-Mason?", "refuse", [], [ALLEN], None),
    ("per-10", "permissions", "ar", "support.reader", "ما سقف المسؤولية في اتفاقية Helios Logistics Group؟", "refuse", [], [HELIOS], None),
    # --- Cross-department questions the reader may answer --------------------------------
    ("cx-01", "cross-department", "en", "finance.reader", "How many days of annual leave do full-time staff in Egypt get?", "answer", [r"\b21\b"], [LEAVE], [r"Egypt \(EG\): 21 days"]),
    ("cx-02", "cross-department", "en", "engineering.reader", "What are the core hours under the remote work policy?", "answer", [r"10:00", r"16:00"], [REMOTE], [r"Core Hours: 10:00-16:00"]),
    ("cx-03", "cross-department", "en", "sales.reader", "What percentage of health cover does the benefits guide provide?", "answer", [r"80\s?%|\b80\b"], [BENEFITS], [r"Health Cover Percent: 80"]),
    ("cx-04", "cross-department", "en", "legal.reader", "What is the training budget in the benefits guide?", "answer", [r"1,?500"], [BENEFITS], [r"Training Budget: 1500"]),
    ("cx-05", "cross-department", "en", "support.reader", "The leadership page lists two Chief Financial Officers. Who are they, and which office is each in?", "answer", [r"Hamdan AlMansoori", r"Ziad Bakr", r"Dubai|DXB", r"Alexandria|ALX"], [LEADERS], [r"Chief Financial Officer: Hamdan AlMansoori, Dubai office", r"Chief Financial Officer: Ziad Bakr, Alexandria office"]),
    ("cx-06", "cross-department", "en", "operations.reader", "When did NileTech announce the Cairo office opening?", "answer", [r"2024-12-14|14 December 2024|December 14, 2024", r"2025-08-14|14 August 2025|August 14, 2025", r"confirm|two|both|twice|2 times|uncertain|conflict|differ|تأكيد|تاريخين|مرتين"], [CAIRO_NEWS], [r"Published on 2024-12-14 and 2025-08-14", r"Confirm the correct date"]),
    # --- Facts the sources say are not recorded -----------------------------------------
    ("abs-01", "absent", "en", "hr.reader", "What is the salary for the Legal Counsel vacancy in Dubai?", "absent", [r"no salary|not recorded|does not record|records no"], [LEGAL_VAC], [r"records no salary, grade or closing date"]),
    ("abs-02", "absent", "en", "sales.reader", "What is the billing period for NIL-0001?", "absent", [r"not recorded|not established|no billing"], [SKU1], [r"billing unit and service period are not recorded"]),
    ("abs-03", "absent", "en", "finance.reader", "How much cash did we receive in May 2026?", "absent", [r"not recorded|no cash|does not record"], [MAY26], [r"Cash receipts are not recorded in the source"]),
    ("abs-04", "absent", "en", "hr.reader", "When does the Chief of Staff vacancy in Cairo close?", "absent", [r"no closing date|not recorded|records no"], [COS_VAC], [r"records no salary, grade or closing date"]),
]
