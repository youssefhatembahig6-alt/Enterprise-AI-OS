// M8: a chat turn never chooses a source (the server routes it) and is saved to the
// employee's conversation, whose server id comes back in X-Conversation-ID.

import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { nextQuestions, type ChatStart } from "../src/reports.js";
import { askNext, executeChatTurn, replayRun } from "../src/runStream.js";
import { EMPTY_RUN, type RunView } from "../src/runView.js";

const realFetch = globalThis.fetch;
const realSetTimeout = globalThis.setTimeout;
afterEach(() => {
  globalThis.fetch = realFetch;
  globalThis.setTimeout = realSetTimeout;
});

function sse(...frames: string[]): ReadableStream<Uint8Array> {
  const bytes = new TextEncoder().encode(frames.join(""));
  return new ReadableStream({
    start(c) {
      c.enqueue(bytes);
      c.close();
    },
  });
}

test("the chat sends mode auto plus the saved conversation, and reports the server's ids", async () => {
  const bodies: Record<string, unknown>[] = [];
  globalThis.fetch = (async (_url: RequestInfo | URL, init?: RequestInit) => {
    bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
    return new Response(
      sse(
        'id: 1\nevent: status\ndata: {"step":"accepted","state":"completed","label":"Accepted","handler":"general","handler_label":"General"}\n\n',
        'id: 2\nevent: done\ndata: {"outcome":"published","message_id":null,"verification":null,"abstention":null,"inference":"fake"}\n\n',
      ),
      { status: 200, headers: { "X-Run-ID": "run-1", "X-Conversation-ID": "conv-9", "X-Handler": "general" } },
    );
  }) as typeof fetch;

  const starts: ChatStart[] = [];
  let label: string | null = null;
  const failure = await executeChatTurn(
    "tok",
    "hello",
    "conv-9",
    new AbortController().signal,
    (v) => {
      label = v.handlerLabel;
    },
    () => {},
    (s) => starts.push(s),
  );
  assert.equal(failure, null);
  assert.deepEqual(bodies[0] && { mode: bodies[0].mode, conversation_id: bodies[0].conversation_id }, {
    mode: "auto",
    conversation_id: "conv-9",
  });
  assert.deepEqual(starts, [{ runId: "run-1", conversationId: "conv-9", handler: "general", next: [] }]);
  assert.equal(label, "General");
});

test("a new chat sends no conversation id; a foreign one surfaces the server's 404", async () => {
  const bodies: Record<string, unknown>[] = [];
  globalThis.fetch = (async (_url: RequestInfo | URL, init?: RequestInit) => {
    bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
    return new Response(JSON.stringify({ error: { code: "not_found", message: "Not found.", request_id: null } }), {
      status: 404,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  const starts: ChatStart[] = [];
  const failure = await executeChatTurn("tok", "hello", null, new AbortController().signal, () => {}, () => {}, (s) =>
    starts.push(s),
  );
  assert.equal("conversation_id" in (bodies[0] ?? {}), false);
  assert.equal(failure, "Not found.");
  assert.deepEqual(starts, []);
});

test("the other questions of a message come from the server and follow a finished answer only", () => {
  const header = encodeURIComponent(JSON.stringify(["What were sales in March 2026?", "كم؟"]));
  assert.deepEqual(nextQuestions(header), ["What were sales in March 2026?", "كم؟"]);
  for (const bad of [null, "", "%E0%A4%A", "{}", "nonsense", encodeURIComponent('[1, "", null]')]) {
    assert.deepEqual(nextQuestions(bad), []);
  }
  assert.equal(nextQuestions(encodeURIComponent('["a","b","c","d"]')).length, 2);

  const start: ChatStart = { runId: "r", conversationId: "c", handler: "documents", next: ["second?"] };
  const ended = (outcome: "published" | "abstained" | "failed" | "cancelled"): RunView => ({
    ...EMPTY_RUN,
    done: { message_id: null, outcome, verification: null, abstention: null, inference: null },
  });
  assert.deepEqual(askNext(start, ended("published"), null), ["second?"]);
  assert.deepEqual(askNext(start, ended("abstained"), null), ["second?"]);
  assert.deepEqual(askNext(start, ended("cancelled"), null), []);
  assert.deepEqual(askNext(start, ended("failed"), null), []);
  assert.deepEqual(askNext(start, ended("published"), "Lost the connection."), []);
  assert.deepEqual(askNext(null, null, null), []);
});

// -- resuming a run whose connection broke ---------------------------------------------

const STATUS =
  'id: 1\nevent: status\ndata: {"step":"accepted","state":"completed","label":"Accepted","run_id":"run-1"}\n\n';
const FIRST = 'id: 2\nevent: token\ndata: {"part":"text","text":"First.","citations":["c1"]}\n\n';
const CITATION = 'id: 3\nevent: citation\ndata: {"citation_id":"c1","document_id":"d1"}\n\n';
const SECOND = 'id: 4\nevent: token\ndata: {"part":"text","text":"Second.","citations":[]}\n\n';
const DONE =
  'id: 5\nevent: done\ndata: {"outcome":"published","message_id":null,"verification":null,"abstention":null,"inference":"fake"}\n\n';
const HEADERS = { "X-Run-ID": "run-1", "X-Conversation-ID": "conv-1", "X-Handler": "documents" };

/** Delivers each chunk, then fails the next read as a lost connection does. */
function broken(...chunks: string[]): ReadableStream<Uint8Array> {
  const queue = chunks.map((c) => new TextEncoder().encode(c));
  return new ReadableStream(
    {
      pull(c) {
        const next = queue.shift();
        if (next) c.enqueue(next);
        else c.error(new TypeError("network error"));
      },
    },
    { highWaterMark: 0 },
  );
}

const stream = (body: ReadableStream<Uint8Array>) => new Response(body, { status: 200, headers: HEADERS });
const refusal = (status: number, code: string, message: string) =>
  new Response(JSON.stringify({ error: { code, message, request_id: null } }), { status });

/** Answers the requests in order (the last answer repeats) and records them. */
function serve(...answers: (() => Response)[]): string[] {
  const calls: string[] = [];
  globalThis.fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
    const { pathname, search } = new URL(String(url), "http://localhost");
    calls.push(`${init?.method ?? "GET"} ${pathname}${search}`);
    const answer = answers[Math.min(calls.length, answers.length) - 1];
    if (!answer) throw new Error("no answer scripted");
    return answer();
  }) as typeof fetch;
  return calls;
}

/** Runs the reconnect waits at once and records how long they would have been. */
function skipWaits(): number[] {
  const waits: number[] = [];
  globalThis.setTimeout = ((fn: () => void, ms?: number) => {
    waits.push(ms ?? 0);
    return realSetTimeout(fn, 0);
  }) as typeof setTimeout;
  return waits;
}

async function turn(controller = new AbortController(), onView: (v: RunView) => void = () => {}) {
  const views: RunView[] = [];
  const starts: ChatStart[] = [];
  const failure = await executeChatTurn(
    "tok",
    "What is the leave policy?",
    null,
    controller.signal,
    (v) => {
      views.push(v);
      onView(v);
    },
    () => {},
    (s) => starts.push(s),
  );
  return { failure, views, starts, last: views.at(-1) };
}

const POST = "POST /api/v1/chat";
const resume = (after: number) => `GET /api/v1/runs/run-1/events?after=${after}`;

function assertShownOnce(view: RunView | undefined) {
  assert.deepEqual(view?.sentences.map((s) => s.text), ["First.", "Second."]);
  assert.deepEqual(view?.citations.map((c) => c.citation_id), ["c1"]);
  assert.equal(view?.steps.length, 1);
  assert.equal(view?.done?.outcome, "published");
  assert.equal(view?.reconnecting, false);
}

test("a read error after headers and one event resumes after that event, without a second POST", async () => {
  const waits = skipWaits();
  const calls = serve(
    () => stream(broken(STATUS)),
    () => stream(sse(FIRST, CITATION, SECOND, DONE)),
  );
  const { failure, views, starts, last } = await turn();
  assert.equal(failure, null);
  assert.deepEqual(calls, [POST, resume(1)]);
  assert.deepEqual(waits, [1000]);
  assert.ok(views.some((v) => v.reconnecting));
  assert.equal(starts.length, 1);
  assertShownOnce(last);
});

test("the cursor is the last complete event, also when a resumed stream breaks, and overlap is not shown twice", async () => {
  skipWaits();
  const calls = serve(
    () => stream(broken(STATUS, FIRST + CITATION.slice(0, 30))), // event 3 is cut off
    () => stream(broken(CITATION)),
    () => stream(sse(STATUS, FIRST, CITATION, SECOND, DONE)), // replays more than was asked
  );
  const { failure, last } = await turn();
  assert.equal(failure, null);
  assert.deepEqual(calls, [POST, resume(2), resume(3)]);
  assertShownOnce(last);
});

test("a connection lost before the first event resumes with the run id from the headers", async () => {
  skipWaits();
  const calls = serve(
    () => stream(broken()),
    () => stream(sse(STATUS, FIRST, CITATION, SECOND, DONE)),
  );
  const { failure, last } = await turn();
  assert.equal(failure, null);
  assert.deepEqual(calls, [POST, resume(0)]);
  assertShownOnce(last);
});

test("reconnecting is bounded, also when the resume request itself cannot connect", async () => {
  const waits = skipWaits();
  const calls = serve(
    () => stream(broken(STATUS)),
    () => stream(broken()),
    () => {
      throw new TypeError("fetch failed");
    },
  );
  const { failure } = await turn();
  assert.match(failure ?? "", /^Lost the connection/);
  assert.deepEqual(calls, [POST, ...Array<string>(5).fill(resume(1))]);
  assert.deepEqual(waits, [1000, 2000, 3000, 4000, 4000]);
});

test("a question that never reached the server is not posted again", async () => {
  const calls = serve(() => {
    throw new TypeError("fetch failed");
  });
  const { failure } = await turn();
  assert.equal(failure, "Could not reach the API.");
  assert.deepEqual(calls, [POST]);
});

test("a user abort while reading does not resume", async () => {
  const controller = new AbortController();
  const calls = serve(() => {
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(new TextEncoder().encode(STATUS));
        controller.signal.addEventListener("abort", () => c.error(controller.signal.reason));
      },
    });
    return stream(body);
  });
  const { failure, views } = await turn(controller, () => queueMicrotask(() => controller.abort()));
  assert.equal(failure, null);
  assert.deepEqual(calls, [POST]);
  assert.ok(!views.some((v) => v.reconnecting));
});

test("a user abort while waiting to reconnect ends the wait and sends nothing", async () => {
  const controller = new AbortController();
  const calls = serve(() => stream(broken(STATUS)));
  const started = Date.now();
  const { failure } = await turn(controller, (v) => {
    if (v.reconnecting) realSetTimeout(() => controller.abort(), 0);
  });
  assert.equal(failure, null);
  assert.deepEqual(calls, [POST]);
  assert.ok(Date.now() - started < 900, "the 1 s wait was cut short");
});

for (const [status, code, message, shown] of [
  [401, "unauthenticated", "Not signed in.", "Your session has ended. Sign in again."],
  [404, "not_found", "Not found.", "Not found."],
  [500, "internal_error", "Internal error.", "Internal error."],
] as const) {
  test(`a ${status} answer to the resume request is final`, async () => {
    skipWaits();
    const calls = serve(
      () => stream(broken(STATUS)),
      () => refusal(status, code, message),
    );
    const { failure } = await turn();
    assert.equal(failure, shown);
    assert.deepEqual(calls, [POST, resume(1)]);
  });
}

test("an access refusal inside the resumed stream is final", async () => {
  skipWaits();
  const calls = serve(
    () => stream(broken(STATUS)),
    () => stream(broken('event: error\ndata: {"code":"access_revoked","message":"No longer available."}\n\n')),
  );
  const { failure, last } = await turn();
  assert.equal(failure, null);
  assert.equal(last?.error?.code, "access_revoked");
  assert.deepEqual(last?.sentences, []);
  assert.deepEqual(calls, [POST, resume(1)]);
});

test("an error while showing an event is not treated as a lost connection", async () => {
  const calls = serve(() => stream(sse(STATUS, DONE)));
  const { failure } = await turn(undefined, (view) => {
    if (view.steps.length) throw new Error("render bug");
  });
  assert.notEqual(failure, null);
  assert.deepEqual(calls, [POST]);
});

test("reopening a saved answer resumes a broken replay the same way", async () => {
  skipWaits();
  const calls = serve(
    () => stream(broken(STATUS, FIRST)),
    () => stream(sse(FIRST, CITATION, SECOND, DONE)),
  );
  let last: RunView | undefined;
  const failure = await replayRun("tok", "run-1", new AbortController().signal, (v) => (last = v));
  assert.equal(failure, null);
  assert.deepEqual(calls, [resume(0), resume(2)]);
  assertShownOnce(last);
});
