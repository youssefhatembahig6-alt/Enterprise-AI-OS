// Regression tests for the final UI refinements (docs/frontend-redesign/UI-REFINEMENTS.md).
// The answer checks are tested as logic; the layout requirements (no suggestion cards, no
// paperclip, one group of navigation controls, Scheduled tasks in the dock, Oasis only) are
// checked against the component sources, since this suite runs without a browser DOM.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import type { DonePayload, Verification } from "../src/reports.js";
import { EMPTY_RUN, type RunView } from "../src/runView.js";
import { answerChecks, isChecked } from "../src/verification.js";

const src = (p: string) => readFileSync(new URL(`../../src/${p}`, import.meta.url), "utf8");

function view(verification: Partial<Verification> & { label: string }, extra: Partial<RunView> = {}, done: Partial<DonePayload> = {}): RunView {
  return {
    ...EMPTY_RUN,
    citations: [{ citation_id: "c1", document_id: "d1" } as never],
    done: {
      message_id: "m1",
      outcome: "published",
      verification: { narrative: "numbers_checked", inference_mode: "gateway", checker: null, model: { name: "Qwen/Qwen3-14B-AWQ", revision: "abc123" }, ...verification } as Verification,
      abstention: null,
      inference: "gateway",
      ...done,
    },
    ...extra,
  };
}

test("CHANGE 5: answer checks never name the model or count allowed sources", () => {
  const checks = answerChecks(view({ label: "figures_verified_numbers_checked" }));
  const text = checks.map((c) => c.text).join(" | ");
  assert.doesNotMatch(text, /Real model|Qwen|abc123|gateway|sources? allowed/i);
  assert.ok(checks.length > 0, "the checks still exist, listed under Details");
  assert.ok(checks.every((c) => !c.warn));
});

test("CHANGE 5: warnings about unverified answers are kept and flagged as warnings", () => {
  const withheld = answerChecks(view({ label: "figures_verified_x", narrative: "withheld" }));
  assert.ok(withheld.some((c) => c.warn && /Summary withheld/.test(c.text)));
  const unknown = answerChecks(view({ label: "something_new" }));
  assert.ok(unknown.some((c) => c.warn && /unavailable/.test(c.text)));
  const fake = answerChecks(view({ label: "figures_verified_x" }, { fakeLabel: "fake" }));
  assert.ok(fake.some((c) => c.warn && /real model|FAKE/i.test(c.text)));
  const abstained = answerChecks(view({ label: "general_model_reply_unverified" }, {}, { abstention: { code: "no_evidence" } as never }));
  assert.ok(abstained.some((c) => c.warn && /No sources used/.test(c.text)));
});

test("CHANGE 5: the Checked chip appears only for genuinely verified answers", () => {
  assert.equal(isChecked(view({ label: "figures_verified_x" })), true);
  const doc = { label: "answer_quotes_verified_dev_checked" };
  assert.equal(isChecked(view(doc)), false);
  assert.equal(isChecked(view({ ...doc, relevance: "question_matched" })), false);
  assert.equal(isChecked(view({ ...doc, quotes: "exact_spans_of_cited_versions" })), false);
  assert.equal(isChecked(view({ ...doc, quotes: "exact_spans_of_cited_versions", relevance: "question_matched" })), true);
  assert.equal(isChecked(view({ label: "general_model_reply_unverified" })), false, "General replies are not checked");
  assert.equal(isChecked(view({ label: "something_new" })), false);
  assert.equal(isChecked(view({ label: "figures_verified_x", narrative: "withheld" })), false);
  assert.equal(isChecked(view({ label: "figures_verified_x" }, { fakeLabel: "fake" })), false);
  assert.equal(isChecked(view({ label: "figures_verified_x" }, {}, { outcome: "refused" as never })), false);
  assert.equal(isChecked({ ...EMPTY_RUN }), false);
});

test("CHANGE 5: the answer shows no figure caption, verification box or model name; details stay under Details", () => {
  const answer = src("shell/Answer.tsx");
  const chart = answer.slice(answer.indexOf("function ReportFigure"), answer.indexOf("function PdfModal"));
  assert.ok(chart.length > 100);
  assert.doesNotMatch(chart, /<figcaption/, "no visible chart caption");
  assert.doesNotMatch(answer, /className="check"/, "no always-visible verification box");
  assert.doesNotMatch(answer, /Real model/);
  assert.match(answer, /<summary>Details<\/summary>/);
  assert.match(answer, /alt=\{`Chart\. \$\{figure\.caption\}`\}/, "the caption stays available to screen readers");
  assert.match(answer, /className="check warn"/, "warnings about unverified answers stay visible");
});

test("CHANGE 1: the welcome screen has no suggestion cards or extra note", () => {
  const chat = src("ChatPage.tsx");
  assert.doesNotMatch(chat, /SUGGESTIONS|INDEPENDENT_NOTE|className="sugs"|className="sug"/);
  assert.doesNotMatch(chat, /picks the right source for each question/);
  assert.doesNotMatch(src("shell.css"), /\.sugs\b|\.sug\b|\.empty-note/);
});

test("CHANGE 2: one group holds the sidebar toggle, Back and Forward, with labels and shortcuts", () => {
  const chat = src("ChatPage.tsx");
  assert.equal(chat.match(/className="navctl"/g)?.length, 1);
  assert.doesNotMatch(chat, /menu-btn|hide-side|side-show/, "the old separate controls are gone");
  assert.match(chat, /aria-expanded=\{sideShown\}/);
  assert.match(chat, /Ctrl\+\./);
  assert.match(chat, /Back \(Alt\+Left\)/);
  assert.match(chat, /Forward \(Alt\+Right\)/);
  assert.match(chat, /disabled=\{target\[way\] === null\}/);
  assert.match(src("shell.css"), /\.eaios-shell \.navctl \{ position: fixed; top: 12px; left: 14px;/);
});

test("CHANGE 3: Oasis is the only layout; Studio and Atlas are gone from code and styles", () => {
  for (const f of ["ChatPage.tsx", "App.tsx", "AppearanceSettings.tsx", "appearance.ts", "shell.css"]) {
    const s = src(f).replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
    assert.doesNotMatch(s, /skin-studio|skin-atlas|\bstudio\b|\batlas\b|Choose a look/i, f);
  }
  const ui = readFileSync(new URL("../../../../packages/ui/src/styles.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  assert.doesNotMatch(ui, /skin-/);
});

test("CHANGE 4: Scheduled tasks is its own dock page, between Approvals and Activity", () => {
  const chat = src("ChatPage.tsx");
  const order = ["chat", "files", "approvals", "tasks", "activity", "settings"].map((k) => `"${k}"`).map((k) => chat.indexOf(`navButton(${k}`));
  assert.ok(order.every((i) => i > 0), `all dock items present: ${order.join(",")}`);
  assert.deepEqual([...order].sort((a, b) => a - b), order, "dock order");
  assert.match(chat, /canEmail \? navButton\("tasks"/, "shown only when the actions pack is on");
  assert.match(chat, /showActivity \? navButton\("activity"/, "Activity stays role-gated");
  const app = src("App.tsx");
  assert.equal(app.match(/<ScheduledTasksPanel/g)?.length, 1, "one Scheduled tasks panel, not duplicated in Approvals");
  const approvals = app.slice(app.indexOf("approvals: ("), app.indexOf("tasks: ("));
  assert.doesNotMatch(approvals, /ScheduledTasksPanel/);
});

test("CHANGE 6: the composer has no attach button; the Files page keeps uploading", () => {
  const composer = src("shell/Composer.tsx");
  assert.doesNotMatch(composer, /onAttach|attachTitle|k="clip"/);
  assert.match(src("DocumentsPanel.tsx"), /type="file"/);
});

test("Text direction: questions stay on the right; English reads from the left, Arabic from the right", () => {
  const css = src("shell.css");
  assert.doesNotMatch(css, /\.q\[dir=rtl\] \{ align-self: flex-start/, "an Arabic question is not moved to the left side");
  assert.match(css, /unicode-bidi: plaintext; text-align: start;/, "free text takes its own direction");
  const chat = src("ChatPage.tsx");
  assert.match(chat, /<span className="t" dir=\{isArabic\(c\.title\) \? "rtl" : "ltr"\}>/, "only the sidebar title changes direction");
  assert.doesNotMatch(chat, /className=\{`ci[^`]*`\}\s*data-conversation=\{[^}]*\}\s*dir=/, "the sidebar row itself is not mirrored");
  assert.match(src("shell/Composer.tsx"), /dir=\{isArabic\(value\) \? "rtl" : "ltr"\}/);
});
