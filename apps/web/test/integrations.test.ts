// ADR 1001 PR 0: consultant integration cards, outcomes, request bodies and the web search
// approval digest, against mocked fetch.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { afterEach, test } from "node:test";
import {
  approvedQueryDigest,
  cardView,
  integrations,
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

test("personal Docs supports live consent, while Jira is still offline", () => {
  const docs = { provider: "google_docs" as const, scope: "user" as const, operations: { "docs.read_document": true }, connection: null };
  assert.deepEqual(cardView(status({ ...docs, state: "setup_needed" })).actions, ["connect"]);
  assert.deepEqual(cardView(status({ ...docs, provider:"jira", state:"setup_needed" })).actions, []);
  assert.deepEqual(cardView(status({ ...docs, state: "setup_needed", fake: true })).actions, ["connect"]);
  assert.match(cardView(status({ ...docs, state: "connected", fake: true, can_disconnect: true })).label, /Fake/);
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

test("the approval digest is the SHA-256 of the exact trimmed query", async () => {
  const query = "  Saudi Arabia business registration official guidance ";
  const expected = createHash("sha256").update(query.trim()).digest("hex");
  const digest = await approvedQueryDigest(query);
  assert.equal(digest, expected);
  assert.deepEqual(webSearchBody(query, digest), { query: query.trim(), approved_query_sha256: expected, count: 5 });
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
