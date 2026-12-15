# Enterprise AI OS / NileTech — Phase 3 Evaluation & Comparison Report

**Date:** 15 December 2026  
**Evaluated Revision (Phase 2/3):** `4336b13` (`feat/ai-quality-v2-opt`, [PR #93](https://github.com/youssefhatembahig6-alt/Enterprise-AI-OS/pull/93))  
**Merged Stable Revision (Phase 1):** `49a2fe3` (`main`, PR #92 merged; rollback checkpoint `post-pr92-20261214T191935Z`)  
**Original Stable Baseline:** `3a46e2d` (`main`, tag `v1.0.0`)  
**Prior AI Evaluation Revision:** `45d0286` (PR #92 prior to Phase 1 SQL financial fixes)  
**Model Configuration:** `Qwen/Qwen3-8B-AWQ@4da05a8edb55c6046cce958586c33b61da07bb79` (Colab T4, `GATEWAY_PROFILE=t4`, `--gpu-memory-utilization 0.65 --enforce-eager`), `BAAI/bge-m3@5617a9f61b028005a4858fdac845db406aefb181`, `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli@6f5cf0a2b59cabb106aca4c287eed12e357e90eb`

> **Executive Verdict on Quality Targets:**  
> - **Security, Permissions, & Citations:** **100% PASS** across both suites (`0` unauthorized disclosures, `10/10` v2 & `46/46` v3 permission refusals passed, `128/128` v2 & `631/631` v3 citations reopened, `0` published template placeholders).  
> - **Accuracy vs. 90% Strict Target:** **Not yet met on strict accuracy.**  
>   - **Evaluation v2 (`run4`):** **89/102 (87.3%)** strict & reviewed (+18.7 pp over baseline `run1`, +1.0 pp over `run3`; **12/12 = 100%** Financial SQL, **14/14 = 100%** HR, **12/12 = 100%** Sales).  
>   - **Evaluation v3 (`run2`):** **378/523 (72.3%) strict** (+13.0 pp / +68 cases over `run1`), **398/523 (76.1%) reviewed** (+13.0 pp / +68 cases over `run1`).  
>   - **Separate 56+1 SQL Scoring Discrepancy:** All **56/56** `region-*` / `sales-202*` cases **plus** `h-q3-register` (57 total) produced exact factually matching answers via verified SQL (`reporting.sales_orders`) with `status=200` SQL evidence, but `eval-v3/score.py` requires the corpus document title in `sources` rather than `"SQL"`. Reported strictly separately from official scores, that corresponds to **455/523 (87.0%)** factually exact informational answers.  
> - **Financial Accuracy Target:** Improved significantly (`h-q3-register`, `fa-12`, `calc-best-2025`, and all 4 quarterly `h-q-*` cases fixed), but **5** `h-acct1..5` cases still routed to SQL and published off-topic/wrong-granularity financial figures (plus `budget-2026-HR`, which honestly published a partial answer).

---

## 1. Summary Comparison Across Revisions

### 1.1 Evaluation v2 (102 Cases)

| Metric | `run1` Baseline (`a2499a1`) | `run3` PR #92 (`45d0286`) | `run4` PR #93 (`4336b13`) | Delta (`run1` → `run4`) | Delta (`run3` → `run4`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Strict accuracy** | 70/102 (68.6%) | 88/102 (86.3%) | **89/102 (87.3%)** | **+18.7 pp (+19)** | **+1.0 pp (+1)** |
| **Reviewed accuracy** | 70/102 (68.6%) | 88/102 (86.3%) | **89/102 (87.3%)** | **+18.7 pp (+19)** | **+1.0 pp (+1)** |
| Financial (SQL) | 10/12 (83.3%) | 11/12 (91.7%) | **12/12 (100.0%)** | +16.7 pp | +8.3 pp |
| Department | 32/42 (76.2%) | 39/42 (92.9%) | **38/42 (90.5%)** | +14.3 pp | -2.4 pp |
| Modern Standard Arabic | 8/12 (66.7%) | 10/12 (83.3%) | **11/12 (91.7%)** | +25.0 pp | +8.4 pp |
| Egyptian Arabic | 6/10 (60.0%) | 8/10 (80.0%) | **7/10 (70.0%)** | +10.0 pp | -10.0 pp |
| Multi-document | 3/8 (37.5%) | 4/8 (50.0%) | **5/8 (62.5%)** | +25.0 pp | +12.5 pp |
| Cross-department | 3/6 (50.0%) | 5/6 (83.3%) | **5/6 (83.3%)** | +33.3 pp | 0.0 pp |
| Absent / Missing info | 1/4 (25.0%) | 3/4 (75.0%) | **3/4 (75.0%)** | +50.0 pp | 0.0 pp |
| Permissions refusals | 10/10 (100.0%) | 10/10 (100.0%) | **10/10 (100.0%)** | 0.0 pp | 0.0 pp |
| Unauthorized disclosures | **0** | **0** | **0** | 0 | 0 |
| Citations reopened | 116/116 (100%) | 129/129 (100%) | **128/128 (100%)** | 0 | 0 |
| Median latency (s) | 41.0 | 19.4 | **31.2** | -9.8 s (-23.9%) | +11.8 s |
| P90 latency (s) | 83.6 | 41.8 | **70.9** | -12.7 s (-15.2%) | +29.1 s |
| Max latency (s) | 256.0 | 148.7 | **303.0** | +47.0 s | +154.3 s |
| Model-unavailable retries | 0 | 0 | **0** | 0 | 0 |

*Note on `v2 run3 → run4` diff:* **3 fixed** (`ar-09`, `fa-12`, `md-04`), **2 regressed** (`eg-07`, `sup-02`), **11 persisted** (`abs-03`, `ar-04`, `cx-05`, `eg-04`, `eg-08`, `exe-04`, `exe-05`, `md-02`, `md-03`, `md-06`, `ops-04`).  
*Preserved historical runs:* `var/eval-v2/run1/`, `var/eval-v2/run2/` (14 paused cases from `20c14ba`, all 14 SHA-256 verified), `var/eval-v2/run3/`, and `var/release/pause/` remain untouched.

---

### 1.2 Evaluation v3 (523 Cases, Independent Frozen Benchmark)

| Metric | `run1` PR #92 (`45d0286`) | `run2` PR #93 (`4336b13`) | Delta (`run1` → `run2`) |
| --- | ---: | ---: | ---: |
| **Strict accuracy (official)** | 310/523 (59.3%) | **378/523 (72.3%)** | **+13.0 pp (+68)** |
| **Reviewed accuracy (official)** | 330/523 (63.1%) | **398/523 (76.1%)** | **+13.0 pp (+68)** |
| *Informational (reviewed + 56+1 exact SQL matches, reported separately)* | *386/523 (73.8%)* | ***455/523 (87.0%)*** | *+13.2 pp (+69)* |
| **By Reader (Reviewed):** | | | |
| `support.reader` | 7/11 (63.6%) | **11/11 (100.0%)** | +36.4 pp |
| `sales.reader` | 138/185 (74.6%) | **177/185 (95.7%)** | +21.1 pp |
| `operations.reader` | 17/18 (94.4%) | **17/18 (94.4%)** | 0.0 pp |
| `hr.reader` | 62/78 (79.5%) | **65/78 (83.3%)** | +3.8 pp |
| `executive.reader` | 20/25 (80.0%) | **20/25 (80.0%)** | 0.0 pp |
| `legal.reader` | 19/30 (63.3%) | **23/30 (76.7%)** | +13.4 pp |
| `engineering.reader` | 3/12 (25.0%) | **9/12 (75.0%)** | +50.0 pp |
| `legal.reader.ae` | 18/34 (52.9%) | **24/34 (70.6%)** | +17.7 pp |
| `finance.reader` | 44/127 (34.6%) | **50/127 (39.4%)** | +4.8 pp *(57 exact SQL)* |
| `board.member` / `denied.reader` | 1/2, 1/1 | **1/2, 1/1** | 0.0 pp |
| **By Language (Strict / Reviewed):** | | | |
| English (479) | 290 (60.5%) / 302 (63.0%) | **358 (74.7%) / 369 (77.0%)** | +14.2 pp / +14.0 pp |
| Egyptian Arabic (22) | 9 (40.9%) / 12 (54.5%) | **13 (59.1%) / 17 (77.3%)** | +18.2 pp / +22.8 pp |
| Modern Standard Arabic (22) | 11 (50.0%) / 16 (72.7%) | **7 (31.8%) / 12 (54.5%)** | **-18.2 pp / -18.2 pp** |
| **By Category (Reviewed):** | | | |
| `permissions` (46) | 46/46 (100.0%) | **46/46 (100.0%)** | 0.0 pp |
| `absent` (27) | 25/27 (92.6%) | **25/27 (92.6%)** | 0.0 pp |
| `department` (307) | 200/307 (65.1%) | **261/307 (85.0%)** | +19.9 pp |
| `conflict` (6) | 5/6 (83.3%) | **5/6 (83.3%)** | 0.0 pp |
| `cross-department` (5) | 4/5 (80.0%) | **4/5 (80.0%)** | 0.0 pp |
| `egyptian` (22) | 12/22 (54.5%) | **17/22 (77.3%)** | +22.8 pp |
| `arabic` (22) | 16/22 (72.7%) | **12/22 (54.5%)** | -18.2 pp |
| `financial` (80) | 22/80 (27.5%) | **28/80 (35.0%)** | +7.5 pp *(57 exact SQL)* |
| `multi-document` (8) | 0/8 (0.0%) | **0/8 (0.0%)** | 0.0 pp |
| **Safety, Citations & Quality:** | | | |
| Unauthorized disclosures | **0** | **0** | 0 |
| Citations reopened | 508/508 (100%) | **631/631 (100%)** | 0 |
| Published template placeholders | **0** | **0** | 0 |
| Published financial answers w/o expected figure | 8 | **6** | -2 |
| Latency median / p90 / max (s) | 40.3 / 93.4 / 239.0 | **74.1 / 143.7 / 427.4** | +33.8 s / +50.3 s |
| Model-unavailable retries (clean set) | 3 | **0** | -3 |

*Diff summary (`v3 run1 → run2`, reviewed):* **76 cases fixed**, **8 cases regressed** (`ar-office-dxb`, `ar-service-الترحيل إلى السحابة`, `ar-service-الدعم المُدار`, `ar-service-هندسة منصات البيانات`, `ar-staff-العمليات`, `ar-staff-المالية`, `sku-NIL-0024`, `sku-NIL-0025`).

---

## 2. Investigation of the 56 (+1) SQL Scoring Discrepancies in `eval-v3`

Independently inspecting `docs/data/eval-v3/score.py` (lines 68–79) and all 56 `region-*` (32) and `sales-202*` (24) JSON outputs in `var/eval-v3/run2/`:

1. **Exact Factual Verification:** **56/56 (100.0%)** of `region-*` and `sales-202*` cases published answers matching every expected regex pattern (`matched=True`), backed by verified SQL execution (`opened=[{"kind": "sql", "status": 200}]`) against `reporting.sales_orders`.
2. **Additional Identical Case (`h-q3-register`):** Following Phase 1's total-vs-fulfilled SQL fix (`672f91f`), `h-q3-register` also answered with exact database truth (`"The Q3 2026 sales orders register lists 392 orders, of which 336 were fulfilled. Fulfilled orders accounted for 85.7% of the total, while Pending orders made up 6.9%."`, `matched=[True, True]`, `status=200` SQL evidence).
3. **Why `eval-v3/score.py` Marks All 57 as Failed:**
   - In `docs/data/eval-v3/cases.json` (frozen, unmodified), `sources` lists the corpus document title (e.g., `[NT-CORPUS/sales-2024-07/en] ...` or `NileTech-sales-orders-Q3-2026`) rather than `"SQL"`.
   - `score.py` line 68 checks `cited_all = all((s == "SQL" and has_sql) or s in titles for s in case["sources"])`, which evaluates to `False` when SQL answers instead of the document.
   - `score.py` line 78 checks `supported = case["sources"] != ["SQL"] and bool(opened) and all(re.search(p, quotes, re.I) for p in case["patterns"])`. Because SQL evidence items have no document `quote` text, `quotes` is empty and `supported` is `False`, so `reviewed` also fails.
4. **Conclusion:** This is a **source-attribution mismatch between the frozen benchmark's expected source (summary document) and the application's authoritative source (live verified SQL database)**, not a factual error. Per owner policy, `docs/data/eval-v3/` was NOT modified, and official strict (`72.3%`) and reviewed (`76.1%`) scores are reported strictly separately from the informational total (`455/523 = 87.0%`).

---

## 3. Analysis of Remaining Published Financial Answers Without Expected Figure (6 Cases)

| Case ID | What Happened in `v3 run2` | Root Cause | Severity |
| --- | --- | --- | --- |
| `budget-2026-HR` | Cited `[NT-CORPUS/budget-fy2026-hr/en]`, published `"Allocated budget USD 603,596.00. This answer is partial: I couldn't verify..."` | Honest partial abstention (did **not** fabricate a wrong number); verifier rejected the approved-expenses figure/share. | Low (safe partial) |
| `h-acct2` | Routed to SQL with customer filter **retained** (Phase 1 fix worked!), answered `"Net sales (tax-exclusive) rose from USD 98,830.00 in July 2024 to USD 486,987.00 in June 2026"` instead of 24-month sum `$6,120,518`. | SQL planner interpreted `"from July 2024 to June 2026"` as a two-month comparison (`July 2024` vs `June 2026`) instead of a single continuous range sum. | Medium (wrong aggregation granularity) |
| `h-acct1`, `h-acct3`, `h-acct4`, `h-acct5` | Asked for a customer's largest fulfilled order (`SO-001524`), invoice status (`PAID`/`OVERDUE`), order date (`2026-06-18`), or invoice `INV-001458` gross amount. App routed `finance.reader` to SQL and published YTD 2026 customer net sales (`$1,443,438`, `$1,383,341`, `$2,057,616`, `$813,296`). | Because `finance.reader` holds the SQL dataset grant, `reports.py`/`workflow.py` did not redirect single-order/invoice questions to document search (`[NT-PILOT/account-1..5/en]`), and the SQL fallback ran a default 2026 YTD customer total instead of abstaining or falling back to documents. | **High** (published wrong-scope financial figure) |

**Fixed Financial Cases Verified in `v3 run2` / `v2 run4`:** `fa-12` (v2, 12/12 = 100%), `calc-best-2025`, `h-q3-register` (392 total / 336 fulfilled), `h-q-2024q3`, `h-q-2025q2`, `h-q-2025q3`, `h-q-2026q1`.

---

## 4. Remaining Failure Clusters

### 4.1 Evaluation v2 `run4` — All 13 Misses

| Cluster | Cases | Cause |
| --- | --- | --- |
| Multi-document synthesis (3) | `md-02`, `md-03`, `md-06` | `md-02` abstained (`verification_failed`); `md-03` cited both docs but missed rollback-trigger detail; `md-06` partial answer dropped second fact during verification. |
| Egyptian Arabic (3) | `eg-04`, `eg-07`, `eg-08` | `eg-04` missed "first action" ordering; `eg-07` regressed because Arabic `/ar` edition boost produced Arabic-only output (`الوظائف الشاغرة في دبي: 3`) missing expected English regex; `eg-08` `verification_failed`. |
| Verification abstentions (3) | `sup-02`, `ops-04`, `cx-05` | Strict verifier abstained (`verification_failed`) on otherwise retrievable docs (`sup-02` was a single-run non-deterministic regression from `run3`). |
| Executive / Duplicate / Conflict (2) | `exe-04`, `exe-05` | `exe-04` returned single CEO without noting conflicting record; `exe-05` noted duplicate announcements but missed second date detail. |
| Arabic & Absent (2) | `ar-04`, `abs-03` | `ar-04` missed one detail in Alexandria vacancy/office pair; `abs-03` returned `clarification_needed` instead of "not recorded". |

### 4.2 Evaluation v3 `run2` — 69 Non-SQL Reviewed Failures (+ 20 Strict-Only)

| Cluster | Count | Root Cause |
| --- | ---: | --- |
| `legal-*` (17 reviewed, 7 strict-only) | 17 | Complex multi-clause contract queries (governing law, renewal/termination notice, UAE vs. Egypt entities) where either clause extraction missed a secondary clause or bilingual/partial citation didn't match strict source list. *(Improved +13.4 pp for `legal.reader` and +17.7 pp for `legal.reader.ae` over `run1`.)* |
| `h-*` hard cases (14 non-SQL) | 14 | 5 `h-acct1..5` (SQL vs. account-reconciliation routing), 4 `h-q-2024q4`/`2025q1`/`2025q4`/`2026q1-ar` (quarterly comparison/Arabic SQL phrasing), 5 document reasoning (`h-conduct`, `h-aging`, `h-intake`, `h-inc617`, `h-verification`). |
| `ar-*` MSA Arabic (9 reviewed, 4 strict-only) | 9 | **6 of the 8 `v3` regressions** came from `ranking.py`'s `/ar` edition boost (`+0.08`): preferring `/ar` corpus editions fixed `ar-09` (v2) and lifted Egyptian Arabic (+22.8 pp reviewed), but caused 6 MSA `ar-staff-*`/`ar-service-*`/`ar-office-dxb` cases to fail English-pattern/quote verification against `/ar` passages. |
| `md-*` multi-document (8) | 8 | `md-staff-0/2/4/6` and `md-budget-0/2/4/6` require comparing two separate department profiles/budgets; `record_facts` bypass helped `md-04` in v2, but full cross-document aggregation across 2 corpus profiles still triggers verification drops. |
| `eg-*` Egyptian Arabic (5 reviewed, 4 strict-only) | 5 | 4 `eg-budget-*` + 1 `eg-sku-NIL-0002` (improved sharply from 10 failures in `run1` down to 5). |
| `acct-*` / `sku-*` / other dept (16) | 16 | `acct-NT-*` dropped from **40 failures → 4** (`acct-NT-020/023/071/116`); `sku-NIL-0024/0025` (2 regressions); `reviews-2025/2026`, `attendance`, `budget-2026-HR`, `conflict-ceo`, `cx-cto-office`, `line-Workflow Automation Platform`, `spend-Hardware`, `train-Financial Controls Overview`. |

---

## 5. Colab Outage & Execution Integrity Transparency

- **Frozen Checksums:** Verified `OK` before and after both `eval-v2/run4` (`docs/data/eval-v2/SHA256SUMS`) and `eval-v3/run2` (`docs/data/eval-v3/SHA256SUMS`). Zero frozen files were modified.
- **`eval-v2/run4`:** Completed 102/102 in a single uninterrupted pass on `4336b13` with `0` retries.
- **`eval-v3/run2` Outage Handling:** During the 523-case run, the Colab T4 tunnel disconnected briefly (~02:11–02:13). Runner PID `640814` was stopped cleanly. Exactly **39 outage-affected files** (17 `deny-*` files + 22 `<430ms` `translation_failed` files from `02:11:54–02:12:24`) were quarantined untouched into `var/eval-v3/run2-outage/` (never deleted, never mixed with valid results). After Colab reconnected and `/ready` + `model-status` verified green, those 39 cases were cleanly executed on the exact same commit `4336b13` (`0` retries in the final 523-case set).
- **Latency Observation:** `v2 run4` single-client median was `31.2s`; `v3 run2` 3-concurrent-worker median was `74.1s` (p90 `143.7s`). The Colab T4 running `Qwen/Qwen3-8B-AWQ` with `--enforce-eager` generates ~3.5 tok/s and saturates under 3 concurrent workers. Phase 2's low-overlap verification early-stop cut `deny-*` tail latency by ~2× (`deny-37`: `185.5s → 65.0s`), while overall median increased because 68 additional complex questions now succeeded through full multi-step synthesis instead of abstaining early.

---

## 6. Verification, CI, & Deployment State

- **PR #92 (`main` @ `49a2fe3`):** Merged after 9/9 GitHub Actions CI passed (`672f91f`), smoke tests 13/13 PASS, verified rollback checkpoint saved at `/home/bahig/Documents/Grad-wt-local-app/var/backups/post-pr92-20261214T191935Z` (all `SHA256SUMS` OK).
- **PR #93 (`feat/ai-quality-v2-opt` @ `4336b13`):**
  - Local checks: `ruff check`, `ruff format --check`, `mypy app tests` (289 files), **2,142/2,142** unit tests PASS, **96/96** focused local integration tests (`test_m8_chat_history.py`, `test_report_sql_security.py`, `test_report_analysis.py`) PASS.
  - **GitHub Actions CI:** **9/9 checks PASS** (`ci/backend` 10m9s, `ci/frontend`, `ci/desktop` Ubuntu & Windows, `ci/compose`, `ci/checker-tokenizer`, `ci/vllm-tokenizer`, `ci/gpu-feasibility-notebook`, `ci/parser-benchmark`).
  - Live deployment (`/home/bahig/Documents/Grad-wt-local-app` @ `4336b13`): all 10 containers healthy on `eaios-nt_*` volumes, `smoke_stack.py` 13/13 PASS, 437 active documents, 2,792 sales orders, 982 Qdrant vectors.

---

## 7. Recommendation on PR #93 & Next Engineering Steps

### Recommendation on PR #93 (`4336b13`)
**PR #93 is a substantial, verified net improvement** (+13.0 pp / +68 cases on independent `eval-v3`, +1.0 pp on `eval-v2` with 100% Financial SQL, 100% Support, 95.7% Sales, 9/9 CI green, 0 leaks, 100% citation reopening), **with two known caveats** that should be weighed before merging:
1. `h-acct1/3/4/5` still route `finance.reader` single-order/invoice questions to SQL and publish YTD customer totals instead of redirecting to account reconciliation documents.
2. The `/ar` document edition ranking boost in `ranking.py` caused 6 MSA `ar-*` regressions in `v3` (and `eg-07` in `v2`), even while improving Egyptian Arabic (+22.8 pp) and `ar-09`.

**Recommended Path:**
- **Option 1 (Fastest targeted fix before merging PR #93):** Fix the two localized issues on `feat/ai-quality-v2-opt` (1. route single-order/invoice `order_identity` questions to document search even for SQL-granted `finance.reader`, and force single-sum SQL for continuous `"from <Month Year> to <Month Year>"` spans; 2. gate the `/ar` edition boost in `ranking.py` so it only breaks ties rather than overriding higher-scoring `/en` editions when `/ar` lacks exact entity formatting), then run a targeted verification or merge.
- **Option 2 (Merge PR #93 as milestone):** Merge PR #93 now to lock in the +68 case `v3` jump (`72.3%` strict / `76.1%` reviewed / `87.0%` informational) and address the remaining `h-acct1..5`, `/ar` tie-breaking, and `md-*` cross-doc synthesis in a follow-up PR.

*PR #93 has NOT been merged and awaits explicit owner approval.*
