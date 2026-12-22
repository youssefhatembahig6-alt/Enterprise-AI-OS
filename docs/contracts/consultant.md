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

Fixed rules (`app/consultant/intent.py`, English and Arabic) read one operation from the employee's words, apart from the business category in `decision_type`, plus secondary requests in `also` (advice, explanation, ranking, comparison, policy_check). The first request decides: an introduction ("show me", "list", "اعرض") is not a summary, and a later request ("… and who should we call first") does not change the first one. The model never sets or changes it.

| `operation` | Reads, when selected and allowed | Leads with |
|---|---|---|
| `figure` | the structured source that holds the measure asked for, else documents and Google Docs | value, unit and coverage, or that no verified figure was found |
| `ranking` | overdue records or sales | the order and its criterion, or that this order is not worked out |
| `comparison` | the sales periods, or the source named | both sides and the checked change |
| `policy_check` | policies and documents | the approval tier, or that it is unresolved |
| `choice` | all selected evidence; a budget only when money is committed | the option preferred, or the comparison |
| `explanation` | the observation and the documents | the change, and that it is not a cause |
| `scenario` | all selected evidence; a budget only when money is committed | bounded advice and what is missing |
| `source_summary` | the sources named; for a subject, the written sources, Jira and Slack; for a general question, everything selected | what each source returned, or that it was unavailable |
| `clarify` | nothing | one question |

A source is not evidence because it was selected (`app/consultant/asked.py`). Open Odoo invoices answer only what customers owe the company, all of them together; sales records answer only the company's net sales and order count for a period; Jira answers questions about issues. A question about spending, a budget, profit, cash, staff numbers, an average or what the company owes others reads documents and Google Docs only, and is answered only by a passage that states that measure, with a number, for the same subject. Document passages that do not mention the subject are left out of such an answer (the measure itself is not a subject), unless the question names the documents. For a factual question that names neither the source nor its issues, Jira issues, Slack messages and Google Docs passages that do not mention the subject are left out, and a source with nothing left has the state `none`. A decision still weighs every selected source.

Invoices are ordered by days overdue only when the question asks for that, or for a plain priority ("who first"). An order by amount, by customer or in reverse is declined.

Dates (`app/consultant/dates.py`): only a month, quarter, half or range written with its year is read, at most two of them. "In May", "last month", "the first quarter", "since Q1 2026" or a weekday is reported as not read, no query runs, and no other period is shown. A question without dates gets the last two quarters of the data, and says so.

Options come only from a real choice in the question or from the structured `alternatives`. A reason, a trailing request ("and why"), a date, an amount, a quantity or a bare negation is not an option, and a figure per unit ("cost per hire") is an assumption, not an option. The costs of one step ("construction", "equipment") are never options either: each is checked against the budget by itself, a part over the budget is said, and otherwise the total cost is named as missing, because parts are not added up. An amount is read the same way whether its purpose comes before it, after it, in the typed `assumptions` or in Arabic, and an amount whose purpose is not clear is still a cost the employee gave. The plans priced in a document never replace or join costs given in the question; they are used only when the employee gave none, or to price a named option that has no figure.

Whose cost a figure is, is settled first (`app/consultant/subjects.py`), from the words that tell two things of one kind apart and never from the noun they share: "Cairo depot" says nothing about "open the Aswan depot". A figure for another place, client or project is listed among the employee's figures as not used, and changes nothing else. One that may be for the thing asked about under another name (a near spelling, a description, a name in the other script, "Cairo and Aswan depots", a place name on its own) is not used either, and `missing[]` asks what it is for. The same holds for the rows of a cost table and with or without "the". Two places that the question itself compares each keep their own figures. For an Arabic question this is read from the names that the employee wrote, found again by their amounts, and not from the translation, which can put one place for another; a recalculation reads them from the first question.

A translation can also keep every amount and swap the names beside them, so an unchanged set of amounts proves nothing. For an Arabic question, each figure is placed with an alternative twice, in the English reading and in the employee's own words (`app/consultant/owners.py`), by a word that both names share, by names that sound alike in the two scripts, or by the order in which the question names the alternatives. When the two differ, nothing is repaired: no option is feasible or preferred, no remaining budget, saving or scenario is worked out, no document prices an option, and the brief names the amounts and asks which option each one is for. A recalculation is checked in the same way. Where nothing but the translation says what a preferred option is called in English, the English recommendation adds the employee's own Arabic name, and the Arabic brief always uses that name when the model's differs.

Figures that contradict each other settle nothing. A total is not used while another figure for the same cost differs from it, larger or smaller ("Total depot cost" and "Depot cost" both say what all of the depot costs), while a part of it is larger than it, or while its parts do not all fit in it (that check is the only place where parts are added; the sum is neither shown nor used as a cost). Then the option is `unknown`, unless even the lowest figure for all of it is over the budget; the recommendation and `missing[]` name every contradicting figure; no option is preferred, and no remaining budget, saving or scenario is worked out from it. "Original" and "current", "low" and "high", "best case" and "worst case", or what two people say, are figures for one cost, not parts or options. A smaller amount that is named after a part, or that is one line of a list which comes to the total, is not another figure for it. When it is not clear which of the two an amount is, the brief says so and asks. A total whose parts fit in it stays usable. Amounts in another currency, or paid per month, are never compared with it. A document that gives a different cost from the employee's is reported as a conflict and never replaces it.

A part of a cost can show that an option is over the budget, but only its complete cost can show that it fits. An option is `unknown`, `missing[]` asks for its complete cost, and no "remaining budget", saving or scenario is worked out from it, when its only figure is for a part ("depot construction"), is open-ended ("from", "at least", "plus", "excluding"), is one of several figures for it, or when another amount in the question is not explained or something is said to be left out. While the supplied cost of one option is incomplete, no other option is preferred over it for being the only one that fits. An amount without a currency, or written out in words, is asked about before a decision is prepared. A cost label is an option only when something shows that it competes with another one (`app/consultant/alternatives.py`): the text joins them ("Delta or Orion"), both name the thing that is asked for ("Which roof …? Slate roof …, zinc roof …"), both are options, plans, sites or offers, or they are versions of one plan ("Full plan", "Phased plan"). Being asked to choose is not enough: under "Which plan …? Walls …, roof …" no option is made, nothing is compared, and the brief asks for the options and the complete cost of each. What the employee says about the costs comes before what they are called: costs that are needed together ("we need both"), are parts of one plan or lie inside another one, and figures for one plan at different times ("original", "revised", "draft"), are not alternatives, typed or not; nothing is saved by one of them, and the brief asks for the real alternatives. This holds whoever needs them ("the project requires the two plans", "each plan is compulsory") and is read in the typed Arabic as well as in the English, so a sentence that the translation drops still counts.

No list holds every way to say it, so when only their names show that costs could compete, a joint need is not what is looked for (`app/consultant/said.py`): they are options only while nothing is said beside the question and its figures, or when the employee says in so many words that one may be taken without the others ("we need only one of them"). Any other statement, understood or not, leaves the choice open, in the typed Arabic as well as in the English: no option is made, nothing is saved or left over, a cost that is over the budget by itself is still named, and the brief asks whether the items are alternatives or costs of one decision. A choice word under a "not" ("we cannot select just one") is no choice. This also asks about some real choices ("both plans have strong supporters"). Alternatives that are named ("A or B?", the `alternatives` input, a table of options in a document) need no such words, and stand unless something said contradicts them: that they are needed together, or that none may be left out. When only their names show that plans compete, the brief says that they were read as alternatives. The same holds for options that the model proposes and for the columns and rows of a document that does not list options. Revenue, savings, loans and grants are never costs. A cost table in a connected document prices options, or adds its own, only when the document's title names the subject of the question. When the rules see a choice but cannot read its options, the model may name at least two, each entirely in the question's own words.

Not calculated in briefs yet, and then named in `missing` instead of being replaced by something else: a ranking or share of sales; sales of one customer, product or region, averages and units; amounts outstanding in the company's own sales records; an order of invoices or customers by amount or by invoice date; the open amount of one customer, a period or a limit; a percentage of invoices; the overdue part of the open amount; invoiced against settled totals; figures for Odoo sales orders; an order or a filtered count of Jira issues; sales against a target; and dates that cannot be read as the periods asked for.

Model calls: none for a settled factual question without "why" or "what should we do"; one explanation otherwise; one more to read an unsettled question; at most one repair of the explanation. An Arabic brief adds one translation only when it has names or model sentences to translate. A cost that the employee named in Arabic right before its amount keeps that name in the Arabic text; it is not translated back from its English reading.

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
