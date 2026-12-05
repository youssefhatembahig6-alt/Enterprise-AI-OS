/** Back and forward between pages and chats. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { startTrail, stepTo, visit, type Place, type Trail } from "../src/trail.js";

const home: Place = { view: "chat", chat: null };
const a: Place = { view: "chat", chat: "a" };
const b: Place = { view: "chat", chat: "b" };
const files: Place = { view: "files", chat: null };
const all = () => true;
const walk = (...places: Place[]) => places.reduce<Trail>((t, p) => visit(t, p), startTrail(home));

test("a new trail has nowhere to go", () => {
  const t = startTrail(home);
  assert.equal(stepTo(t, -1, all), null);
  assert.equal(stepTo(t, 1, all), null);
  assert.equal(visit(t, { ...home }), t);
});

test("back, forward, and a new place drops what was ahead", () => {
  let t = walk(a, files, b);
  assert.equal(stepTo(t, -1, all), 2);
  t = { ...t, at: 2 };
  assert.equal(visit(t, files), t); // arriving there adds nothing
  assert.equal(stepTo(t, 1, all), 3);
  t = visit({ ...t, at: 1 }, b);
  assert.deepEqual(t, { places: [home, a, b], at: 2 });
});

test("deleted chats and repeats are passed over", () => {
  const t = walk(a, b, a);
  assert.equal(stepTo(t, -1, (id) => id !== "b"), 0);
  assert.equal(stepTo({ ...t, at: 0 }, 1, () => false), null);
});

test("the trail is limited", () => {
  let t = startTrail(home);
  for (let i = 0; i < 300; i++) t = visit(t, { view: "chat", chat: `c${i}` });
  assert.equal(t.places.length, 100);
  assert.equal(t.at, 99);
});
