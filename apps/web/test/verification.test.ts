// B3 regression (docs/evidence/m7-functional/README.md): a verified contract answer
// showed the SQL report's "query result … no written summary" warning.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { DonePayload, Verification } from "../src/reports.js";
import { GENERAL_LABEL, answerChecks, isChecked, verificationText } from "../src/verification.js";
import { isMarkdownFile, plainMarkdown, startsLine } from "../src/markdownText.js";

function done(verification: Partial<Verification> & { label: string }): DonePayload {
  return {
    message_id: "m1",
    outcome: "published",
    verification: { narrative: "", inference_mode: "fake", checker: null, ...verification } as Verification,
    abstention: null,
    inference: "fake",
  };
}

// The payload the legal pack sends (backend/app/legal/workflow.py: verification()); it
// has no "narrative" field.
const LEGAL = {
  label: "legal_facts_extracted_and_rechecked",
  method: "deterministic_extraction_no_model",
  quotes: "exact_spans_of_cited_versions",
  values: "re_derived_from_cited_quotes",
  access: "rechecked_at_publication",
  inference_mode: "fake",
  model_used: false,
  checker: null,
} as unknown as Verification;

test("a verified contract answer describes the legal checks, not the SQL report", () => {
  const line = verificationText({ ...done({ label: "x" }), verification: LEGAL });
  assert.ok(line);
  assert.equal(line.tone, "ok");
  assert.match(line.text, /exact passage of a contract you can access/);
  assert.match(line.text, /re-checked at publication/);
  assert.match(line.text, /no model was used/);
  assert.doesNotMatch(line.text, /query result|summary|figures/i);
});

test("sales report messages are unchanged", () => {
  assert.deepEqual(
    verificationText(done({ label: "figures_verified_narrative_dev_checked", narrative: "verified" })),
    {
      tone: "ok",
      text: "Figures verified exactly against the query result; summary checked by the development baseline checker (not the final trained checker).",
    },
  );
  const calculated = verificationText(done({ label: "figures_verified_sentences_calculated", narrative: "calculated" }));
  assert.equal(calculated?.tone, "ok");
  assert.match(calculated?.text ?? "", /calculated from those figures by fixed rules, not written by the model/);
  const withheld: [string, string][] = [
    ["withheld_checker_unavailable", "the claim checker was unavailable"],
    ["withheld_failed_verification", "no summary passed verification"],
    ["withheld_model_unavailable", "the model was unavailable for the summary"],
    ["withheld_model_busy", "the model was busy with other questions"],
    ["something_new", "it could not be verified"],
  ];
  for (const [narrative, why] of withheld) {
    assert.deepEqual(
      verificationText(done({ label: "figures_verified_structured_only", narrative })),
      {
        tone: "warn",
        text: `Figures verified exactly against the query result. No written summary is shown because ${why}.`,
      },
    );
  }
});

test("an answer made by fixed rules does not credit the development checker or a model", () => {
  const byRules = done({
    label: "answer_quotes_verified_dev_checked",
    claims: "fixed_rules",
    uncited_sentences: 1,
    quotes: "exact_spans_of_cited_versions",
    relevance: "question_matched",
  });
  const line = verificationText(byRules);
  assert.equal(line?.tone, "ok");
  assert.match(line?.text ?? "", /compared by fixed rules; no model wrote the answer/);
  assert.doesNotMatch(line?.text ?? "", /checker/);
  const view = { done: byRules, fakeLabel: null } as unknown as Parameters<typeof answerChecks>[0];
  const checks = answerChecks(view);
  assert.deepEqual(checks.map((c) => c.text), [
    "Cited sentences quote a source you can open",
    "Compared by fixed rules · no model",
  ]);
  assert.ok(isChecked(view));
});

test("document (and code) answer message is unchanged", () => {
  assert.deepEqual(verificationText(done({ label: "answer_quotes_verified_dev_checked" })), {
    tone: "ok",
    text: "Every sentence quotes an exact passage of a document you can access (re-checked at publication); claims checked by the development baseline checker (not the final trained checker).",
  });
});

// QA 2026-12-05: an answer may end with a sentence saying what the policy does not state
// ("... does not specify an expiry date ..."), which quotes nothing: not "every sentence".
test("a document answer with an uncited sentence does not claim every sentence quotes", () => {
  const line = verificationText(done({ label: "answer_quotes_verified_dev_checked", uncited_sentences: 1 }));
  assert.ok(line);
  assert.doesNotMatch(line.text, /^Every sentence quotes/);
  assert.match(line.text, /Sentences without one say what those documents do not state\.$/);
});

test("an unknown label never borrows the SQL report wording", () => {
  const line = verificationText(done({ label: "some_future_pack_checked" }));
  assert.ok(line);
  assert.equal(line.tone, "warn");
  assert.doesNotMatch(line.text, /query result/);
});

test("no verification block shows no line", () => {
  assert.equal(verificationText({ ...done({ label: "x" }), verification: null }), null);
});

test("a general reply has no line under it", () => {
  assert.equal(verificationText(done({ label: GENERAL_LABEL })), null);
});

// Review Dec 10 2026 (F10): cited Markdown passages read as text, not markup.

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
