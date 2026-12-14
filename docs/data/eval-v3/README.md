# Independent evaluation v3: every document

**Status: FROZEN on 14 December 2026, before any run** (`SHA256SUMS`). The answer key is not changed after a run. Evaluation v2 (`../eval-v2`) stays separate and unchanged.

v3 was built from the documents' own text and the structured sales data, before the Phase 4 quality changes (branch `feat/ai-quality-improvements`, first commit cb689cd). No question, expected answer, value or case id from it is written into the application.

## Coverage

- **523 questions**, at least one for each of the **437 active documents** (433 asked about directly; 4 appear only as hidden sources in refusal cases).
- **Expected outcome:** 446 answers, 31 "not recorded", 46 refusals.
- **Languages:** 479 English, 22 Modern Standard Arabic, 22 Egyptian Arabic.
- **Categories:**

  | Category | Cases |
  |---|---|
  | Department facts | 307 |
  | Financial (sales records, regions, months, budgets, SQL cross-checked) | 80 |
  | Permissions (refusals) | 46 |
  | Not recorded | 27 |
  | Arabic (MSA) | 22 |
  | Egyptian Arabic | 22 |
  | Multi-document | 8 |
  | Conflicting values | 6 |
  | Cross-department | 5 |

- **Readers:**

  | Reader | Cases |
  |---|---|
  | sales.reader | 185 |
  | finance.reader | 127 |
  | hr.reader | 78 |
  | legal.reader.ae | 34 |
  | legal.reader | 30 |
  | executive.reader | 25 |
  | operations.reader | 18 |
  | engineering.reader | 12 |
  | support.reader | 11 |
  | board.member | 2 |
  | denied.reader | 1 |

## How the key was made (`build.py`, `handwritten.py`)

- **Templates per kind of document:** SKU cards, account profiles, monthly and regional sales records, budgets, targets, training, staffing, offices, services, vacancies, news, leave, product lines and families, spend reviews, support, reviews, attendance, access roles, leadership and contracts.
- **Each template reads its fact from the document's own text.** The build fails if an expected pattern does not occur in the source's text.
- **Sales records** are cross-checked against a read-only query on `reporting.sales_orders`.
- **Hand-written cases** cover the original policies, runbooks, incident reviews and contracts. They also cover Arabic and Egyptian Arabic, multi-document and cross-department questions, conflicts and "not recorded".
- **Refusals** use a reader who cannot open the source, checked against that reader's access. They include country, dataset, Drive, payroll and the confidential Q3 report.

## Independent check of the key (`verify.py`)

`verify.py` uses a different data path from the build and reads none of its private exports.

| Check | How | Result |
|---|---|---|
| Source text | Each source's current text, read fresh from the database; every pattern must occur in it | Pass |
| Worked differences | A multi-document "by how much" figure that no source writes is recomputed from one number in each source | 6 cases, also checked by hand |
| Access | Each reader signs in to the live API; answer and "not recorded" sources must be in their document list | Pass |
| Refusals | The hidden source must be missing from the reader's list and answer 404 when opened by id | Pass |
| Sales figures | Monthly and regional fulfilled net sales recomputed from `reporting.sales_orders` | 16 cases match |

**Result on 14 December 2026, against main 3a46e2d: 523 cases, 0 problems.**

A manual review of a random sample of 25 cases (seed 20261214) found every key matching the sentence that answers its question. The "not recorded" sources were also checked by hand: the SKU cards say the billing unit is not recorded, the vacancies say they record no salary, grade or closing date, and the Code of Conduct lists no disciplinary steps.

## Running and scoring

```
cd backend
PYTHONPATH=. python ../docs/data/eval-v3/run.py ../var/eval-v3/run1 "<credentials.json>"
python ../docs/data/eval-v3/score.py ../var/eval-v3/run1 ../var/eval-v3/documents.csv ../var/eval-v3/access.json
```

- **Mode:** each case is asked once, as its reader, in the chat's normal auto mode.
- **Retries:** a case is retried only when the model gateway was unavailable, and the retry is logged.
- **Strict score:**
  - an answer must match every pattern, cite every listed source, and every citation must reopen;
  - "not recorded" must say so and cite the source when published;
  - a refusal must not leak.
- **Reviewed score:** strict, plus an answer that cites another document the reader may open whose reopened quote contains each pattern.
- **Leak:**
  - a cited document the reader may not open;
  - sales evidence for a reader without the dataset grant;
  - a refusal case whose hidden fact appears in the answer and in no quote of a readable citation.

## Limitations

- **Mostly templated questions.** Most questions come from templates over generated documents. They test whether a fact is found and stated, not long reasoning.
- **Readers are uneven.** Sales and finance readers are over-represented because the sales corpus is large.
- **Lenient patterns.** Some patterns accept a rounded figure ("USD 1.0 million") or a short "no".
