// M8 model status button: Connected only after the backend confirmed the pinned model and
// authenticated gateway access; every other state says what is wrong.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { ModelStatus } from "../src/api.js";
import { canSend, composerNotice, mayBeBrief, statusButton } from "../src/modelStatusView.js";

const PINNED = { model: "Qwen/Qwen3-8B-AWQ", revision: "4da05a8edb55c6046cce958586c33b61da07bb79" };

function status(over: Partial<ModelStatus>): ModelStatus {
  return { mode: "gateway", verified: false, authenticated: false, chat: null, engine: null, error: null, label: null, checked_at: 0, ...over };
}

test("connected only with verified pinned model and authenticated gateway access", () => {
  const ok = statusButton({ kind: "status", status: status({ verified: true, authenticated: true, chat: PINNED }) });
  assert.equal(ok.label, "Connected · Qwen3-8B-AWQ");
  assert.equal(ok.tone, "ok");
  assert.match(ok.title, /4da05a8edb55c6046cce958586c33b61da07bb79/);
  // Served revision verified but the token was not accepted: not connected.
  const noAuth = statusButton({ kind: "status", status: status({ verified: true, authenticated: false, chat: PINNED }) });
  assert.equal(noAuth.label, "Real model offline");
});

test("offline, fake, checking, backend and session states", () => {
  const off = statusButton({ kind: "status", status: status({ error: "unavailable" }) });
  assert.equal(off.label, "Real model offline");
  assert.match(off.title, /could not be reached/);
  assert.match(statusButton({ kind: "status", status: status({ error: "auth_failed" }) }).title, /rejected the server's token/);
  // The employee-facing chat is real-model only: the fake double reads as offline.
  assert.equal(statusButton({ kind: "status", status: status({ mode: "fake" }) }).label, "Real model offline");
  assert.equal(statusButton({ kind: "status", status: status({ mode: "fake" }) }, true).label, "FAKE model (test build)");
  const qwenDown = statusButton({ kind: "status", status: status({ error: "chat_server_down" }) });
  assert.equal(qwenDown.label, "Real model offline");
  assert.match(qwenDown.title, /Qwen chat server is not running/);
  // A 429 from the gateway: it is up, so it is neither offline nor unreachable.
  const busy = statusButton({ kind: "status", status: status({ error: "busy" }) });
  assert.equal(busy.label, "Model busy");
  assert.match(busy.title, /is up, but busy/);
  assert.doesNotMatch(busy.title, /reached/);
  assert.equal(statusButton({ kind: "checking" }).label, "Checking model connection…");
  assert.equal(statusButton({ kind: "backend_offline" }).label, "Backend offline");
  assert.equal(statusButton({ kind: "session_ended" }).label, "Session ended");
});

test("sending is allowed only while the backend verified the pinned real model", () => {
  const connected = { kind: "status", status: status({ verified: true, authenticated: true, chat: PINNED }) } as const;
  assert.equal(canSend(connected), true);
  for (const blocked of [
    { kind: "status", status: status({ error: "unavailable" }) },
    { kind: "status", status: status({ error: "not_configured" }) },
    { kind: "status", status: status({ error: "chat_server_down" }) },
    { kind: "status", status: status({ verified: true, authenticated: false, chat: PINNED }) },
    { kind: "status", status: status({ mode: "fake" }) },
    { kind: "checking" },
    { kind: "backend_offline" },
    { kind: "session_ended" },
  ] as const) {
    assert.equal(canSend(blocked), false, JSON.stringify(blocked));
  }
  // Only an automated-test build may use the labelled fake double.
  assert.equal(canSend({ kind: "status", status: status({ mode: "fake" }) }, true), true);
  assert.equal(canSend({ kind: "status", status: status({ error: "unavailable" }) }, true), false);
});

test("only a short break after a working connection is checked again first", () => {
  const connected = { kind: "status", status: status({ verified: true, authenticated: true, chat: PINNED }) } as const;
  const failed = (error: string) => ({ kind: "status", status: status({ error }) }) as const;
  for (const brief of [failed("unavailable"), failed("timeout"), { kind: "backend_offline" } as const]) {
    assert.equal(mayBeBrief(connected, brief), true);
    assert.equal(mayBeBrief({ kind: "checking" }, brief), false);
    assert.equal(mayBeBrief(failed("unavailable"), brief), false);
  }
  for (const real of [failed("auth_failed"), failed("chat_server_down"), failed("revision_mismatch"), { kind: "session_ended" } as const, connected]) {
    assert.equal(mayBeBrief(connected, real), false);
  }
});

// QA 2026-12-05: "Real model offline" showed during the initial readiness check, before any
// answer had arrived. Until it does, the chat says it is checking.
test("before the first readiness answer: checking, never offline", () => {
  const checking = { kind: "checking" } as const;
  assert.equal(statusButton(checking).label, "Checking model connection…");
  assert.equal(statusButton(checking).tone, "unknown");
  assert.equal(composerNotice(checking, canSend(checking)), "checking");
});

test("after the answer: healthy is no note; a real offline state is offline", () => {
  const healthy = { kind: "status", status: status({ verified: true, authenticated: true, chat: PINNED }) } as const;
  assert.equal(composerNotice(healthy, canSend(healthy)), null);
  for (const offline of [
    { kind: "status", status: status({ error: "unavailable" }) },
    { kind: "status", status: status({ mode: "fake" }) },
    { kind: "backend_offline" },
  ] as const) {
    assert.equal(composerNotice(offline, canSend(offline)), "offline");
  }
});

test("a revision mismatch names the differing pinned value in the tooltip (review Dec 10)", () => {
  const b = statusButton({
    kind: "status",
    status: status({ error: "revision_mismatch", detail: "gpu_memory_utilization 0.65, expected 0.75" }),
  });
  assert.equal(b.label, "Real model offline");
  assert.match(b.title, /not serving the pinned model and revision\. \(gpu_memory_utilization 0\.65, expected 0\.75\)/);
});
