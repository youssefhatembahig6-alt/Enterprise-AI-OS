// QA 2026-12-05: a 1,140-character paste was cut to its first 1,000 characters by the
// composer's maxLength and sent without the question at its end. The draft is now kept
// whole; past the API's limit the composer says so and nothing can be sent.
import assert from "node:assert/strict";
import { test } from "node:test";
import { limitNote, MAX_QUESTION_CHARS, overLimit, questionLength } from "../src/questionLimit.js";

const QUESTION = "What were fulfilled sales in Q1 2026?";
const PASTE = `${"Context for the deck. ".repeat(50)}${"x".repeat(1140 - 22 * 50 - QUESTION.length)}${QUESTION}`;

test("the QA paste is 1,140 characters and ends with the question", () => {
  assert.equal(PASTE.length, 1140);
  assert.ok(PASTE.endsWith(QUESTION));
});

test("an oversized draft is blocked and says by how much, without cutting it", () => {
  assert.equal(questionLength(PASTE), 1140);
  assert.equal(overLimit(PASTE), true);
  const note = limitNote(PASTE);
  assert.ok(note);
  assert.equal(note.over, true);
  assert.match(note.text, /^1,140 \/ 1,000 characters\. Shorten the question by 140 characters to send it; nothing has been cut\.$/);
});

test("the limit is the API's: 1,000 is allowed, 1,001 is not", () => {
  assert.equal(MAX_QUESTION_CHARS, 1000);
  assert.equal(overLimit("a".repeat(1000)), false);
  assert.equal(overLimit("a".repeat(1001)), true);
  assert.equal(limitNote("a".repeat(1001))?.text.includes("by 1 character to"), true);
});

test("counted as the server counts: trimmed, in code points", () => {
  assert.equal(overLimit(`  ${"a".repeat(1000)}  `), false); // the client sends it trimmed
  assert.equal(questionLength("😀".repeat(1000)), 1000); // not 2,000 UTF-16 units
  assert.equal(overLimit("😀".repeat(1000)), false);
});

test("a short question shows nothing; near the limit a counter", () => {
  assert.equal(limitNote(QUESTION), null);
  assert.deepEqual(limitNote("a".repeat(950)), { over: false, text: "950 / 1,000 characters" });
});
