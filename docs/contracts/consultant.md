# Consultant mode contract (PR 1)

Decisions: [ADR 1002](../adr/1002-consultant-internal-evidence.md). Shared run, event and replay rules: [reports.md](reports.md). Schema: [openapi.json](../openapi.json).

## Requests

`POST /api/v1/chat` with `mode: "consultant"`. Everything else in the body works as for other modes (`client_request_id`, `conversation_id`, `quote`). `sources` must be `company` (the default). Optional structured input:

```json
{
  "question": "Should NileTech continue with the Riyadh expansion, phase recruitment or postpone the project? Full expansion: USD 1,950,000. Phased expansion: USD 1,720,000.",
  "mode": "consultant",
  "consultant": {
    "alternatives": ["continue", "phase recruitment", "postpone"],
    "constraints": ["stay within the approved budget"],
    "horizon": "18 months",
    "sources": ["documents", "policies", "sales_reports"],
    "assumptions": [{"label": "Full expansion", "value": "1950000", "unit": "money", "currency": "USD"}]
  }
}
```

Limits: ≤5 alternatives, ≤6 constraints, ≤8 assumptions, labels ≤120 characters, `currency` three capital letters, `value` a decimal (sent as a string; floats are converted through their text). `consultant` with another mode, or consultant mode with `sources: "drive"`, is `422 invalid_request`. The tenant's `consultant` pack must be on (`403 capability_disabled` otherwise). An Arabic or Egyptian Arabic question is read into English first by the existing translator; an unreadable one gets the usual clarifying reply.

`POST /api/v1/consultant/runs/{run_id}/recalculate` `{"changes": [{"id": "a2", "value": "1850000"}], "client_request_id"?: "…"}` → `202 {"run_id", "conversation_id"}`. Creates a new consultant run with the same question and input and the changed assumption values; stream it with `GET /api/v1/runs/{id}/events`. `404 not_found` when the parent is not the caller's, not a published consultant brief or no longer readable; `422` for an assumption id the brief does not have. Idempotent on `client_request_id`.

## Events

Status labels, in order (each `completed` once): `consult_understand` "Understanding your business decision", `consult_policies` "Checking company policies" (policy questions), `consult_evidence` "Retrieving authorized evidence", `consult_compare` "Comparing alternatives", `consult_calculate` "Calculating financial impact", `consult_review` "Reviewing risks", `consult_brief` "Preparing your recommendation", then `publication`. Arabic questions add `translation` and, when the translation of names and model sentences passed, `answer_translation`.

The run's `stats.timings` holds seconds per stage: `prepare`, `understand`, `plan`, `retrieve`, `retrieve_documents`, `retrieve_policies`, `sql_analysis`, `analyse`, `explain`, `compose`, `translate`, `verification`, `publish` and `total` (stages that did not run are absent).

After validation and the access recheck, in this order: one `token` `{"part": "brief", "message_id", "brief": Brief}`; one `citation` per cited document passage (the document citation shape plus `evidence_id`); `done` with `verification.label = "consultant_brief_facts_verified_judgment_unverified"` and `verification.authored_by`. Replay re-authorizes the token, citations and done exactly as for document answers.

## What a question asks for

Fixed rules (`app/consultant/intent.py`, English and Arabic) read one operation from the employee's words, apart from the business category in `decision_type`, plus secondary requests in `also` (advice, explanation, ranking, comparison, policy_check). The model never sets or changes it.

| `operation` | Reads, when selected and allowed | Leads with |
|---|---|---|
| `figure` | the structured source that holds the measure, else documents | value, unit and coverage |
| `ranking` | overdue records or sales | the order and its criterion |
| `comparison` | the sales periods, or the source named | both sides and the checked change |
| `policy_check` | policies and documents | the approval tier, or that it is unresolved |
| `choice` | all selected evidence; a budget only when money is committed | the option preferred, or the comparison |
| `explanation` | the observation and the documents | the change, and that it is not a cause |
| `scenario` | all selected evidence; a budget only when money is committed | bounded advice and what is missing |
| `source_summary` | the sources named, else everything selected | what each source returned, or that it was unavailable |
| `clarify` | nothing | one question |

Options come only from a real choice in the question or from the structured `alternatives`. A reason, a trailing request ("and why"), a date, an amount, a quantity or a bare negation is not an option, and a figure per unit ("cost per hire") is an assumption, not an option. A cost table in a connected document prices options, or adds its own, only when the document's title names the subject of the question. When the rules see a choice but cannot read its options, the model may name at least two, each entirely in the question's own words.

Not calculated in briefs yet, and then named in `missing` instead of being replaced by something else: a ranking or share of sales, amounts outstanding in the company's own sales records, a percentage of invoices, the overdue part of the open amount, invoiced against settled totals, figures for Odoo sales orders, sales against a target, and dates that cannot be read as the periods asked for.

Model calls: none for a settled factual question without "why" or "what should we do"; one explanation otherwise; one more to read an unsettled question; at most one repair of the explanation. An Arabic brief adds one translation only when it has names or model sentences to translate.

## Brief

| Field | Meaning |
|---|---|
| `status` | `recommend`, `conditional`, `insufficient_evidence`, `clarify` |
| `objective`, `decision_type`, `as_of`, `language` | `decision_type` ∈ policy, historical, financial, strategic, operational |
| `operation`, `also` | what was asked (above). Optional: null and empty in briefs published before it existed |
| `recommendation` | `{text, kind: rule_judgment, action, basis[], preferred_option}`; null when `clarify`. Written by the rules from the typed decision. `action` ∈ select, compare, replan, unbudgeted, seek_approval, not_permitted, investigate, gather, facts_only. `basis` is `[cost ref, budget ref, variance calculation id]` when an option is preferred, the ids behind the lead in a factual brief, else empty. A factual brief has no options, no constraints and no "commit" wording: its `status` is `conditional` with `facts_only` or `investigate`, or `insufficient_evidence` with `gather` when nothing was found. (`model_judgment` stays in the schema for briefs published before the review corrections.) |
| `clarification` | the one question, when `clarify` |
| `facts[]`, `risks[]`, `counterarguments[]`, `next_steps[]`, `reconsider_if[]`, `scenarios[]` | statements `{text, kind, evidence_ids[], calculation_ids[], aspect?}`; `aspect` (advantage, disadvantage, uncertainty) on model points about an option. `scenarios` are calculations with the employee's hypothetical budget, never used for the decision |
| `options[]` | `{name, feasibility: feasible \| infeasible \| unknown, feasible (true, false or null, kept for older clients), reason, reason_calc, cost, cost_ref, tradeoffs[], preferred}`; `reason_calc` is the option's own budget calculation |
| `constraints[]` | `{role: official \| assumption \| hypothetical, label, shown, ref}`: the binding budget (official, or the employee's figure when no official one exists) and a hypothetical one shown as a scenario |
| `calculations[]` | `{id k1…, kind, label, formula, inputs[{label, value, unit, currency, ref, shown}], result, shown, unit, currency, rounding, notes[], refs[]}` |
| `financial_impact[]` | ids of money calculations used for the decision (scenario calculations excluded) |
| `assumptions[]` | `{id a1…, label, value, unit, currency, origin, change, kind: "user_assumption"}` |
| `missing[]` | what management must provide |
| `conflicts[]` | `{kind: currency \| period \| value \| status \| duplicate \| tax \| stale \| target, text, evidence_ids[]}` |
| `coverage[]` | `{source: documents \| policies \| sales_reports \| connectors, state: complete \| partial \| none \| not_requested \| unavailable}`; never distinguishes forbidden from absent. `not_requested`: not selected, or not needed for what was asked. `unavailable` also covers sales records a question needs but the brief cannot calculate with yet, whoever asks |
| `evidence[]` | `{id e1…, source_type: document \| policy \| sql_report \| user_assumption, title, citation_id, quote, facts{}, effective_date, retrieved_at, authorization, completeness, freshness, verification: exact_quote \| verified_query \| user_supplied, status: approved \| proposed \| pending \| draft \| rejected \| cancelled \| revoked \| superseded \| unknown, nature: target \| actual \| unknown}` |
| `authored_by` | `rules`, or `model` when the model's explanation passed validation and appears in the brief |
| `arabic` | `{"recommendation/text": "…", "options/0/name": "…", "missing/0": "…", …}` for an Arabic question. Rule sentences (recommendation, budget results, calculations, missing items, conflicts, counterarguments and next steps from the rules) are written in Arabic by the rules; option names, assumption labels and model sentences appear only when their translation passed its checks. Quotes are never translated |

Statement kinds: `verified_fact`, `calculated`, `user_assumption`, `rule_judgment`, `model_judgment`, `missing`. A recommendation can never be `verified_fact`.

## Access

Owner only. Replay, citations, `GET /runs/{id}` result and recalculation need, at the time of the request: the `consultant` pack on; every cited document readable and not deleted; the sales dataset authorized when the brief used sales figures. Otherwise the brief is hidden as a whole, with the same `404`/`access_revoked` answers as other kinds. Read-only: no emails, tasks, approvals or record changes; a consultant run cannot be an email source.
