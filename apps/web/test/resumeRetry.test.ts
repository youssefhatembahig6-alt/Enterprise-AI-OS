// Review Dec 10 2026 (F4): a database or Redis blip while reopening a run's events is not a
// sign-out: the 503 "temporarily_unavailable" is a dropped connection to resume, while a
// real 401 still ends with "session ended".
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { resumeReport } from "../src/reports.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

function answer(status: number, code: string): typeof fetch {
  return (async () =>
    new Response(JSON.stringify({ error: { code, message: code, request_id: null } }), {
      status,
      headers: { "Content-Type": "application/json" },
    })) as typeof fetch;
}

test("a temporary 503 while resuming is a dropped connection, not an error", async () => {
  globalThis.fetch = answer(503, "temporarily_unavailable");
  const state = await resumeReport("tok", "run-1", 3, () => {}, new AbortController().signal);
  assert.equal(state, "dropped");
});

test("reporting not configured (503) and a real 401 are still errors", async () => {
  globalThis.fetch = answer(503, "reports_unavailable");
  await assert.rejects(resumeReport("tok", "run-1", 0, () => {}, new AbortController().signal), {
    status: 503,
    code: "reports_unavailable",
  });
  globalThis.fetch = answer(401, "unauthenticated");
  await assert.rejects(resumeReport("tok", "run-1", 0, () => {}, new AbortController().signal), {
    status: 401,
  });
});
