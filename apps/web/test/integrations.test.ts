// ADR 1001 PR 0: consultant integration cards, outcomes, request bodies and the web search
// approval digest, against mocked fetch.
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import {
  approvalText,
  cardView,
  integrations,
  liveAvailability,
  odooTotalText,
  outcomeText,
  previewBody,
  PROVIDERS,
  type ProviderStatus,
  revocationText,
  webSearchBody,
} from "../src/integrations.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

function status(over: Partial<ProviderStatus> = {}): ProviderStatus {
  return {
    provider: "odoo",
    state: "connected",
    tenant_enabled: true,
    scope: "tenant",
    configured: true,
    operations: { "odoo.read_invoices": true },
    sources: 1,
    connection: {
      account: "NileTech KSA",
      fake: false,
      state: "connected",
      connected_at: null,
      last_verified_at: null,
      disconnected_at: null,
      remote_revocation: "not_applicable",
      last_error_code: null,
    },
    can_manage: false,
    can_disconnect: false,
    fake: false,
    ...over,
  };
}

test("every state has a card and a missing status breaks only its own card", () => {
  assert.deepEqual(PROVIDERS, ["google_docs", "odoo", "jira", "slack", "web_search"]);
  assert.equal(cardView(undefined).label, "Unavailable");
  assert.deepEqual(cardView(status({ state: "disabled" })).actions, []);
  assert.equal(cardView(status({ state: "denied" })).detail, "Ask an administrator for access.");
  assert.equal(cardView(status({ state: "disabled", can_manage: true })).detail, "Turn it on to let allowed staff use it.");
  assert.equal(cardView(status({ state: "disabled" })).detail, "Not enabled for this workspace.");
  assert.deepEqual(cardView(status()).actions, ["preview"]);
  assert.deepEqual(cardView(status({ can_manage: true, can_disconnect: true })).actions, ["test", "preview", "disconnect"]);
  assert.deepEqual(cardView(status({ state: "setup_needed", can_manage: true, connection: null })).actions, ["test"]);
  assert.deepEqual(cardView(status({ state: "setup_needed", connection: null })).actions, []);
  assert.equal(cardView(status({ state: "error" })).tone, "crit");
});

test("personal Docs and Jira both connect through the provider's own consent", () => {
  const docs = { provider: "google_docs" as const, scope: "user" as const, operations: { "docs.read_document": true }, connection: null };
  assert.deepEqual(cardView(status({ ...docs, state: "setup_needed" })).actions, ["connect"]);
  assert.deepEqual(cardView(status({ ...docs, provider:"jira", state:"setup_needed" })).actions, ["connect"]);
  assert.deepEqual(cardView(status({ ...docs, state: "setup_needed", fake: true })).actions, ["connect"]);
  assert.match(cardView(status({ ...docs, state: "connected", fake: true, can_disconnect: true })).label, /Fake/);
});

test("Jira reads wait for an approved account and a chosen site", () => {
  const jira = { provider: "jira" as const, scope: "user" as const, operations: { "jira.search_issues": true }, can_disconnect: true };
  const site = { cloud_id: "11111111-2222-4333-8444-555555555555", site_url: "https://nt-demo.atlassian.net", name: "nt-demo" };
  const waiting = cardView(status({ ...jira, state: "connected", identity_mapped: false }));
  assert.equal(waiting.label, "Waiting for approval");
  assert.deepEqual(waiting.actions, ["disconnect"]);
  const choose = cardView(status({ ...jira, state: "connected", identity_mapped: true, sites: { available: [site], selected: null, site_url: null } }));
  assert.equal(choose.label, "Choose a site");
  assert.ok(!choose.actions.includes("preview"));
  const ready = cardView(status({ ...jira, state: "connected", identity_mapped: true, sites: { available: [site], selected: site.cloud_id, site_url: site.site_url } }));
  assert.ok(ready.actions.includes("preview"));
  assert.match(ready.detail, /nt-demo\.atlassian\.net/);
  const expired = cardView(status({ ...jira, state: "expired" }));
  assert.ok(expired.actions.includes("connect"));
});

test("disconnect distinguishes local unlink from remote revocation", () => {
  const base = status({ state: "disconnected" });
  const connection = base.connection;
  assert.ok(connection);
  assert.equal(revocationText(base), "Unlinked here.");
  assert.match(revocationText({ ...base, connection: { ...connection, remote_revocation: "pending" } }), /not confirmed/);
  assert.match(revocationText({ ...base, connection: { ...connection, remote_revocation: "failed" } }), /revoke the app/);
});

test("outcomes never present a missing source as zero", () => {
  assert.match(outcomeText({ outcome: "empty", retry_after_seconds: null, evidence: [] }), /not zero/);
  assert.match(outcomeText({ outcome: "unavailable", retry_after_seconds: null, evidence: [] }), /Nothing is assumed/);
  assert.match(outcomeText({ outcome: "truncated", retry_after_seconds: null, evidence: [] }), /Totals cannot/);
  assert.match(outcomeText({ outcome: "rate_limited", retry_after_seconds: 17, evidence: [] }), /17 seconds/);
});

test("request bodies carry no identity, origin or passthrough fields", () => {
  for (const provider of ["google_docs", "odoo", "jira", "slack"] as const) {
    const keys = Object.keys(previewBody(provider, "x"));
    for (const banned of ["tenant", "tenant_id", "user_id", "role", "url", "jql", "domain", "origin"]) {
      assert.ok(!keys.includes(banned), `${provider} sends ${banned}`);
    }
  }
});

test("a web preview sends the server's approval ID with the exact approved text", () => {
  const query = "  Saudi Arabia   business registration official guidance ";
  assert.equal(approvalText(query), "Saudi Arabia business registration official guidance");
  const body = webSearchBody({ query: approvalText(query), approval_id: "11111111-1111-4111-8111-111111111111" });
  assert.deepEqual(body, {
    query: "Saudi Arabia business registration official guidance",
    approval_id: "11111111-1111-4111-8111-111111111111",
    count: 5,
  });
  assert.equal("approved_query_sha256" in body, false); // a client hash is no approval
});

test("approving asks the server, which screens the text first", async () => {
  const calls: { url: string; init: RequestInit }[] = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    return new Response(JSON.stringify({ error: { code: "query_unsafe", message: "x", request_id: null } }), {
      status: 403,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  try {
    await assert.rejects(integrations.approveWeb("tok", " NileTech  Riyadh ", "preview"), (e: unknown) => (e as { code?: string }).code === "query_unsafe");
  } finally {
    globalThis.fetch = realFetch;
  }
  assert.equal(calls.length, 1);
  const [call] = calls;
  assert.ok(call);
  assert.match(call.url, /\/api\/v1\/connectors\/web_search\/approvals$/);
  assert.deepEqual(JSON.parse(String(call.init.body)), { query: "NileTech Riyadh", purpose: "preview" });
});

test("preview posts to the provider route with the bearer token only", async () => {
  let seen: { url: string; init: RequestInit } | null = null;
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    seen = { url, init };
    return new Response(JSON.stringify({ outcome: "ok", evidence: [] }), { status: 200 });
  }) as typeof fetch;
  await integrations.preview("tok", "jira", previewBody("jira"));
  assert.ok(seen);
  const { url, init } = seen as { url: string; init: RequestInit };
  assert.match(url, /\/api\/v1\/connectors\/jira\/preview$/);
  assert.equal(init.method, "POST");
  assert.equal(new Headers(init.headers).get("Authorization"), "Bearer tok");
});

test("odoo totals read per currency and never claim totals for partial reads", () => {
  assert.equal(
    odooTotalText({ document: "customer_invoice", currency: "USD", count: 1, amount_untaxed: "1000.00", amount_tax: "150.00", amount_total: "1150.00", amount_residual: "750.00" }),
    "1 customer invoice · USD · 1,000.00 before tax · 1,150.00 total · 750.00 open",
  );
  assert.equal(
    odooTotalText({ document: "sales_order", currency: "EUR", count: 2, amount_untaxed: "10.00", amount_tax: "0.00", amount_total: "10.00" }),
    "2 confirmed sales orders · EUR · 10.00 before tax · 10.00 total",
  );
  const body = previewBody("odoo", "odoo.read_sales_orders", new Date("2027-03-15T12:00:00Z"));
  assert.deepEqual(body, { operation: "odoo.read_sales_orders", date_from: "2026-03-15", date_to: "2027-03-15", limit: 80 });
  assert.equal(previewBody("odoo", "anything", new Date("2027-03-15T12:00:00Z")).operation, "odoo.read_invoices");
});

test("live availability needs a connected provider with an allowed operation", () => {
  const avail = liveAvailability({
    fake: true,
    providers: {
      odoo: status({ provider: "odoo", state: "connected", operations: { "odoo.read_invoices": false, "odoo.read_sales_orders": true } }),
      jira: status({ provider: "jira", state: "setup_needed" }),
      slack: status({ provider: "slack", state: "connected", operations: { "slack.read_channel_history": false } }),
    },
  });
  assert.equal(avail.odoo, true);
  assert.equal(avail.jira, false);
  assert.equal(avail.slack, false);
  assert.equal(avail.web_search, false);
});

test("web search approval names Tavily, the exact text and the cost, and any edit voids it", async () => {
  const { approvalCovers, webApprovalText } = await import("../src/consultant.js");
  const text = webApprovalText("  Saudi commercial registration steps ");
  assert.match(text, /“Saudi commercial registration steps”/);
  assert.match(text, /Tavily \(api\.tavily\.com\)/);
  assert.match(text, /1 search credit/);
  assert.doesNotMatch(text, /Brave/);
  const { webRefusal } = await import("../src/consultant.js");
  assert.match(webRefusal("query_unsafe"), /Not sent/);
  assert.match(webRefusal("approval_used"), /already used/);
  const now = Date.parse("2027-03-15T12:00:00Z");
  const approval = {
    query: "Saudi commercial registration steps",
    approval_id: "11111111-1111-4111-8111-111111111111",
    expires_at: "2027-03-15T12:10:00Z",
  };
  assert.equal(approvalCovers(approval, " Saudi commercial registration steps ", now), true);
  assert.equal(approvalCovers(approval, "Saudi commercial registration steps 2027", now), false);
  assert.equal(approvalCovers(null, "anything here", now), false);
  // An expired approval covers nothing: the employee approves again.
  assert.equal(approvalCovers(approval, "Saudi commercial registration steps", now + 11 * 60000), false);
});

test("evidence opening rechecks access before desktop handoff and reports blocked launches", async () => {
  const { checkLink } = await import("../src/evidenceLink.js");
  const url = "https://team.atlassian.net/browse/NT-5";
  const launched: string[] = [];
  const bridge = { openEvidence: async (link: string) => { launched.push(link); return true; } };
  Object.defineProperty(globalThis, "window", { configurable: true, value: { eaiosDesktop: bridge } });
  try {
    globalThis.fetch = async () => Response.json({ state: "revoked", url });
    assert.equal(await checkLink("test", "id", "jira"), "changed");
    globalThis.fetch = async () => Response.json({ state: "valid", url: null });
    assert.equal(await checkLink("test", "id", "odoo"), "valid");
    assert.equal(launched.length, 0);
    globalThis.fetch = async () => Response.json({ state: "valid", url });
    assert.equal(await checkLink("test", "id", "jira"), "opened");
    assert.deepEqual(launched, [url]);
    bridge.openEvidence = async () => false;
    assert.equal(await checkLink("test", "id", "jira"), "blocked");
  } finally {
    Reflect.deleteProperty(globalThis, "window");
  }
});
