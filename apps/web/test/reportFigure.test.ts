// The chart under a verified report in the chat: fetched once per published run with the
// signed-in token, shown only as an inline PNG, and quietly absent when the server has no
// chart for the run (404: not a sales report, not the caller's, or access was removed).
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { fetchRunFigure, isFigureImage } from "../src/reports.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

const PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg==";

test("only inline base64 PNG data URLs are accepted as the chart image", () => {
  assert.equal(isFigureImage(PNG), true);
  for (const bad of [
    "https://example.com/chart.png",
    "data:image/svg+xml;base64,PHN2Zz4=",
    "data:text/html;base64,PGgxPg==",
    "javascript:alert(1)",
    `${PNG}" onerror="x`,
    "",
    null,
    42,
  ]) {
    assert.equal(isFigureImage(bad), false, String(bad));
  }
});

test("the figure is fetched for the run with the bearer token and not cached", async () => {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    const body = { run_id: "r-1", kind: "single_stacked", periods: ["Q1 2026"], currency: "USD", caption: "Figure 1. Net sales and tax, Q1 2026 (USD).", image: PNG };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;
  const figure = await fetchRunFigure("tok", "r-1");
  assert.equal(figure?.caption, "Figure 1. Net sales and tax, Q1 2026 (USD).");
  assert.equal(figure?.image, PNG);
  assert.equal(calls.length, 1);
  const [call] = calls as [{ url: string; init?: RequestInit }];
  assert.match(call.url, /\/api\/v1\/runs\/r-1\/figure$/);
  assert.equal(call.init?.cache, "no-store");
  assert.equal(new Headers(call.init?.headers).get("Authorization"), "Bearer tok");
});

test("no chart (404) and an unexpected image both show nothing", async () => {
  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ error: { code: "not_found", message: "Not found." } }), { status: 404 })) as typeof fetch;
  assert.equal(await fetchRunFigure("tok", "r-2"), null);

  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ caption: "x", image: "https://evil.example/x.png" }), { status: 200 })) as typeof fetch;
  assert.equal(await fetchRunFigure("tok", "r-3"), null);
});

test("other failures are reported as errors", async () => {
  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ error: { code: "unauthenticated", message: "Sign in." } }), { status: 401 })) as typeof fetch;
  await assert.rejects(fetchRunFigure("tok", "r-4"));
});
