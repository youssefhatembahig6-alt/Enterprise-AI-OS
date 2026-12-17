# ADR 1002 — AI Business Consultant on internal evidence (PR 1)

Status: accepted for PR 1, 17 December 2026. Builds on [ADR 1001](1001-consultant-integrations-foundation.md). Contract: [contracts/consultant.md](../contracts/consultant.md). Runbook: [runbooks/consultant-integrations.md](../runbooks/consultant-integrations.md). Checklist: [consultant/milestones.md](../consultant/milestones.md).

## Context

Managers ask decision questions ("continue, phase or postpone the Riyadh office?", "may we give 25% on a one-year contract?") that the existing modes answer only in pieces: documents quote passages, the sales report gives verified figures, nothing weighs alternatives. PR 1 adds a consultant that reads only what the employee may already read inside the app, calculates with fixed rules and publishes a structured brief. External providers (PRs 2–6) stay disabled; no fake connector data is ever used for a brief.

Constraints that shaped it: the served model has a 4,096-token context; recommendations must never look verified; access must hold at publication, replay, citation and recalculation; the app is read-only and advisory.

## Decision

### A run kind, not a new agent

`report_runs.kind = 'consultant'` (migration 0033 widens the kind and chat-handler checks), executed by the existing `ReportRunner` as one more LangGraph `ReportWorkflow` (`backend/app/consultant/workflow.py`). It inherits run rows, job claim, SSE events and replay, cancellation, typed model failures, audit and chat history. Pack: `consultant` (added by 0032, off by default). Chat: `mode="consultant"` is explicit only; automatic routing never chooses it.

### Bounded graph

| Node | Stage | Model |
|---|---|---|
| `prepare` | run row, pack check, served-model check (a failed check is recorded and the rules continue alone) | — |
| `understand` | `read_frame`: objective, decision type, alternatives, costed assumptions (`Decimal`, currency, scale), discount %, free months, term, multi-year, required inputs. One optional model call may reword the objective and propose searches; anything with a digit or an alternative not grounded in the question is dropped. One clarification only when the answer would change the decision (discount with no size, no decision named, money without a currency, mixed currencies) | 1 small call, optional |
| `plan` | server capability registry: `documents` (eligible-ID retrieval), `policies` (the same retrieval with policy terms, policy-shaped questions only), `sales` (the verified sales analysis, historical questions only). Each needs the employee's chosen source and the tenant's pack. The model plans nothing; connectors are `not_requested` until PRs 2–6 | — |
| `retrieve` | reuses `DocumentAnswerWorkflow.retrieve` (eligible IDs → Qdrant → `can_read` per document) and `ReportWorkflow._analyse_one` (`authorize_dataset`, restricted SQL, stored evidence). Passages become evidence items: exact line, offsets inside the canonical text, amounts, percents, dates, approval tier rows, status words, tax basis, effective date, retrieval time, authorization epoch | — |
| `analyse` | `reconcile` (value, currency, status, tax and stale conflicts), then `decide`: hard constraints before preferences, `Decimal` calculations (`calc.py`), approval tier, missing inputs, status and a rule recommendation | — |
| `judge`, `review` | optional model wording of the recommendation and trade-offs, then counterarguments, risks and reconsider-if. Validated: JSON only, evidence/calculation IDs must exist, no number outside the data block, the preferred option must satisfy every hard constraint and match the rules when only one option does, nothing preferred when evidence is insufficient. One repair each, then the rule text stands | 2 calls (+1 repair each) |
| `compose` | typed `Brief` (pydantic, `extra=forbid`); on a validation error, a fallback brief with only facts, calculations and missing items | — |
| `translate` | Arabic question: the brief's own sentences through the existing `to_arabic` (all or nothing, numbers, months, quarters and negation checked). Quotes are never translated | 1 call (+repair) |
| `publish` | lock, cancel check, pack check, every cited document readable and not deleted, dataset authorized; `answer_sources` rows; events | — |

No model text is streamed before the brief is validated; progress is fixed status labels ("Understanding your business decision", "Checking company policies", "Retrieving authorized evidence", "Comparing alternatives", "Calculating financial impact", "Reviewing risks", "Preparing your recommendation").

### Status rules (code, not model)

- `clarify`: one question, nothing retrieved.
- `insufficient_evidence`: no usable evidence and no costed assumption; or an investment question lacks expected revenue, total costs or market demand; or a policy question has no matching policy tier.
- `recommend`: exactly one costed option satisfies the hard constraints, its cost is evidence (not only the employee's figure), nothing is missing and nothing conflicts.
- `conditional`: everything else. A preferred option exists only when exactly one costed option is feasible.

### Statement kinds

`verified_fact` (exact quote or verified query result), `calculated` (inputs, formula, units, rounding, refs), `user_assumption` (the employee's figure), `rule_judgment`, `model_judgment`, `missing`. The recommendation is always `rule_judgment` or `model_judgment`; the schema refuses `verified_fact` there. `authored_by` says whether the model's wording passed validation.

### Calculations

`calc.py`: budget variance, remaining budget, savings, percent change, what-if scaling, margin, break-even, free months as a discount. `Decimal` only (floats refused), ROUND_HALF_EVEN to 0.01 for money and 0.1 for percent, applied to the result only; currencies are never mixed (`CurrencyMismatch`). Every calculation keeps its inputs with evidence or assumption refs. The model never does arithmetic.

### Access

`content_decision` gains a consultant branch: owner only, pack on, the dataset authorized when sales figures were used (and any uploaded files behind them), and every cited document readable and not deleted. One lost source hides the whole brief (replay, citations, recalculation), because the recommendation was derived from it. Coverage words (`none`, `complete`, `unavailable`, `not_requested`) never tell a forbidden document from a missing one, and a denied dataset reads `none`.

### Recalculation

`POST /api/v1/consultant/runs/{id}/recalculate` creates a new consultant run with the parent's question and structured input plus `overrides` (assumption id → value). Evidence is retrieved and authorized again; only the employee's figures change. The parent must be the caller's own published, still-readable brief (else 404). The new turn is saved after the parent in the same conversation; `consultant_requests.parent_run_id` links them.

### Storage

Migration 0033: `consultant_requests(run_id, tenant_id, owner_user_id, request jsonb ≤ 16 KiB, parent_run_id, created_at)`, RLS tenant isolation plus a restrictive owner policy; `SELECT, INSERT` for the app role. Downgrade drops the table, deletes consultant turns and runs, and restores the checks.

### Web and desktop

A **Consultant** switch beside the sources picker (shown only when the tenant has the pack on) with source checkboxes. `DecisionBrief.tsx` renders the brief in contract order with kind badges, an options table, expandable calculations, citations into the existing sources panel, editable assumptions with **Recalculate**, Arabic (RTL, quotes kept in English) and both themes. The desktop app shares the bundle.

## Alternatives rejected

- **A planner or tool-calling agent.** The context is 4,096 tokens and every call would still have to be validated against the same registry; fixed rules choose the reads.
- **Model-written briefs.** The model only words judgment inside a validated JSON shape; code assembles every fact, number and status.
- **Scores, probabilities, weights.** Not invented. Weighted ranking would need criteria and weights from the employee; not offered in PR 1.
- **Hiding only the lost citation.** The recommendation depends on all of its sources, so the whole brief is withheld.

## Consequences

- The consultant is as good as the evidence the employee can read; it says what is missing instead of filling gaps.
- Policy tier reading depends on a table shape (`Above X% up to Y% | approver`); other shapes are reported as missing policy evidence.
- Sales comparisons use the verified report's measures (net sales, orders) and the periods the question names, or the last two quarters the data covers (data ends 30 June 2026). The brief names causes as missing; it never states why figures changed.
- Provider decision recorded here: public web search uses **Tavily** (PR 6), not Brave. Until PR 6 the settings refuse a Tavily key file for the Brave adapter, so the Tavily credential is never sent to Brave.
- Live evaluation (17 Dec 2026, Qwen3-8B, evidence in `docs/evidence/pr1-consultant/`): the model's review is accepted in 4 of 6 scenarios. The rest fall back to the rules' text because the model cited evidence ids that were not in the data block. Briefs take about 30–65 s.
- Retrieval may add exact but loosely related facts (a policy version line, or Riyadh facts in an unrelated investment question). They are documents the user may open, not leaks, but a relevance filter is follow-up work.
- The model may prefer an option whose cost is unknown (the Egyptian Arabic run preferred "open now"). The status stays conditional, and the brief labels this as judgment and lists the missing costs, but the preference itself is not checked against costs.
