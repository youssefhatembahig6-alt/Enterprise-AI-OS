import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  formatClockTime,
  formatCompletedDuration,
  formatDateHeading,
  formatFullDateTime,
  formatLiveElapsed,
  sameLocalDay,
} from "../src/chatTime.js";
import { chatReducer, INITIAL_CHAT } from "../src/chatState.js";
import { EMPTY_RUN } from "../src/runView.js";

describe("chatTime formatting", () => {
  it("never invents timestamps for missing or invalid inputs", () => {
    assert.equal(formatClockTime(null), null);
    assert.equal(formatClockTime(undefined), null);
    assert.equal(formatClockTime("not-a-date"), null);
    assert.equal(formatFullDateTime(null), null);
    assert.equal(formatDateHeading(undefined), null);
    assert.equal(sameLocalDay(null, "2026-12-15T10:00:00Z"), false);
  });

  it("formats clock time, full date/time, and relative day headings", () => {
    const now = new Date(2026, 11, 15, 14, 30, 0);
    const todayIso = new Date(2026, 11, 15, 10, 42, 0).toISOString();
    const yesterdayIso = new Date(2026, 11, 14, 18, 15, 0).toISOString();
    const olderIso = new Date(2026, 10, 3, 9, 0, 0).toISOString();

    const clock = formatClockTime(todayIso, "en-US");
    assert.ok(clock && clock.includes("10:42"));
    const full = formatFullDateTime(todayIso, "en-US");
    assert.ok(full && full.includes("2026"));

    assert.equal(formatDateHeading(todayIso, now, "en-US"), "Today");
    assert.equal(formatDateHeading(yesterdayIso, now, "en-US"), "Yesterday");
    assert.equal(formatDateHeading(olderIso, now, "en-US"), "Nov 3");
    assert.equal(sameLocalDay(todayIso, now.toISOString()), true);
    assert.equal(sameLocalDay(todayIso, yesterdayIso), false);
  });

  it("formats live elapsed timers and completed durations cleanly", () => {
    assert.equal(formatLiveElapsed(0), "0s");
    assert.equal(formatLiveElapsed(12_400), "12s");
    assert.equal(formatLiveElapsed(65_000), "1m 05s");

    assert.equal(formatCompletedDuration(null), null);
    assert.equal(formatCompletedDuration(-5), null);
    assert.equal(formatCompletedDuration(820), "0.8s");
    assert.equal(formatCompletedDuration(18_420), "18.4s");
    assert.equal(formatCompletedDuration(72_000), "1m 12s");
    assert.equal(formatCompletedDuration(120_000), "2m");
  });
});

describe("chatReducer timing metadata", () => {
  it("records live start/finish timestamps and preserves saved durations on reopen", () => {
    const askedAt = "2026-12-15T10:42:00.000Z";
    const finishedAt = "2026-12-15T10:42:18.400Z";
    let state = chatReducer(INITIAL_CHAT, {
      type: "ask",
      conversationId: "local-1",
      turnId: "t-1",
      question: "What is our leave policy?",
      view: EMPTY_RUN,
      at: askedAt,
      startedAtMs: 1_000,
    });
    const liveTurn = state.conversations[0]?.turns[0];
    assert.equal(liveTurn?.createdAt, askedAt);
    assert.equal(liveTurn?.startedAtMs, 1_000);
    assert.equal(liveTurn?.durationMs, null);

    state = chatReducer(state, {
      type: "finish",
      conversationId: "local-1",
      turnId: "t-1",
      failure: null,
      finishedAt,
      durationMs: 18_400,
    });
    const doneTurn = state.conversations[0]?.turns[0];
    assert.equal(doneTurn?.startedAtMs, null);
    assert.equal(doneTurn?.finishedAt, finishedAt);
    assert.equal(doneTurn?.durationMs, 18_400);

    // Reopening a saved turn with server duration preserves it after replay finishes
    state = chatReducer(state, {
      type: "opened",
      conversationId: "local-1",
      turns: [
        {
          id: "s-1",
          question: "Saved question",
          view: { ...EMPTY_RUN, runId: "run-1" },
          failure: null,
          running: true,
          reopening: true,
          createdAt: askedAt,
          finishedAt,
          durationMs: 14_200,
        },
      ],
    });
    state = chatReducer(state, {
      type: "finish",
      conversationId: "local-1",
      turnId: "s-1",
      failure: null,
    });
    const replayed = state.conversations[0]?.turns.find((t) => t.id === "s-1");
    assert.equal(replayed?.finishedAt, finishedAt);
    assert.equal(replayed?.durationMs, 14_200);
  });
});

it("localizes Arabic labels while preserving missing values", () => {
  const now = new Date(2026, 1, 5, 12);
  assert.equal(formatDateHeading(now.toISOString(), now, "ar-EG"), "اليوم");
  assert.equal(formatDateHeading(new Date(2026, 1, 4, 12).toISOString(), now, "ar"), "أمس");
  assert.equal(formatLiveElapsed(62000, true), "1د 2ث");
  assert.equal(formatCompletedDuration(18400, true), "18.4 ثانية");
  assert.equal(formatCompletedDuration(null, true), null);
});

it("uses canonical server timing even for a zero-duration run", () => {
  const ids = { conversationId: "local", turnId: "id" };
  const asked = chatReducer(INITIAL_CHAT, { type: "ask", ...ids, question: "Hello", view: EMPTY_RUN });
  const finished_at = "2026-12-15T09:00:00Z";
  const view = { ...EMPTY_RUN, done: {
    finished_at, duration_ms: 0, message_id: null, outcome: "cancelled" as const,
    abstention: null, verification: null, inference: null,
  } };
  const updated = chatReducer(asked, { type: "view", ...ids, view });
  const state = chatReducer(updated, { type: "finish", ...ids, failure: null, durationMs: 1200,
    finishedAt: "2026-12-15T09:00:02Z" });
  assert.equal(state.conversations[0]?.turns[0]?.durationMs, 0);
  assert.equal(state.conversations[0]?.turns[0]?.finishedAt, finished_at);
});
