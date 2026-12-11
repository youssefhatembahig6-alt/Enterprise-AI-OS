// Dec 11 2026: the sidebar is resized by dragging its right edge.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  clampWidth,
  dragTarget,
  keyWidth,
  maxWidth,
  parseWidth,
  SIDE_DEFAULT,
  SIDE_MAX,
  SIDE_MIN,
} from "../src/sideWidth.js";

test("a drag inside the limits keeps its width", () => {
  assert.deepEqual(dragTarget(320.4, 1600), { hide: false, width: 320 });
});

test("a drag past the limits stops at the minimum or the maximum", () => {
  assert.deepEqual(dragTarget(160, 1600), { hide: false, width: SIDE_MIN });
  assert.deepEqual(dragTarget(900, 1600), { hide: false, width: SIDE_MAX });
});

test("a drag almost to the rail hides the sidebar", () => {
  assert.deepEqual(dragTarget(80, 1600), { hide: true });
  assert.deepEqual(dragTarget(-20, 1600), { hide: true });
});

test("a narrow window leaves the chat canvas its room", () => {
  // 1000 - rail 56 - canvas 420 = 524, above the 440 cap; 800 leaves 324.
  assert.equal(maxWidth(1000), SIDE_MAX);
  assert.equal(maxWidth(800), 324);
  assert.equal(clampWidth(400, 800), 324);
  // Never below the minimum, however small the window.
  assert.equal(maxWidth(500), SIDE_MIN);
});

test("arrow keys move the handle; Home and End jump to the ends; other keys are ignored", () => {
  assert.equal(keyWidth(264, "ArrowRight", false, 1600), 280);
  assert.equal(keyWidth(264, "ArrowLeft", true, 1600), SIDE_MIN);
  assert.equal(keyWidth(264, "Home", false, 1600), SIDE_MIN);
  assert.equal(keyWidth(264, "End", false, 1600), SIDE_MAX);
  assert.equal(keyWidth(264, "Enter", false, 1600), null);
});

test("a missing or unusable stored width falls back to the default", () => {
  assert.equal(parseWidth(null), SIDE_DEFAULT);
  assert.equal(parseWidth("wide"), SIDE_DEFAULT);
  assert.equal(parseWidth("9000"), SIDE_DEFAULT);
  assert.equal(parseWidth("10"), SIDE_DEFAULT);
  assert.equal(parseWidth("333"), 333);
  assert.equal(clampWidth(Number.NaN, 1600), SIDE_DEFAULT);
});
