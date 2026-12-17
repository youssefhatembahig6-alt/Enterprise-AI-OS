# ADR 1002 — AI Business Consultant on internal evidence (PR 1)

Status: accepted for PR 1, 17 December 2026; revised the same day after the Codex review of `ef808bd` (see "Review corrections" below). Builds on [ADR 1001](1001-consultant-integrations-foundation.md). Contract: [contracts/consultant.md](../contracts/consultant.md). Runbook: [runbooks/consultant-integrations.md](../runbooks/consultant-integrations.md). Checklist: [consultant/milestones.md](../consultant/milestones.md).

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
| `retrieve` | reuses `DocumentAnswerWorkflow.retrieve` (eligible IDs → Qdrant → `can_read` per document) and `ReportWorkflow._analyse_one` (`authorize_dataset`, restricted SQL, stored evidence). Passages become evidence items only when relevant (below): exact line, offsets inside the canonical text, amounts, percents, dates, approval tier rows, status (approved, proposed, draft; a line inherits its document's `Status:`), nature (target or actual), tax basis, effective date, retrieval time, authorization epoch | — |
| `analyse` | `reconcile` (currency, status, target, tax, stale and not-yet-effective conflicts), then `decide`: the binding budget, three-state feasibility, `Decimal` calculations (`calc.py`), the approval tier of the policy version in force, missing inputs, and the typed `Decision` (status, action, preferred option, evidence basis) | — |
| `explain` | one optional model call that explains and reviews the decision already made: per-option advantages, disadvantages and uncertainties, risks, counterarguments, next steps. Strict typed schema (`Explanation`, no extra keys, bounded sizes). With `CONSULTANT_CONSTRAINED_DECODING=true` the schema (valid option names and ids as enums) is also sent as `response_format`; an engine that refuses it is asked once more without. Off by default: on the served vLLM it made generation 4–7× slower (below). A reply of the wrong shape is refused whole. Otherwise each sentence is checked on its own: it must name an option and cite ids that are in the data block, and pass `guard` (below). A failing sentence is left out and recorded in `stats.rejections`, and only passing sentences are published. One repair when nothing passes, then the rules' brief stands without model text | 1 call (+1 repair) |
| `compose` | typed `Brief` written from the `Decision` (`render.py`: every decision-critical sentence in English and Arabic), model text only as labelled judgment, then `check_brief` | — |
| `translate` | Arabic question: the decision-critical Arabic is already the rules' own (no model). The model translates only the employee's names and the model's own sentences; each must keep the concepts and direction of its English and add no figure, else it is left out. `check_brief` again | 1 call (+repair) |
| `publish` | `check_brief` once more, then lock, cancel check, pack check, every cited document readable and not deleted, dataset authorized; `answer_sources` rows; events | — |

No model text is streamed before the brief is validated; progress is fixed status labels ("Understanding your business decision", "Checking company policies", "Retrieving authorized evidence", "Comparing alternatives", "Calculating financial impact", "Reviewing risks", "Preparing your recommendation").

### The decision is typed and authoritative (code, not model)

`decide` returns a `Decision`: `status`, `action`, `preferred`, `basis`, the budget's role, the options that fit (with headroom) and that exceed it (with the excess), the options whose feasibility is unknown, a deferral option to pause on, and the policy approver. The brief's recommendation (`kind: rule_judgment`) is rendered from it; the model has no field that could set or change any of these.

**Feasibility has three states.** `feasible` or `infeasible` only when the option's cost and the binding budget are known in one currency (its budget calculation is the proof); otherwise `unknown`. Unknown never counts as feasible and is never preferred.

**Actions.**

| Action | When | Preference |
|---|---|---|
| `select` | exactly one option is feasible and its basis is complete (cost ref, budget ref, variance calculation) | that option |
| `compare` | several options are feasible | none: the brief says the evidence does not show which is better |
| `replan` | costed options exist and none fits | none: the variances are shown; take the decision back to the budget owner or re-plan. A deferral option with unknown cost is named as an interim pause, never as the better choice |
| `unbudgeted` | costed options but no binding budget (none found, or documents disagree and approval status and effective dates do not settle it) | none; the missing item asks which budget applies |
| `seek_approval` / `not_permitted` | a policy tier matched | none; approval is not profitability |
| `investigate` | verified sales figures, a historical question | none; causes are listed as missing |
| `gather` | insufficient evidence | none |

**Status.** `clarify` (one question, nothing retrieved); `insufficient_evidence` (no usable evidence, an investment without revenue, costs or demand, or a policy question without its policy); `recommend` only for `select` with an official budget, an evidence-sourced cost, nothing missing and no conflict; otherwise `conditional`.

**Budgets.** The binding budget is the official one in the documents, chosen by `choose_budget` from approved evidence only (see *Financial authority* below). A target is never a budget. A budget the employee states binds only when no official budget exists (labelled "your budget figure (not a verified record)", never `recommend`). Next to an official budget, the employee's budget and any "if the budget changed by x%" are scenarios: their variances are calculated, shown under **Scenarios** and kept out of `financial_impact` and the decision. `constraints[]` lists the official and hypothetical values side by side.

**Policies.** When several versions of a policy are retrieved, the version with the latest effective date that is not in the future is used and the others are reported; versions that cannot be ordered are an unresolved conflict and no tier is applied.

### Financial authority (`authority.py`)

Every amount on every budget line is a candidate (`Figure`), with its own evidence id, role, authority, dates and scope. Nothing is collapsed to a document's first figure, and retrieval order never decides.

- **Authority.** `approved`, `proposed`, `pending`, `draft`, `rejected`, `cancelled`, `revoked`, `superseded` or `unknown`, read from the clause, else the line, else the document. Negative and withdrawn states are tested before approval, so "approved" inside "not approved", "approval pending", "previously approved but revoked" or "approval withdrawn" never reads as a current approval. English and Arabic (Arabic diacritics ignored).
- **Where a document states it.** Its `Status:` line, else a sentence in which a deciding body (board, committee, management, executive...) approves, rejects or revokes, when all such sentences agree. Retrieval returns chunks, so the workflow also reads the opening chunks of each retrieved document (same document, version and generation, so the same permission) and applies that status to the document's budget lines.
- **Dates.** Approval date, effective date and expiry are read separately from the evaluation date (`today`, passed explicitly in tests). A figure binds only when it is approved, its approval is dated no later than `today`, and it has not expired. An approval given today for a project or period that starts later still binds (the Riyadh office, approved 18 November 2026 for Q2 2027); an approval dated after today does not.
- **Role.** `historical` (original, previous, "revised from"), `revised`, `component` (of which, including, allocations, or amounts on the line that add up to another) and `budget`. Historical and component amounts never bind.
- **What does not bind.** Proposed, pending, draft and future-dated figures can only be a scenario ("the proposed budget (not approved)"), shown under **Scenarios**. Rejected, cancelled, revoked, superseded and expired figures give no authority and are only evidence. Unknown never becomes approved. Each is listed as a conflict with the reason, in English and Arabic.
- **Several binding figures.** Identical amounts are one. Different amounts are narrowed only by a rule the evidence supports: an explicitly revised figure; the figure about the decision's subject when the others are about something else (another department, project or period); the latest dated approval. Otherwise the conflict is unresolved and no option is preferred. Binding figures in different currencies are never combined.
- **Policies** follow the same rules: a proposed, pending, draft, rejected, cancelled, revoked or superseded policy, one approved or effective after today, or an expired one, is not applied and is listed; the latest version in force is used; versions that still disagree apply no tier. A policy with no status line is a published policy and applies.

### Verification of the whole brief

`check_brief(brief, decision)` re-derives every decision-critical part and refuses the brief on any difference: status, action and basis; the recommendation text equal to the rendered one (English and Arabic); exactly the decided option flagged as preferred; each option's feasibility, cost and budget result equal to its own variance calculation (so a correct number can never sit on the wrong option); amounts in the recommendation only from calculations; every model sentence passing `guard`; every rule sentence's Arabic equal to the rules' Arabic; every translated model sentence passing the translation checks. It runs after composing, after translating and before publishing. A brief that fails is recomposed without model text; if the rules' own brief failed, the run would fail rather than publish.

### What model text may say (`guard.py`)

Model sentences explain; they never conclude. A sentence is refused when it contains a figure, currency or percentage, or a decision-critical concept: budget fit (afford, within budget, exceed…), cost comparison, approval, profitability, compliance or permission, completion, feasibility, or a directive (recommend, choose, go with…). The concept lists are bilingual (English, Modern Standard and Egyptian Arabic) and check text the model wrote; they do not make the decision, so a sentence they miss can add colour but cannot change the status, preference, feasibility or any amount. A point about one option may not name another option. A sentence about a measure the rules calculated may not state the opposite direction. A translation may not add or drop a concept, change a direction or add a figure.

### Relevance

A passage counts only when it shares a distinguishing word with the question (four letters or more; not the company's own name; with three or more documents, not a word all of them contain). In a document about the subject (its title or first heading names it, or it names it at least three times) its key lines are kept: labelled fields, amounts, percentages, dates, status and policy tiers. In any other document only the lines that name the subject are kept. Near-duplicate lines (same figures, word overlap ≥ 0.8) are kept once; lines that disagree are all kept.

### Statement kinds

`verified_fact` (exact quote or verified query result), `calculated` (inputs, formula, units, rounding, refs), `user_assumption` (the employee's figure), `rule_judgment`, `model_judgment`, `missing`. The recommendation is always `rule_judgment` or `model_judgment`; the schema refuses `verified_fact` there. `authored_by` says whether the model's wording passed validation.

### Calculations

`calc.py`: budget variance, remaining budget, savings, percent change, what-if scaling, margin, break-even, free months as a discount. `Decimal` only (floats refused), ROUND_HALF_EVEN to 0.01 for money and 0.1 for percent, applied to the result only; currencies are never mixed (`CurrencyMismatch`). Every calculation keeps its inputs with evidence or assumption refs. The model never does arithmetic.

### Access

`content_decision` gains a consultant branch: owner only, pack on, the dataset authorized when sales figures were used (and any uploaded files behind them), and every cited document readable and not deleted. One lost source hides the whole brief (replay, citations, recalculation), because the recommendation was derived from it. Coverage words (`none`, `complete`, `unavailable`, `not_requested`) never tell a forbidden document from a missing one, and a denied dataset reads `none`.

### Recalculation

`POST /api/v1/consultant/runs/{id}/recalculate` creates a new consultant run with the parent's question and structured input plus `overrides` (assumption id → value). Evidence is retrieved and authorized again; only the employee's figures change. The parent must be the caller's own published, still-readable brief (else 404). The new turn is saved after the parent in the same conversation; `consultant_requests.parent_run_id` links them.

### Storage

Migration 0033: `consultant_requests(run_id, tenant_id, owner_user_id, request jsonb ≤ 16 KiB, parent_run_id, created_at)`, RLS tenant isolation plus a restrictive owner policy; `SELECT, INSERT` for the app role. The downgrade is destructive for consultant records only: it deletes consultant runs (with their events, jobs, answer sources and chat turns) and the table, then restores the checks. Tested on an isolated database to leave every other table unchanged, and to re-upgrade cleanly. The preferred rollback is switching the pack off; the runbook gives the backup and restore steps for a downgrade.

### Web and desktop

A **Consultant** switch beside the sources picker (shown only when the tenant has the pack on) with source checkboxes. `DecisionBrief.tsx` renders the brief in contract order with kind badges, an options table (budget state: within budget, over budget or not known), per-option trade-offs with advantage, disadvantage and uncertainty labels, the budgets used (official, or a hypothetical or proposed one marked "scenario only, not the company's budget"), scenarios, expandable calculations (scenario ones tagged), evidence notes for proposed, pending, draft, rejected, cancelled, revoked or superseded sources, citations into the existing sources panel, editable assumptions with **Recalculate**, Arabic (RTL, quotes kept in English) and both themes. The desktop app shares the bundle.

## Alternatives rejected

- **A planner or tool-calling agent.** The context is 4,096 tokens and every call would still have to be validated against the same registry; fixed rules choose the reads.
- **Model-written briefs, or a model-written recommendation checked afterwards.** The first version let the model word the recommendation and checked only that its numbers appeared somewhere; the review showed it could then contradict the preferred option. The recommendation is now rendered from typed fields and the model only explains.
- **Keyword lists or prompt instructions as the safeguard.** Prompts and the concept lists only reduce rejected replies; correctness comes from the typed decision, deterministic rendering and `check_brief`.
- **Scores, probabilities, weights.** Not invented. Weighted ranking would need criteria and weights from the employee; not offered in PR 1.
- **Hiding only the lost citation.** The recommendation depends on all of its sources, so the whole brief is withheld.

## Review corrections (Codex review of `ef808bd`)

| Finding | Root cause | Correction |
|---|---|---|
| A brief said "Choose full expansion. It is within budget." while preferring phased recruitment | the model's free text became the recommendation; only the presence of numbers was checked | the recommendation is rendered from the typed `Decision`; the model's reply has no recommendation or preference field (extra keys are refused); `check_brief` compares the published text, Arabic included, with the decision |
| "Postpone" was preferred with its cost unknown | feasibility was `bool | None` and eligibility tested `feasible is not False`, so unknown counted; when the rules had no preference the model's was used | three states; only a feasible option with a complete evidence basis is preferred; `replan` names a pause as an interim step only |
| `{"recommendation":"Wait","tradeoffs":{"option":"A"}}` raised `KeyError` | replies were read with loose `dict.get` and slicing | strict pydantic models for the question reading and the explanation, a size limit before parsing, one repair, then the rules' brief; no exception reaches the run |
| The first budget found was used; the employee's budget could replace the official one | `_budget` took the first match | approved over proposed, then the latest effective date, else an unresolved conflict that blocks preference; the employee's budget is a scenario next to an official one |
| Loosely related lines were cited | any line with a number or date scored | document-level relevance, key lines only from documents about the subject, near-duplicate removal |
| Arabic runs could disagree with English ones | the Arabic was a translation of model text | the decision-critical Arabic is written by the rules from the same decision; only names and model sentences are translated, under checks |
| Review replies cited ids outside the data block, and most replies were refused | a large data block, two calls, and a reply refused whole for one bad sentence | one smaller call with the valid ids listed, fewer facts in the block, the exact reply shape in the prompt as compact one-line JSON (pretty-printed replies ran out of tokens), and each failing sentence left out on its own (a reply of the wrong shape is still refused whole). Constrained decoding was measured and left off by default: 2.5 against 19 tokens/s for the question reading, 5.5 against 13.7 for the explanation (17 Dec 2026, Qwen3-8B-AWQ) |

Regression tests: `backend/tests/unit/test_consultant_decisions.py` and the updated `test_consultant_rules.py` and `tests/integration/test_consultant.py`.

## Second review corrections (Codex review of `f36a092`)

| Finding | Root cause | Correction |
|---|---|---|
| A proposed or rejected EUR 500,000 was called "the approved budget" and the conveyor was preferred | a single budget figure was official whatever its status; the status reader matched "approved" anywhere and ranked unknown above proposed | explicit authority with negation; only approved figures bind; proposals are scenarios; rejected, revoked, cancelled and superseded give no authority; unknown never binds |
| An approval dated 1 October 2027 bound a decision on 17 December 2026 | dates were read but not compared with the evaluation date for budgets; the approval date was mixed with the effective date | approval, effective and expiry dates are separate; future approvals and expired figures do not bind; the evaluation date is explicit |
| Two approved figures in one document: the first was used | one figure per document, the first relevant amount | every amount is a candidate with its role and scope; precedence only from revision, subject scope or a later approval; otherwise unresolved, no preference |
| Policies | the in-force check ran only when versions differed and ignored status | the same authority and date rules for policy versions |
| An Arabic question lost its amounts (found in the live run) | after translation, "600,000 euros" was not read as money; only codes and symbols were | currency names after an amount are read (euros, US dollars, Saudi or Qatari riyals, dirhams, Egyptian pounds, pounds sterling, Kuwaiti dinars); a bare "pounds" is not guessed |

Regression tests: `backend/tests/unit/test_consultant_authority.py` (the reproduction, negation, every status, dates with an explicit clock, the ten in-document cases in both orders, shuffled evidence, your budget, policies, Arabic) and `test_budget_authority_comes_from_the_documents_own_status` in the integration tests (status and budget in different chunks).

## Consequences

- The consultant is as good as the evidence the employee can read; it says what is missing instead of filling gaps.
- The decision never depends on the model: with the model unavailable the brief is the same, minus the labelled explanation.
- Policy tier reading depends on a table shape (`Above X% up to Y% | approver`); other shapes are reported as missing policy evidence.
- Sales comparisons use the verified report's measures (net sales, orders) and the periods the question names, or the last two quarters the data covers (data ends 30 June 2026). The brief names causes as missing; it never states why figures changed.
- Provider decision recorded here: public web search uses **Tavily** (PR 6), not Brave. Until PR 6 the settings refuse a Tavily key file for the Brave adapter, so the Tavily credential is never sent to Brave.
- Relevance is lexical. A document about the subject that never names it in its title, first heading or three times in its text contributes only the lines that name the subject.
- The concept lists that screen model sentences are finite. A paraphrase they miss is still only labelled judgment and cannot alter the decision, figures or feasibility; the strict schema and rendering carry correctness.
- Budget lines are recognised by the word "budget" with an amount; a spending limit phrased otherwise is not found and the brief asks for it.
- Authority, roles and scope are read from wording, in English and Arabic. Wording they do not recognise leaves a figure `unknown` (it does not bind) or two figures in conflict (no preference): the failure is toward caution, never toward approval. Scope is lexical; two budgets for differently named parts of the same subject are treated as a conflict.
- A document's status is read from its opening chunks; a status stated only deep inside a long document, in a chunk that was not retrieved, is not seen and the budget does not bind.
- Live evaluation results and stage timings are in `docs/evidence/pr1-consultant/`.
