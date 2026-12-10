// Review Dec 10 2026 (F10): cited Markdown passages read as text, not markup.
import assert from "node:assert/strict";
import { test } from "node:test";
import { isMarkdownFile, plainMarkdown, startsLine } from "../src/markdownText.js";

test("headings, bold, bullets, code and rules become plain text", () => {
  const raw = "## Discount approval\n\n**Approval:** the sales manager\n- up to 10%\n  * nested\n---\nUse `CRM`.";
  assert.equal(
    plainMarkdown(raw),
    "Discount approval\n\nApproval: the sales manager\n• up to 10%\n  • nested\n\nUse CRM.",
  );
});

test("a piece that starts mid-line keeps its first line as is", () => {
  assert.equal(plainMarkdown("- not a bullet here\n- a bullet", false), "- not a bullet here\n• a bullet");
  assert.equal(startsLine(""), true);
  assert.equal(startsLine("text\n"), true);
  assert.equal(startsLine("text "), false);
});

test("ordinary text is unchanged, and only .md files are rewritten", () => {
  const text = "Leave requires 2 * 3 days notice; rate 5% - 10%.";
  assert.equal(plainMarkdown(text), text);
  assert.equal(isMarkdownFile("policy.MD"), true);
  assert.equal(isMarkdownFile("sales.csv"), false);
  assert.equal(isMarkdownFile(null), false);
});
