/** Quote selected chat text, and queue questions with Ctrl+Enter while an answer is coming. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { chatReducer, INITIAL_CHAT } from "../src/chatState.js";
import { composerKey, MAX_QUOTE, nextQueued, quoteFrom, withoutChat, type Queued } from "../src/quoteQueue.js";
import { EMPTY_RUN } from "../src/runView.js";

const key = (k: string, mods: Partial<{ ctrlKey: boolean; metaKey: boolean; shiftKey: boolean; isComposing: boolean }> = {}) => ({
  key: k,
  ctrlKey: false,
  metaKey: false,
  shiftKey: false,
  ...mods,
});

test("a quote is the selected text on one line, cut to what the server accepts", () => {
  assert.equal(quoteFrom("  Carried days\n expire on\t31 March. "), "Carried days expire on 31 March.");
  assert.equal(quoteFrom(" \n "), null);
  const long = quoteFrom("word ".repeat(1000)) ?? "";
  assert.ok(long.length <= MAX_QUOTE && long.endsWith("…"));
});

test("Enter asks; Enter, Ctrl+Enter or Cmd+Enter queues while an answer is coming", () => {
  assert.equal(composerKey(key("Enter"), false), "ask");
  assert.equal(composerKey(key("Enter"), true), "queue");
  assert.equal(composerKey(key("Enter", { ctrlKey: true }), true), "queue");
  assert.equal(composerKey(key("Enter", { metaKey: true }), true), "queue");
  assert.equal(composerKey(key("Enter", { ctrlKey: true }), false), "ask");
  assert.equal(composerKey(key("Enter", { shiftKey: true }), false), null);
  assert.equal(composerKey(key("Enter", { isComposing: true }), false), null); // Arabic or IME input
  assert.equal(composerKey(key("a", { ctrlKey: true }), true), null);
});

test("queued questions are asked in order, one chat at a time, only when it is free", () => {
  const q = (id: string, conversationId: string): Queued => ({ id, conversationId, question: id, quote: null });
  const queue = [q("1", "a"), q("2", "b"), q("3", "a")];
  assert.equal(nextQueued(queue, "a", true), null);
  assert.equal(nextQueued(queue, null, false), null);
  const first = nextQueued(queue, "a", false);
  assert.deepEqual([first?.next.id, first?.rest.map((x) => x.id)], ["1", ["2", "3"]]);
  assert.equal(nextQueued([q("2", "b")], "a", false), null);
  assert.deepEqual(withoutChat(queue, "a").map((x) => x.id), ["2"]);
});

test("a queued question waits while the Consultant has no usable source", () => {
  const plain: Queued = { id: "1", conversationId: "a", question: "q", quote: null };
  const june = { start: "2026-06-01", end: "2026-06-30", label: "June 2026" };
  const view = { period: june, comparison: null, region: null, currency: "USD", source: "s" };
  assert.equal(nextQueued([plain], "a", false, true), null);
  assert.equal(nextQueued([plain], "a", false, false)?.next.id, "1");
  assert.equal(nextQueued([{ ...plain, dashboard: view }], "a", false, true)?.next.id, "1");
});

test("a turn keeps the text it quoted", () => {
  const state = chatReducer(INITIAL_CHAT, {
    type: "ask",
    conversationId: "c",
    turnId: "t",
    question: "what does this mean for me?",
    view: EMPTY_RUN,
    quote: "Carried days expire on 31 March.",
  });
  assert.equal(state.conversations[0]?.turns[0]?.quote, "Carried days expire on 31 March.");
});
