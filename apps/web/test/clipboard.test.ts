// Dec 8 2026: Copy in the chat's selection menu did nothing in the desktop app, which
// refuses the clipboard permission that navigator.clipboard needs.
import assert from "node:assert/strict";
import { test } from "node:test";
import { copyText } from "../src/clipboard.js";

const refused = () => Promise.reject(new Error("NotAllowedError"));

test("the live selection is copied with the page's copy command when the clipboard API is refused", async () => {
  let copied = 0;
  const ok = await copyText("USD 25", { selectedText: () => "USD 25", execCopy: () => (copied++, true), writeText: refused });
  assert.equal(ok, true);
  assert.equal(copied, 1);
});

test("a lost selection falls back to the clipboard API", async () => {
  const written: string[] = [];
  const ok = await copyText("USD 25", {
    selectedText: () => "",
    execCopy: () => assert.fail("must not copy an empty selection"),
    writeText: async (t) => void written.push(t),
  });
  assert.equal(ok, true);
  assert.deepEqual(written, ["USD 25"]);
});

test("both refused reports failure instead of throwing", async () => {
  assert.equal(await copyText("x", { selectedText: () => "x", execCopy: () => false, writeText: refused }), false);
  assert.equal(await copyText("x", {}), false);
});
