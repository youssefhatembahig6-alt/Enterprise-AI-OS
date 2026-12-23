// A busy model (BUG-007): the chat says that the question waits for a free slot, lets the
// employee stop it at any time, never sends it twice, and never calls the model unreachable.

import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import { busyText, modelFailureText } from "../src/api.js";
import { cancelChatRequest, type ReportEvent } from "../src/reports.js";
import { executeChatTurn } from "../src/runStream.js";
import { applyEvent, EMPTY_RUN, runKind, type RunView } from "../src/runView.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
  mock.timers.reset();
});

const encoder = new TextEncoder();
const frame = (id: number, event: string, data: unknown) => `id: ${id}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const answered = [
  frame(1, "status", { step: "accepted", state: "completed", label: "Accepted", handler: "general" }),
  frame(2, "done", { outcome: "published", message_id: null, verification: null, abstention: null, inference: "gateway" }),
];
const status = (id: number, step: string, state: string): ReportEvent => ({
  id,
  event: "status",
  data: { step, state, label: step },
});

/** A server whose chat reply comes when the test says so; the state route answers ``state``. */
function server(state: () => Response) {
  const calls: string[] = [];
  const posted: Record<string, unknown>[] = [];
  let reply: (r: Response) => void = () => {};
  globalThis.fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
    const { pathname } = new URL(String(url), "http://localhost");
    const method = init?.method ?? "GET";
    calls.push(`${method} ${pathname}`);
    if (method === "POST" && pathname === "/api/v1/chat") {
      posted.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
      return new Promise<Response>((resolve) => (reply = resolve));
    }
    return state();
  }) as typeof fetch;
  const finish = (frames: string[], headers: Record<string, string> = { "X-Run-ID": "run-1" }) =>
    reply(new Response(encoder.encode(frames.join("")), { status: 200, headers }));
  return { calls, posted, finish };
}

/** Lets the pending promises run (fake timers do not touch setImmediate here). */
const settle = async () => {
  for (let i = 0; i < 10; i++) await new Promise((resolve) => setImmediate(resolve));
};

function ask(question = "What is the leave policy?") {
  const views: RunView[] = [];
  const done = executeChatTurn("tok", question, null, new AbortController().signal, (v) => views.push(v), () => {});
  return { views, done, last: () => views.at(-1) as RunView };
}

test("a question that waits before its run says so, and is sent once", async () => {
  mock.timers.enable({ apis: ["setInterval"] });
  let waiting = true;
  const { calls, posted, finish } = server(() => Response.json({ state: waiting ? "waiting" : "reading" }));
  const { views, done, last } = ask();
  const id = last().requestId;
  assert.ok(id, "it can be stopped from the start");
  assert.equal(posted[0]?.client_request_id, id);
  assert.equal(calls.length, 1, "nothing is asked during the first two seconds");

  mock.timers.tick(2000);
  await settle();
  assert.deepEqual(calls.slice(1), [`GET /api/v1/chat/requests/${id}`]);
  assert.equal(last().waiting, true);
  assert.equal(runKind(last(), null), "running");

  waiting = false; // a slot came free: the model reads the question now
  mock.timers.tick(2000);
  await settle();
  assert.equal(last().waiting, false);

  finish(answered);
  assert.equal(await done, null);
  assert.equal(last().runId, "run-1");
  assert.equal(last().done?.outcome, "published");
  assert.ok(!last().waiting);
  const asked = calls.length;
  mock.timers.tick(20_000);
  await settle();
  assert.equal(calls.length, asked, "the state is not asked for once the answer has started");
  assert.equal(calls.filter((c) => c === "POST /api/v1/chat").length, 1);
  assert.ok(views.every((v) => v.requestId === id));
});

test("a server without the state route, or an error there, never harms the answer", async () => {
  for (const state of [
    () => new Response(null, { status: 404 }),
    () => {
      throw new TypeError("network error");
    },
  ]) {
    mock.timers.enable({ apis: ["setInterval"] });
    const { finish } = server(state);
    const { done, last } = ask();
    mock.timers.tick(2000);
    await settle();
    assert.ok(!last().waiting);
    finish(answered);
    assert.equal(await done, null);
    assert.equal(last().done?.outcome, "published");
    mock.timers.reset();
  }
});

test("a question can be stopped before it has a run", async () => {
  const { calls, finish } = server(() => Response.json({ state: "cancelled" }, { status: 202 }));
  const { done, last } = ask();
  await cancelChatRequest("tok", last().requestId as string);
  assert.equal(calls.at(-1), `POST /api/v1/chat/requests/${last().requestId}/cancel`);
  finish(
    [
      frame(1, "error", { code: "cancelled", message: "Cancelled." }),
      frame(2, "done", { outcome: "cancelled", message_id: null, verification: null, abstention: null, inference: null }),
    ],
    {},
  );
  assert.equal(await done, null, "not a lost connection: nothing to resume");
  assert.equal(last().done?.outcome, "cancelled");
  assert.equal(last().runId, null);
  assert.equal(calls.filter((c) => c === "POST /api/v1/chat").length, 1);
});

test("a run shows its wait only while it lasts", () => {
  let view = applyEvent(EMPTY_RUN, status(1, "authorization", "completed"));
  assert.ok(!view.waiting);
  view = applyEvent(view, status(2, "model_wait", "waiting"));
  assert.equal(view.waiting, true);
  view = applyEvent(view, status(3, "model_wait", "completed"));
  assert.equal(view.waiting, false);
  assert.deepEqual(view.steps.map((s) => [s.step, s.state]), [["authorization", "completed"], ["model_wait", "completed"]]);
  view = applyEvent(applyEvent(view, status(4, "model_wait", "waiting")), {
    id: 5,
    event: "error",
    data: { code: "model_busy", message: "busy" },
  });
  assert.equal(view.waiting, false, "a run that ended no longer waits");
  assert.equal(runKind(view, null), "error");
});

test("the busy texts exist in both languages and never say that the model is unreachable", () => {
  for (const part of ["waiting", "waited", "chip", "failed", "kept"] as const) {
    assert.match(busyText(part, true), /[\u0600-\u06ff]/);
    for (const text of [busyText(part, false), busyText(part, true)]) {
      assert.doesNotMatch(text, /reach|unavailable|offline|الوصول|غير متاح/i);
    }
  }
  assert.match(busyText("waiting", false), /busy.*waiting/i);
  assert.match(modelFailureText("busy") ?? "", /busy/);
  assert.match(modelFailureText("unavailable") ?? "", /could not be reached/);
});
