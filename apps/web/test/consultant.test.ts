// PR 1: the consultant brief in the chat state, its Arabic lookup, badges, amounts and
// the recalculation request, against mocked fetch.
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import {
  citationFor,
  coverageLabel,
  inputSourceText,
  LIVE_SOURCES,
  sourceLabel,
  verificationLabel,
  kindLabel,
  localized,
  parseAmount,
  briefLabel,
  statusLabel,
  type DecisionBrief,
} from "../src/consultant.js";
import { recalculateBrief, startReport } from "../src/reports.js";
import { applyEvent, EMPTY_RUN, HANDLER_LABELS, runKind } from "../src/runView.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

function brief(over: Partial<DecisionBrief> = {}): DecisionBrief {
  return {
    status: "conditional",
    objective: "Decide whether to continue with the Riyadh expansion",
    decision_type: "strategic",
    as_of: "2026-12-17",
    language: "en",
    recommendation: {
      text: "Phase recruitment is the only costed option within the approved budget.",
      kind: "rule_judgment",
      basis: ["k2", "e2"],
      preferred_option: "Phase recruitment",
    },
    clarification: null,
    facts: [{ text: "Budget: USD 1.8 million", kind: "verified_fact", evidence_ids: ["e2"], calculation_ids: [] }],
    options: [],
    calculations: [],
    financial_impact: [],
    risks: [],
    counterarguments: [],
    assumptions: [
      { id: "a2", label: "Phased expansion", value: "1720000", unit: "money", currency: "USD", origin: "question", change: null, kind: "user_assumption" },
    ],
    missing: ["the expected revenue or benefit of each option"],
    next_steps: [],
    reconsider_if: [],
    conflicts: [],
    coverage: [{ source: "documents", state: "complete" }],
    evidence: [
      {
        id: "e2", source_type: "document", title: "Executive Decision Brief", citation_id: "c2",
        quote: "Budget: USD 1.8 million", facts: {}, effective_date: "2026-11-18",
        retrieved_at: "2026-12-17T09:00:00+00:00", authorization: "resource.read",
        completeness: "complete", freshness: "current", verification: "exact_quote", status: "approved",
      },
    ],
    authored_by: "rules",
    arabic: null,
    ...over,
  };
}

test("a published brief token becomes a brief run, distinct from answers and reports", () => {
  let view = applyEvent(EMPTY_RUN, { id: 1, event: "status", data: { step: "consult_understand", label: "Understanding your business decision", state: "completed", handler: "consultant", handler_label: "Business Consultant" } });
  assert.equal(runKind(view, null), "running");
  view = applyEvent(view, { id: 2, event: "token", data: { part: "brief", brief: brief() } });
  view = applyEvent(view, { id: 3, event: "done", data: { outcome: "published", message_id: "m", verification: null, abstention: null, inference: "fake" } });
  assert.equal(runKind(view, null), "brief");
  assert.equal(view.brief?.recommendation?.preferred_option, "Phase recruitment");
  assert.equal(view.handlerLabel, "Business Consultant");
  assert.equal(HANDLER_LABELS.consultant, "Business Consultant");
});

test("a recommendation is judgment, never a verified fact", () => {
  assert.equal(kindLabel("rule_judgment"), "Rule-based judgment");
  assert.equal(kindLabel("model_judgment"), "AI judgment");
  assert.equal(kindLabel("verified_fact"), "Verified fact");
  assert.equal(statusLabel("insufficient_evidence").tone, "crit");
  assert.equal(statusLabel("conditional", true).text, "توصية مشروطة");
});

test("a factual brief is labelled findings, not a conditional recommendation", () => {
  const facts: DecisionBrief["recommendation"] & object = {
    text: "USD 750 is still open.",
    kind: "rule_judgment",
    action: "facts_only",
    basis: ["k1"],
    preferred_option: null,
  };
  for (const operation of ["figure", "ranking", "comparison", "explanation", "source_summary"] as const) {
    assert.equal(briefLabel(brief({ operation, recommendation: facts })).text, "Findings");
    assert.equal(briefLabel(brief({ operation, recommendation: facts }), true).text, "النتائج");
    // Nothing found is still said as such.
    assert.equal(briefLabel(brief({ operation, status: "insufficient_evidence" })).tone, "crit");
  }
  assert.equal(briefLabel(brief({ operation: "policy_check", recommendation: facts })).text, "Unresolved");
  // A decision, a policy tier that needs approval, and a brief from before operations.
  assert.equal(briefLabel(brief({ operation: "choice" })).text, "Conditional recommendation");
  assert.equal(
    briefLabel(brief({ operation: "policy_check", recommendation: { ...facts, action: "seek_approval" } })).text,
    "Conditional recommendation",
  );
  assert.equal(briefLabel(brief({ recommendation: facts })).text, "Conditional recommendation");
});

test("Arabic sentences replace only the paths the server translated", () => {
  const b = brief({ arabic: { "recommendation/text": "التوظيف على مراحل هو الخيار الوحيد." } });
  assert.equal(localized(b, ["recommendation", "text"], "x"), "التوظيف على مراحل هو الخيار الوحيد.");
  assert.equal(localized(b, ["missing", 0], "english"), "english");
  assert.equal(localized(brief(), ["recommendation", "text"], "english"), "english");
  assert.equal(citationFor(b, "e2"), "c2");
  assert.equal(citationFor(b, "a2"), null);
});

test("amounts are parsed exactly, without floating point", () => {
  assert.equal(parseAmount("1,850,000"), "1850000");
  assert.equal(parseAmount("USD 1.85M"), "1850000");
  assert.equal(parseAmount("250k"), "250000");
  assert.equal(parseAmount("0.1"), "0.1");
  assert.equal(parseAmount("12.345678m"), "12345678");
  assert.equal(parseAmount("abc"), null);
  assert.equal(parseAmount(""), null);
});

test("consultant mode sends its structured input; other modes never do", async () => {
  const bodies: Record<string, unknown>[] = [];
  globalThis.fetch = (async (_url: string, init: RequestInit) => {
    bodies.push(JSON.parse(String(init.body)));
    return new Response("", { status: 200, headers: { "X-Run-ID": "r1" } });
  }) as typeof fetch;
  const signal = new AbortController().signal;
  await startReport("t", "q", "id-1", () => {}, signal, "consultant", null, undefined, null, "company", { sources: ["documents"] });
  await startReport("t", "q", "id-2", () => {}, signal, "auto", null, undefined, null, "company", { sources: ["documents"] });
  assert.deepEqual(bodies[0]?.consultant, { sources: ["documents"] });
  assert.equal(bodies[0]?.mode, "consultant");
  assert.equal("consultant" in (bodies[1] ?? {}), false);
});

test("recalculation posts only assumption ids and values", async () => {
  let seen: { url: string; body: unknown } | null = null;
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    seen = { url, body: JSON.parse(String(init.body)) };
    return new Response(JSON.stringify({ run_id: "r2", conversation_id: "c1" }), { status: 202 });
  }) as typeof fetch;
  const out = await recalculateBrief("t", "r1", [{ id: "a2", value: "1850000" }], "req-12345678");
  assert.deepEqual(out, { runId: "r2", conversationId: "c1" });
  const got = seen as unknown as { url: string; body: unknown };
  assert.match(got.url, /\/api\/v1\/consultant\/runs\/r1\/recalculate$/);
  assert.deepEqual(got.body, { changes: [{ id: "a2", value: "1850000" }], client_request_id: "req-12345678" });
});

test("a refused recalculation surfaces the server's error", async () => {
  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ error: { code: "not_found", message: "Not found.", request_id: null } }), { status: 404 })) as typeof fetch;
  await assert.rejects(() => recalculateBrief("t", "r1", [{ id: "a1", value: "1" }], "req-12345678"), /Not found/);
});

test("a decision brief never gets the Checked chip, and says its recommendation is judgment", async () => {
  const { answerChecks, isChecked, verificationText } = await import("../src/verification.js");
  const done = {
    outcome: "published", message_id: "m", abstention: null, inference: "gateway",
    verification: { label: "consultant_brief_facts_verified_judgment_unverified" },
  } as never;
  const view = { ...EMPTY_RUN, done, brief: brief() };
  assert.equal(isChecked(view), false);
  assert.equal(verificationText(done)?.tone, "ok");
  assert.match(verificationText(done)?.text ?? "", /recommendation is judgment/);
  assert.ok(answerChecks(view).some((p) => p.text === "Recommendation is judgment" && p.warn));
});

test("an option's budget state has three values, and unknown is never within budget", async () => {
  const { feasibilityOf, feasibilityLabel, aspectLabel, constraintRole, authorityNote } = await import(
    "../src/consultant.js"
  );
  assert.equal(feasibilityOf({ feasible: null, feasibility: "unknown" }), "unknown");
  assert.equal(feasibilityOf({ feasible: null }), "unknown");
  assert.equal(feasibilityOf({ feasible: false }), "infeasible");
  assert.equal(feasibilityLabel("unknown").text, "Not known");
  assert.equal(feasibilityLabel("infeasible", true).text, "يتجاوز الميزانية");
  assert.notEqual(feasibilityLabel("unknown").tone, feasibilityLabel("feasible").tone);
  assert.equal(aspectLabel("disadvantage"), "Disadvantage");
  assert.equal(constraintRole("hypothetical"), "Scenario only, not the company's budget");
  assert.equal(authorityNote("rejected"), "rejected");
  assert.equal(authorityNote("proposed", true), "مقترح، غير معتمد");
  assert.equal(authorityNote("approved"), "");
  assert.equal(authorityNote("unknown"), "");
});

test("option names and assumption labels use the checked Arabic, and quotes never do", () => {
  const b = brief({
    arabic: { "options/0/name": "التوظيف على مراحل", "recommendation/text": "نص القاعدة" },
  });
  assert.equal(localized(b, ["options", 0, "name"], "Phase recruitment"), "التوظيف على مراحل");
  assert.equal(localized(b, ["facts", 0, "text"], "Budget: USD 1.8 million"), "Budget: USD 1.8 million");
});

test("live evidence says where it came from and that chats and search results are not proof", () => {
  assert.equal(sourceLabel("odoo", false), "Odoo");
  assert.equal(sourceLabel("web_search", true), "البحث على الويب");
  assert.equal(sourceLabel("sql_report", false), "Verified sales report");
  assert.equal(verificationLabel("conversation", false), "conversation: a signal, not an approval");
  assert.match(verificationLabel("public_lead", false), /not verified/);
  assert.equal(verificationLabel("provider_record", false), "live record, read with your access");
  assert.deepEqual(LIVE_SOURCES.map((s) => s.key), ["google_docs", "odoo", "jira", "slack", "web_search"]);
});

test("a calculation input without a reference (a fixed as-of date) is shown, never a crash", () => {
  // Found in the browser pass: the Jira days-past-due calculation's as-of date has no
  // evidence id, and the brief view called .startsWith on null and blanked the page.
  assert.equal(inputSourceText(null), "fixed value");
  assert.equal(inputSourceText(null, true), "قيمة ثابتة");
  assert.equal(inputSourceText("a1"), "your assumption a1");
  assert.equal(inputSourceText("e3"), "evidence e3");
  assert.equal(citationFor(brief(), null), null);
});

test("Odoo coverage names the original scope and keeps partial and historical states", () => {
  const entry = { source: "odoo", state: "complete" };
  assert.equal(coverageLabel({ ...entry, odoo_scope: "orders" }, false), "Odoo (sales orders only): complete");
  assert.equal(coverageLabel({ ...entry, odoo_scope: "orders" }, true), "Odoo (أوامر البيع فقط): مكتملة");
  assert.equal(coverageLabel({ ...entry, odoo_scope: "invoices" }, false), "Odoo (invoices and refunds only): complete");
  assert.match(coverageLabel({ ...entry, state: "partial", odoo_scope: "orders_and_invoices" }, false), /refunds\): partial$/);
  assert.equal(coverageLabel({ source: "odoo", state: "partial" }, false), "odoo: partial");
});
