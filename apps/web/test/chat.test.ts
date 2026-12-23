// Chat page state: run events fold into what a turn shows, conversations stay in
// memory per session, and each turn is an independent run.
import assert from "node:assert/strict";
import { test } from "node:test";
import { activeConversation, canRevalidate, chatReducer, INITIAL_CHAT, titleFor, type ChatState } from "../src/chatState.js";
import type { ReportEvent } from "../src/reports.js";
import { answerDocuments, applyEvent, citationKind, clarifyView, EMPTY_RUN, quotedPassages, runKind, type RunView } from "../src/runView.js";

function must<T>(value: T | null | undefined): T {
  assert.ok(value !== null && value !== undefined);
  return value;
}

function fold(events: ReportEvent[]): RunView {
  return events.reduce(applyEvent, EMPTY_RUN);
}

const status = (id: number, step: string): ReportEvent => ({
  id,
  event: "status",
  data: { run_id: "r1", step, label: step, state: "completed", inference: "fake", inference_label: "FAKE INFERENCE" },
});

test("a refusal is a refusal, not an error or an empty answer", () => {
  const view = fold([
    status(1, "accepted"),
    status(2, "retrieval"),
    {
      id: 3,
      event: "done",
      data: {
        outcome: "abstained",
        abstention: { code: "no_sources", message: "I couldn't find information in documents you can access that answers this." },
        verification: null,
        message_id: null,
        inference: "fake",
      },
    },
  ]);
  assert.equal(runKind(view, null), "refusal");
  assert.equal(view.runId, "r1");
  assert.equal(view.fakeLabel, "FAKE INFERENCE");
  assert.equal(view.lastId, 3);
});

test("a published document answer keeps sentences and citations in order", () => {
  const view = fold([
    status(1, "accepted"),
    { id: 2, event: "token", data: { part: "text", text: "Collections lagged.", citations: ["c1"] } },
    { id: 3, event: "citation", data: { citation_id: "c1", document_id: "d1", title: "Q1 commentary", version: 1 } },
    { id: 4, event: "done", data: { outcome: "published", abstention: null, verification: { label: "answer_quotes_verified_dev_checked" } } },
  ]);
  assert.equal(runKind(view, null), "answer");
  assert.deepEqual(view.sentences, [{ text: "Collections lagged.", citations: ["c1"] }]);
  assert.equal(citationKind(must(view.citations[0])), "document");
});

test("a published SQL report is a report and its citations open evidence", () => {
  const view = fold([
    { id: 1, event: "token", data: { part: "table", title: "Fulfilled sales, Q1 2026", table: { columns: [], rows: [] }, definition: null } },
    { id: 2, event: "citation", data: { citation_id: "c2", evidence_id: "e1", row: 0, column: "net_sales", label: "Net sales" } },
    { id: 3, event: "done", data: { outcome: "published", abstention: null, verification: { label: "figures_verified_narrative_dev_checked" } } },
  ]);
  assert.equal(runKind(view, null), "report");
  assert.equal(citationKind(must(view.citations[0])), "evidence");
});

test("stream errors and client failures render as errors; unfinished runs as running", () => {
  assert.equal(runKind(fold([{ id: null, event: "error", data: { code: "pack_disabled", message: "x" } }]), null), "error");
  assert.equal(runKind(EMPTY_RUN, "Could not reach the API."), "error");
  assert.equal(runKind(fold([status(1, "accepted")]), null), "running");
  // a repeated step replaces the earlier state instead of duplicating it
  assert.equal(fold([status(1, "sql"), status(2, "sql")]).steps.length, 1);
});

test("conversations: ask creates one, new chat returns to the empty screen, select switches", () => {
  let s: ChatState = INITIAL_CHAT;
  s = chatReducer(s, { type: "ask", conversationId: "c1", turnId: "t1", question: "First question?", view: EMPTY_RUN });
  assert.equal(s.activeId, "c1");
  assert.equal(activeConversation(s)?.title, "First question?");
  s = chatReducer(s, { type: "ask", conversationId: "c1", turnId: "t2", question: "Second?", view: EMPTY_RUN });
  assert.equal(activeConversation(s)?.turns.length, 2);
  s = chatReducer(s, { type: "new" });
  assert.equal(activeConversation(s), null);
  s = chatReducer(s, { type: "ask", conversationId: "c2", turnId: "t3", question: "Other", view: EMPTY_RUN });
  assert.deepEqual(s.conversations.map((c) => c.id), ["c2", "c1"]); // newest first
  s = chatReducer(s, { type: "select", id: "c1" });
  assert.equal(activeConversation(s)?.turns[1]?.question, "Second?");
  s = chatReducer(s, { type: "select", id: "missing" });
  assert.equal(s.activeId, "c1");
});

test("turn updates go to the right turn even when another conversation is active", () => {
  let s: ChatState = INITIAL_CHAT;
  s = chatReducer(s, { type: "ask", conversationId: "c1", turnId: "t1", question: "Slow", view: EMPTY_RUN });
  s = chatReducer(s, { type: "new" });
  s = chatReducer(s, { type: "ask", conversationId: "c2", turnId: "t2", question: "Fast", view: EMPTY_RUN });
  const view = fold([status(1, "accepted")]);
  s = chatReducer(s, { type: "view", conversationId: "c1", turnId: "t1", view });
  s = chatReducer(s, { type: "finish", conversationId: "c1", turnId: "t1", failure: null });
  const c1 = must(s.conversations.find((c) => c.id === "c1"));
  assert.equal(must(c1.turns[0]).view.steps.length, 1);
  assert.equal(must(c1.turns[0]).running, false);
  assert.equal(must(must(s.conversations.find((c) => c.id === "c2")).turns[0]).running, true);
});

test("a question the app asks itself opens no other chat and revives no deleted one", () => {
  let s: ChatState = INITIAL_CHAT;
  s = chatReducer(s, { type: "ask", conversationId: "c1", turnId: "t1", question: "Two things", view: EMPTY_RUN });
  s = chatReducer(s, { type: "ask", conversationId: "c2", turnId: "t2", question: "Other", view: EMPTY_RUN });
  s = chatReducer(s, { type: "ask", conversationId: "c1", turnId: "t3", question: "Second thing", view: EMPTY_RUN, quiet: true });
  assert.equal(s.activeId, "c2");
  assert.equal(must(s.conversations.find((c) => c.id === "c1")).turns.length, 2);
  s = chatReducer(s, { type: "removed", conversationId: "c1" });
  s = chatReducer(s, { type: "ask", conversationId: "c1", turnId: "t4", question: "Third", view: EMPTY_RUN, quiet: true });
  assert.ok(!s.conversations.some((c) => c.id === "c1"));
});

test("long questions get a short title", () => {
  const title = titleFor("  What were net (tax-exclusive) fulfilled sales for Q1 2026, in USD?  ");
  assert.ok(title.length <= 48);
  assert.ok(title.endsWith("…"));
});

// --- M8: automatic routing labels and saved chats ---------------------------------------

test("the handler label comes from the run's first event and survives later events", () => {
  const first: ReportEvent = {
    id: 1,
    event: "status",
    data: { step: "accepted", state: "completed", label: "Accepted", handler: "documents", handler_label: "Documents" },
  };
  const view = fold([first, status(2, "retrieval"), status(3, "answer")]);
  assert.equal(view.handler, "documents");
  assert.equal(view.handlerLabel, "Documents");
});

test("a clarifying question is its own kind, not a refusal", () => {
  const live = fold([
    { id: 1, event: "status", data: { step: "routing", state: "completed", label: "Needs detail", handler: "clarify", handler_label: "Clarifying question" } },
    {
      id: 2,
      event: "done",
      data: { outcome: "abstained", message_id: null, verification: null, inference: null, handler: "clarify", abstention: { code: "clarification_needed", message: "Which one?" } },
    },
  ]);
  assert.equal(runKind(live, null), "clarify");
  const saved = clarifyView("Which one?");
  assert.equal(runKind(saved, null), "clarify");
  assert.equal(saved.handlerLabel, "Clarifying question");
  assert.equal(saved.done?.abstention?.message, "Which one?");
  const refused = fold([
    { id: 1, event: "done", data: { outcome: "abstained", message_id: null, verification: null, inference: null, abstention: { code: "no_sources", message: "None." } } },
  ]);
  assert.equal(runKind(refused, null), "refusal");
});

test("saved chats: the server list fills Recents, a new chat is bound to its server id", () => {
  let s: ChatState = INITIAL_CHAT;
  s = chatReducer(s, { type: "ask", conversationId: "local-1", turnId: "t1", question: "hello", view: EMPTY_RUN });
  s = chatReducer(s, {
    type: "saved",
    items: [
      { serverId: "srv-a", title: "Older chat" },
      { serverId: "srv-b", title: "Oldest chat" },
    ],
  });
  // The chat still waiting for its first reply stays on top with its turns.
  assert.deepEqual(s.conversations.map((c) => c.id), ["local-1", "srv-a", "srv-b"]);
  assert.equal(must(s.conversations[1]).loaded, false);
  s = chatReducer(s, { type: "bind", conversationId: "local-1", serverId: "srv-new" });
  assert.equal(must(s.conversations[0]).serverId, "srv-new");
  // A later list without it (read before it was saved) keeps it; one with it merges.
  s = chatReducer(s, { type: "saved", items: [{ serverId: "srv-a", title: "Older chat" }] });
  assert.deepEqual(s.conversations.map((c) => c.id), ["local-1", "srv-a"]);
  s = chatReducer(s, {
    type: "saved",
    items: [
      { serverId: "srv-new", title: "hello" },
      { serverId: "srv-a", title: "Older chat" },
    ],
  });
  assert.deepEqual(s.conversations.map((c) => c.id), ["local-1", "srv-a"]);
  assert.equal(must(s.conversations[0]).turns.length, 1);
});

test("saved chats: opening loads the turns once; asking moves the chat to the top", () => {
  let s: ChatState = chatReducer(INITIAL_CHAT, {
    type: "saved",
    items: [
      { serverId: "srv-a", title: "A" },
      { serverId: "srv-b", title: "B" },
    ],
  });
  s = chatReducer(s, { type: "select", id: "srv-b" });
  s = chatReducer(s, {
    type: "opened",
    conversationId: "srv-b",
    turns: [{ id: "s-1", question: "Old question", view: clarifyView("Which one?"), failure: null, running: false }],
  });
  const b = must(activeConversation(s));
  assert.equal(b.loaded, true);
  assert.equal(must(b.turns[0]).question, "Old question");
  s = chatReducer(s, { type: "ask", conversationId: "srv-b", turnId: "t2", question: "Follow-up", view: EMPTY_RUN });
  assert.deepEqual(s.conversations.map((c) => c.id), ["srv-b", "srv-a"]);
  assert.equal(must(s.conversations[0]).serverId, "srv-b"); // appends to the saved chat
});

test("saved chats: a deleted chat leaves Recents and closes when open", () => {
  let s: ChatState = chatReducer(INITIAL_CHAT, {
    type: "saved",
    items: [
      { serverId: "srv-a", title: "A" },
      { serverId: "srv-b", title: "B" },
    ],
  });
  s = chatReducer(s, { type: "select", id: "srv-a" });
  s = chatReducer(s, { type: "removed", conversationId: "srv-a" });
  assert.equal(s.activeId, null);
  assert.deepEqual(s.conversations.map((c) => c.id), ["srv-b"]);
  s = chatReducer(s, { type: "select", id: "srv-b" });
  s = chatReducer(s, { type: "removed", conversationId: "srv-a" });
  assert.equal(s.activeId, "srv-b");
});

test("reopening a chat hides every saved answer until it is replayed, every time", () => {
  const cited = fold([
    { id: 1, event: "status", data: { step: "accepted", state: "completed", label: "Accepted", run_id: "run-1", handler: "documents", handler_label: "Documents" } },
    { id: 2, event: "token", data: { part: "text", text: "Collections lagged revenue.", citations: ["c1"] } },
    { id: 3, event: "citation", data: { citation_id: "c1", document_id: "d1", title: "Q1 2026 finance commentary", quote: "370 open invoices" } },
    { id: 4, event: "done", data: { outcome: "published", message_id: "m", verification: null, abstention: null, inference: "fake" } },
  ]);
  let s: ChatState = chatReducer(INITIAL_CHAT, { type: "saved", items: [{ serverId: "srv-a", title: "Why?" }] });
  const turns = [
    { id: "s-1", question: "Why did collections lag?", view: cited, failure: null, running: false },
    { id: "s-2", question: "the numbers?", view: clarifyView("Which one?"), failure: null, running: false },
  ];
  s = chatReducer(s, { type: "opened", conversationId: "srv-a", turns });
  s = chatReducer(s, { type: "select", id: "srv-a" });
  for (let reopen = 0; reopen < 2; reopen++) {
    assert.equal(canRevalidate(must(activeConversation(s))), true);
    s = chatReducer(s, { type: "revalidating", conversationId: "srv-a" });
    const [answer, clarify] = must(activeConversation(s)).turns;
    // The cited answer: no text, no citation, no result; only the question and label remain.
    assert.deepEqual(must(answer).view.sentences, []);
    assert.deepEqual(must(answer).view.citations, []);
    assert.equal(must(answer).view.done, null);
    assert.equal(must(answer).view.runId, "run-1");
    assert.equal(must(answer).view.handlerLabel, "Documents");
    assert.equal(must(answer).question, "Why did collections lag?");
    assert.equal(must(answer).reopening, true);
    assert.equal(runKind(must(answer).view, null), "running");
    // A second reopen while it is being re-checked is allowed (it restarts the replay).
    assert.equal(canRevalidate(must(activeConversation(s))), true);
    // The clarifying question (no run, no company content) is unchanged.
    assert.equal(must(clarify).view.done?.abstention?.message, "Which one?");
    // The replay ends with the server's refusal: the old answer does not come back.
    s = chatReducer(s, {
      type: "view",
      conversationId: "srv-a",
      turnId: "s-1",
      view: applyEvent(must(answer).view, { id: null, event: "error", data: { code: "access_revoked", message: "You no longer have access to this report." } }),
    });
    s = chatReducer(s, { type: "finish", conversationId: "srv-a", turnId: "s-1", failure: null });
    const after = must(must(activeConversation(s)).turns[0]);
    assert.equal(runKind(after.view, null), "error");
    assert.deepEqual(after.view.sentences, []);
    assert.deepEqual(after.view.citations, []);
    assert.equal(after.reopening, false);
  }
});

test("reopening during a newer live reply hides and re-checks the older answer, and keeps the live reply", () => {
  const cited = fold([
    { id: 1, event: "status", data: { step: "accepted", state: "completed", label: "Accepted", run_id: "run-old", handler: "documents", handler_label: "Documents" } },
    { id: 2, event: "token", data: { part: "text", text: "Collections lagged revenue.", citations: ["c1"] } },
    { id: 3, event: "citation", data: { citation_id: "c1", document_id: "d1", title: "Q1 2026 finance commentary", quote: "370 open invoices" } },
    { id: 4, event: "done", data: { outcome: "published", message_id: "m", verification: null, abstention: null, inference: "gateway" } },
  ]);
  // A saved chat with the older cited answer; a newer question is streaming live.
  let s: ChatState = chatReducer(INITIAL_CHAT, { type: "saved", items: [{ serverId: "srv-a", title: "Why?" }] });
  s = chatReducer(s, {
    type: "opened",
    conversationId: "srv-a",
    turns: [{ id: "s-1", question: "Why did collections lag?", view: cited, failure: null, running: false }],
  });
  s = chatReducer(s, { type: "select", id: "srv-a" });
  s = chatReducer(s, { type: "ask", conversationId: "srv-a", turnId: "t-live", question: "hello", view: EMPTY_RUN });
  const liveStart = fold([{ id: 1, event: "status", data: { step: "accepted", state: "completed", label: "Accepted", run_id: "run-live", handler: "general", handler_label: "General" } }]);
  s = chatReducer(s, { type: "view", conversationId: "srv-a", turnId: "t-live", view: liveStart });
  assert.equal(canRevalidate(must(activeConversation(s))), true); // not blocked by the live reply

  // Reopen: the older answer is hidden at once; the live reply is untouched.
  s = chatReducer(s, { type: "revalidating", conversationId: "srv-a" });
  let [older, live] = must(activeConversation(s)).turns;
  assert.deepEqual(must(older).view.sentences, []);
  assert.deepEqual(must(older).view.citations, []);
  assert.equal(must(older).reopening, true);
  assert.equal(must(live).id, "t-live");
  assert.equal(must(live).view.handlerLabel, "General");
  assert.equal(must(live).running, true);

  // The server's saved turns arrive (both runs): the live turn is kept, not replaced.
  s = chatReducer(s, {
    type: "opened",
    conversationId: "srv-a",
    turns: [
      { id: "s-1", question: "Why did collections lag?", view: { ...EMPTY_RUN, runId: "run-old", handler: "documents", handlerLabel: "Documents" }, failure: null, running: true, reopening: true },
      { id: "s-2", question: "hello", view: { ...EMPTY_RUN, runId: "run-live" }, failure: null, running: true, reopening: true },
    ],
  });
  [older, live] = must(activeConversation(s)).turns;
  assert.equal(must(activeConversation(s)).turns.length, 2);
  assert.equal(must(live).id, "t-live");
  assert.equal(must(live).reopening, undefined);

  // The live reply keeps streaming and finishes normally.
  const liveDone = applyEvent(
    applyEvent(liveStart, { id: 2, event: "token", data: { part: "text", text: "Hello! How can I help?", citations: [] } }),
    { id: 3, event: "done", data: { outcome: "published", message_id: "m2", verification: null, abstention: null, inference: "gateway" } },
  );
  s = chatReducer(s, { type: "view", conversationId: "srv-a", turnId: "t-live", view: liveDone });
  s = chatReducer(s, { type: "finish", conversationId: "srv-a", turnId: "t-live", failure: null });
  // The older answer's replay ends with the server's refusal: it stays hidden.
  s = chatReducer(s, {
    type: "view",
    conversationId: "srv-a",
    turnId: "s-1",
    view: applyEvent(must(older).view, { id: null, event: "error", data: { code: "access_revoked", message: "No access." } }),
  });
  s = chatReducer(s, { type: "finish", conversationId: "srv-a", turnId: "s-1", failure: null });
  [older, live] = must(activeConversation(s)).turns;
  assert.equal(runKind(must(older).view, null), "error");
  assert.deepEqual(must(older).view.citations, []);
  assert.deepEqual(must(older).view.sentences, []);
  assert.equal(runKind(must(live).view, null), "answer");
  assert.equal(must(live).view.sentences[0]?.text, "Hello! How can I help?");
  assert.equal(must(live).running, false);
});

test("an unsaved chat (no server id yet) is not revalidated", () => {
  const unsaved = chatReducer(INITIAL_CHAT, { type: "ask", conversationId: "local-2", turnId: "t2", question: "x", view: EMPTY_RUN });
  assert.equal(canRevalidate(must(activeConversation(unsaved))), false);
});

test("a newer reply that finishes while the history is loading is kept, not left re-checking", () => {
  const cited = fold([
    { id: 1, event: "status", data: { step: "accepted", state: "completed", label: "Accepted", run_id: "run-old", handler: "documents", handler_label: "Documents" } },
    { id: 2, event: "token", data: { part: "text", text: "Collections lagged revenue.", citations: ["c1"] } },
    { id: 3, event: "citation", data: { citation_id: "c1", document_id: "d1", title: "Q1 2026 finance commentary", quote: "370 open invoices" } },
    { id: 4, event: "done", data: { outcome: "published", message_id: "m", verification: null, abstention: null, inference: "gateway" } },
  ]);
  let s: ChatState = chatReducer(INITIAL_CHAT, { type: "saved", items: [{ serverId: "srv-a", title: "Why?" }] });
  s = chatReducer(s, {
    type: "opened",
    conversationId: "srv-a",
    turns: [{ id: "s-1", question: "Why did collections lag?", view: cited, failure: null, running: false }],
  });
  s = chatReducer(s, { type: "select", id: "srv-a" });
  s = chatReducer(s, { type: "ask", conversationId: "srv-a", turnId: "t-live", question: "hello", view: EMPTY_RUN });
  const liveStart = fold([{ id: 1, event: "status", data: { step: "accepted", state: "completed", label: "Accepted", run_id: "run-live", handler: "general", handler_label: "General" } }]);
  s = chatReducer(s, { type: "view", conversationId: "srv-a", turnId: "t-live", view: liveStart });

  // Reopen; while the history request is in flight, the live reply finishes.
  s = chatReducer(s, { type: "revalidating", conversationId: "srv-a" });
  const liveDone = applyEvent(
    applyEvent(liveStart, { id: 2, event: "token", data: { part: "text", text: "Hello! How can I help?", citations: [] } }),
    { id: 3, event: "done", data: { outcome: "published", message_id: "m2", verification: null, abstention: null, inference: "gateway" } },
  );
  s = chatReducer(s, { type: "view", conversationId: "srv-a", turnId: "t-live", view: liveDone });
  s = chatReducer(s, { type: "finish", conversationId: "srv-a", turnId: "t-live", failure: null });

  // The history arrives (both runs): the finished reply is kept with its content.
  s = chatReducer(s, {
    type: "opened",
    conversationId: "srv-a",
    turns: [
      { id: "s-1", question: "Why did collections lag?", view: { ...EMPTY_RUN, runId: "run-old", handler: "documents", handlerLabel: "Documents" }, failure: null, running: true, reopening: true },
      { id: "s-2", question: "hello", view: { ...EMPTY_RUN, runId: "run-live", handler: "general", handlerLabel: "General" }, failure: null, running: true, reopening: true },
    ],
  });
  const [older, newer] = must(activeConversation(s)).turns;
  assert.equal(must(activeConversation(s)).turns.length, 2);
  assert.equal(must(newer).id, "t-live");
  assert.equal(must(newer).running, false);
  assert.equal(runKind(must(newer).view, null), "answer");
  assert.equal(must(newer).view.sentences[0]?.text, "Hello! How can I help?");
  // The older answer is still hidden, waiting for its own replay.
  assert.equal(must(older).reopening, true);
  assert.deepEqual(must(older).view.citations, []);

  // A later reopen hides the (now completed) newer reply too and re-checks it.
  s = chatReducer(s, { type: "revalidating", conversationId: "srv-a" });
  const hidden = must(must(activeConversation(s)).turns[1]);
  assert.equal(hidden.reopening, true);
  assert.deepEqual(hidden.view.sentences, []);
});

test("Media lists each document an answer used once, newest first", () => {
  const view = (runId: string, ids: [string, string | undefined][], outcome = "published"): RunView => ({
    ...EMPTY_RUN,
    runId,
    citations: ids.map(([citation_id, document_id]) =>
      document_id ? { citation_id, document_id, version: 1 } : { citation_id, evidence_id: "e" },
    ),
    done: { outcome } as unknown as RunView["done"],
  });
  const found = answerDocuments([
    { id: "t-1", view: view("r1", [["c1", "leave"], ["c2", "it"]]) },
    { id: "t-2", view: view("r2", [["c1", undefined]]) }, // a sales report: SQL evidence only
    { id: "t-3", view: view("r3", [["c1", "leave"], ["c2", "leave"]]) },
    { id: "t-4", view: view("r4", [["c1", "secret"]], "failed") },
  ]);
  assert.deepEqual(
    found.map((d) => [d.key, d.runId, d.numbers]),
    [
      ["leave/1", "r3", [1, 2]],
      ["it/1", "r1", [2]],
    ],
  );
});

test("an Arabic question keeps the Arabic reply beside the exact English quote", () => {
  const view = fold([
    status(1, "accepted"),
    status(2, "translation"),
    { id: 3, event: "token", data: { part: "text", text: "Staff get 21 days.", arabic: "يحصل الموظفون على 21 يومًا.", citations: ["c1"] } },
    { id: 4, event: "citation", data: { citation_id: "c1", document_id: "d1", title: "Leave policy", version: 1, quote: "21 working days" } },
    { id: 5, event: "done", data: { outcome: "published", abstention: null, verification: null } },
  ]);
  assert.deepEqual(view.sentences, [{ text: "Staff get 21 days.", citations: ["c1"], arabic: "يحصل الموظفون على 21 يومًا." }]);
  assert.deepEqual(quotedPassages(view).map((c) => c.quote), ["21 working days"]);
  const report = fold([
    { id: 1, event: "token", data: { part: "table", title: "Fulfilled sales", table: { columns: [], rows: [] }, definition: null, arabic: "المبيعات المنفذة" } },
  ]);
  assert.equal(report.arabicSummary, "المبيعات المنفذة");
});

test("an Arabic quote keeps its own words beside the English it was checked against", () => {
  const quote = "مدة ضمان كل جهاز سنتان من تاريخ الشراء.";
  const translation = "Each device has a warranty of two years from purchase.";
  const cited: ReportEvent = {
    id: 2,
    event: "citation",
    data: { citation_id: "c1", document_id: "d1", title: "Devices", version: 1, quote, translation },
  };
  const [citation] = quotedPassages(fold([status(1, "accepted"), cited]));
  assert.equal(must(citation).quote, quote);
  assert.equal(must(citation).translation, translation);
});
