// M8 "Send email" from a chat answer: the draft is prepared for exactly the report the
// employee clicked (its own run id), even when another report finishes later, and
// preparing it never approves or sends. Runs the real chat-turn and draft clients against
// a mocked fetch: report B's stream is held open, report A finishes, the employee prepares
// a draft under A, then B completes.
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { STATUS_TEXT } from "../src/actions.js";
import { draftStatusLabel, prepareEmailDraft } from "../src/emailDraft.js";
import { executeChatTurn } from "../src/runStream.js";
import type { RunView } from "../src/runView.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

function sse(runId: string): string {
  const frames: [string, Record<string, unknown>][] = [
    ["status", { run_id: runId, step: "accepted", label: "Request accepted", state: "completed", inference: "gateway", handler: "report", handler_label: "Sales report (SQL)" }],
    ["token", { run_id: runId, part: "table", title: "Fulfilled sales, Q1 2026", table: { columns: [], rows: [] }, definition: null }],
    ["done", { run_id: runId, outcome: "published", abstention: null, verification: { label: "figures_verified_narrative_dev_checked" }, inference: "gateway" }],
  ];
  return frames.map(([event, data], i) => `id: ${i + 1}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join("");
}

function heldStream(runId: string): { response: Response; release: () => void } {
  let release = () => {};
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      release = () => {
        controller.enqueue(new TextEncoder().encode(sse(runId)));
        controller.close();
      };
    },
  });
  return { response: new Response(body, { status: 200, headers: { "X-Run-ID": runId } }), release };
}

interface Call {
  method: string;
  url: string;
  body: Record<string, string>;
}

function mockApi(): { calls: Call[]; releaseB: () => void } {
  const b = heldStream("run-B");
  const calls: Call[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, string>) : {};
    calls.push({ method: init?.method ?? "GET", url, body });
    if (url.endsWith("/api/v1/chat")) {
      if (body.question === "report B") return b.response;
      return new Response(sse("run-A"), { status: 200, headers: { "X-Run-ID": "run-A" } });
    }
    if (url.endsWith("/api/v1/actions/email-drafts") && init?.method === "POST") {
      return new Response(
        JSON.stringify({ action_id: "d1", status: "draft", source_run_id: body.source_run_id }),
        { status: 201 },
      );
    }
    throw new Error(`unexpected request ${init?.method ?? "GET"} ${url}`);
  }) as typeof fetch;
  return { calls, releaseB: b.release };
}

test("Send email prepares a pending draft for the exact report, even when a newer one finishes", async () => {
  const api = mockApi();
  const signal = new AbortController().signal;
  const views: Record<string, RunView> = {};
  const turnB = executeChatTurn("tok", "report B", null, signal, (v) => (views.B = v), () => {});
  await executeChatTurn("tok", "report A", null, signal, (v) => (views.A = v), () => {});
  assert.equal(views.A?.runId, "run-A");

  // The employee presses "Send email" under A and prepares the draft (what the chat's
  // EmailDraftForm does with the answer's own run id)...
  const draft = await prepareEmailDraft("tok", views.A?.runId ?? "", "user-finance-reader");
  // ...and B finishes afterwards.
  api.releaseB();
  assert.equal(await turnB, null);
  assert.equal(views.B?.runId, "run-B", "B did publish");

  const posts = api.calls.filter((c) => c.url.includes("/actions/"));
  assert.deepEqual(posts, [
    {
      method: "POST",
      url: posts[0]?.url ?? "",
      body: { source_run_id: "run-A", recipient_user_id: "user-finance-reader" },
    },
  ]);
  assert.ok(posts[0]?.url.endsWith("/api/v1/actions/email-drafts"));
  // Preparing a draft never approves or sends.
  assert.equal(api.calls.some((c) => /\/(approve|send)$/.test(c.url)), false);
  assert.equal(draft.status, "draft");
  assert.equal(draftStatusLabel(draft.status), "Pending approval");
});

test("employees see Pending approval until they approve and send", () => {
  assert.equal(draftStatusLabel("draft"), "Pending approval");
  assert.equal(draftStatusLabel("approved"), "Approved — not sent");
  assert.equal(draftStatusLabel("delivered"), "Delivered");
  assert.equal(draftStatusLabel("something_new"), "something_new");
  assert.match(STATUS_TEXT.draft ?? "", /Pending approval.*Approve this version and Send now.*Nothing has been sent/);
});
