// Session renewal (ADR 0101): requests send the newest token, an open app keeps its session,
// and only the server's refusal ends it.
import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { bearer, forgetToken, keepSession, renewDelay, setRenewed, type RenewResult } from "../src/sessionToken.js";

const MIN = 60_000;

test("requests made with the sign-in token send the newest one", () => {
  assert.equal(bearer("a"), "Bearer a");
  setRenewed("a", "a2");
  assert.equal(bearer("a"), "Bearer a2");
  assert.equal(bearer("b"), "Bearer b");
  forgetToken("a");
  assert.equal(bearer("a"), "Bearer a");
});

test("renews well before the expiry, also when this computer's clock is wrong", () => {
  const now = Date.parse("2026-12-05T10:00:00Z");
  const at = (minutes: number) => new Date(now + minutes * MIN).toISOString();
  assert.equal(renewDelay(at(15), now), 5 * MIN);
  assert.equal(renewDelay(at(4), now), 2 * MIN);
  assert.equal(renewDelay(at(75), now), 5 * MIN); // clock an hour behind
  assert.equal(renewDelay(at(-45), now), 30_000); // clock an hour ahead
  assert.equal(renewDelay("not a date", now), 30_000);
});

const settle = async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
};

test("keeps trying after a failure and ends only on refusal", async (t) => {
  mock.timers.enable({ apis: ["setTimeout", "Date"] });
  t.after(() => mock.timers.reset());
  const results: RenewResult[] = [
    { kind: "renewed", expiresAt: new Date(20 * MIN).toISOString() },
    { kind: "failed" },
    { kind: "ended" },
  ];
  let calls = 0;
  let ended = 0;
  keepSession(new Date(15 * MIN).toISOString(), () => Promise.resolve(results[calls++] as RenewResult), () => ended++);
  mock.timers.tick(5 * MIN);
  await settle();
  assert.equal(calls, 1);
  mock.timers.tick(5 * MIN);
  await settle();
  assert.deepEqual([calls, ended], [2, 0]);
  mock.timers.tick(30_000);
  await settle();
  assert.deepEqual([calls, ended], [3, 1]);
  mock.timers.tick(60 * MIN);
  await settle();
  assert.equal(calls, 3);
});

test("stops at sign-out, also while a renewal is on its way", async (t) => {
  mock.timers.enable({ apis: ["setTimeout", "Date"] });
  t.after(() => mock.timers.reset());
  let finish: (r: RenewResult) => void = () => undefined;
  let ended = 0;
  const stop = keepSession(new Date(15 * MIN).toISOString(), () => new Promise((r) => { finish = r; }), () => ended++);
  mock.timers.tick(5 * MIN);
  stop();
  finish({ kind: "ended" });
  await settle();
  assert.equal(ended, 0);
});
