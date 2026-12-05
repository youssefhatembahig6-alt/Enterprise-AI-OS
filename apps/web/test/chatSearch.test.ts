/** Search in the middle of the window: which chats are listed, and how long ago. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { ago, searchRows } from "../src/chatSearch.js";
import { chatReducer, INITIAL_CHAT, unopened } from "../src/chatState.js";

const saved = (serverId: string, title: string) => unopened({ serverId, title, updatedAt: "2026-12-05T00:00:00Z" });
const chats = [saved("a", "Annual leave policy"), saved("b", "Net sales in Q1"), { ...saved("x", "leave now"), serverId: null }];
const hit = (conversation_id: string, title: string, question: string) => ({
  conversation_id, title, question, created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-02T00:00:00Z",
});

test("without a query every saved chat is listed", () => {
  assert.deepEqual(searchRows(chats, "", []).map((r) => r.serverId), ["a", "b"]);
});

test("titles match at once; the server adds chats found by a question, without repeats", () => {
  assert.deepEqual(searchRows(chats, "LEAVE annual", []).map((r) => r.serverId), ["a"]);
  const rows = searchRows(chats, "leave", [hit("a", "Annual leave policy", "leave?"), hit("c", "hello", "sick leave")]);
  assert.deepEqual(rows.map((r) => [r.serverId, r.question]), [["a", null], ["c", "sick leave"]]);
});

test("a found chat that Recents does not have is added once", () => {
  const item = { serverId: "old", title: "Old chat" };
  const once = chatReducer(INITIAL_CHAT, { type: "found", item });
  assert.deepEqual(once.conversations.map((c) => c.id), ["old"]);
  assert.equal(chatReducer(once, { type: "found", item }), once);
});

test("how long ago", () => {
  const now = Date.parse("2026-12-05T12:00:00Z");
  const at = (iso?: string) => ago(iso, now);
  assert.deepEqual(
    ["2026-12-05T12:00:20Z", "2026-12-05T11:57:00Z", "2026-12-05T07:00:00Z", "2026-12-03T11:00:00Z", "2026-10-01T12:00:00Z", "2024-11-01T12:00:00Z"].map(at),
    ["now", "3m", "5h", "2d", "9w", "2y"],
  );
  assert.equal(at(undefined), "");
});
