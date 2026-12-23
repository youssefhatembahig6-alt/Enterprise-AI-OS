import { TEST_ALLOW_FAKE_MODEL } from "./api.js";
import type { DonePayload } from "./reports";
import type { RunView } from "./runView";

/** The line shown under a published answer's verification pill. Each answer type gets
 * a description of the checks its own workflow ran (backend `verification.label`):
 *
 * - `answer_quotes_verified_dev_checked`: documents and code (M3/M5).
 * - `legal_facts_extracted_and_rechecked`: contracts (M5 legal pack, deterministic, no model).
 * - `figures_verified_*`: SQL sales reports (M2), with a checked or calculated summary, or without one.
 *
 * A General reply has no checks to describe: only its **General** badge is shown.
 * An unrecognised label never borrows another workflow's wording. */
export type VerificationLine = { tone: "ok" | "warn"; text: string };

export const LEGAL_LABEL = "legal_facts_extracted_and_rechecked";
export const GENERAL_LABEL = "general_model_reply_unverified";
const DOCUMENT_LABEL = "answer_quotes_verified_dev_checked";
/** PR 1: facts and calculations are checked; the recommendation is judgment. */
export const CONSULTANT_LABEL = "consultant_brief_facts_verified_judgment_unverified";
const REPORT_LABEL_PREFIX = "figures_verified_";

export function verificationText(done: DonePayload): VerificationLine | null {
  const v = done.verification;
  if (!v) return null;
  if (v.label === DOCUMENT_LABEL && v.claims === "fixed_rules") {
    return {
      tone: "ok",
      text: "Every sentence with a source number quotes exact passages of documents you can access (re-checked at publication). The records were read and compared by fixed rules; no model wrote the answer. Sentences without a number say what was read and what is missing.",
    };
  }
  if (v.label === DOCUMENT_LABEL && v.uncited_sentences) {
    return {
      tone: "ok",
      text: "Every sentence with a source number quotes an exact passage of a document you can access (re-checked at publication); claims checked by the development baseline checker (not the final trained checker). Sentences without one say what those documents do not state.",
    };
  }
  if (v.label === DOCUMENT_LABEL) {
    return {
      tone: "ok",
      text: "Every sentence quotes an exact passage of a document you can access (re-checked at publication); claims checked by the development baseline checker (not the final trained checker).",
    };
  }
  if (v.label === GENERAL_LABEL) return null;
  if (v.label === CONSULTANT_LABEL) {
    return {
      tone: "ok",
      text: "Facts are exact quotes of documents you can open or verified query results (re-checked at publication); calculations use fixed rules. The recommendation is judgment and is not verified.",
    };
  }
  if (v.label === LEGAL_LABEL) {
    return {
      tone: "ok",
      text: "Every statement cites an exact passage of a contract you can access (re-checked at publication). Dates, terms and notice periods were re-derived from those passages by fixed rules; no model was used.",
    };
  }
  if (!v.label.startsWith(REPORT_LABEL_PREFIX)) {
    return { tone: "warn", text: "Verification details for this answer type are not available." };
  }
  if (v.narrative === "verified") {
    return {
      tone: "ok",
      text: "Figures verified exactly against the query result; summary checked by the development baseline checker (not the final trained checker).",
    };
  }
  if (v.narrative === "numbers_checked") {
    return {
      tone: "ok",
      text: "Figures verified exactly against the query result, which was built by fixed rules from a checked plan; the model wrote the summary and every number in it was checked against the table.",
    };
  }
  if (v.narrative === "calculated") {
    return {
      tone: "ok",
      text: "Figures verified exactly against the query result; the sentences were calculated from those figures by fixed rules, not written by the model.",
    };
  }
  const why: Record<string, string> = {
    withheld_checker_unavailable: "the claim checker was unavailable",
    withheld_failed_verification: "no summary passed verification",
    withheld_model_unavailable: "the model was unavailable for the summary",
    withheld_model_busy: "the model was busy with other questions",
  };
  return {
    tone: "warn",
    text: `Figures verified exactly against the query result. No written summary is shown because ${why[v.narrative] ?? "it could not be verified"}.`,
  };
}

/** One check of an answer. `warn` checks are shown on the answer itself; the others are listed
 * under its collapsed Details. */
export type AnswerCheck = { text: string; warn: boolean };

/** The checks the server reports for this answer, in plain words. Warnings show on the answer;
 * the rest is listed under its Details. Model names and internal identifiers are not shown. */
export function answerChecks(view: RunView): AnswerCheck[] {
  const pills: AnswerCheck[] = [];
  const v = view.done?.verification;
  if (v) {
    if (v.label === GENERAL_LABEL) {
      // Only the General badge, unless the reply is not from the real model (below).
    } else if (v.label === CONSULTANT_LABEL) {
      pills.push({ text: "Facts quoted or query-verified", warn: false });
      pills.push({ text: "Calculations by fixed rules", warn: false });
      pills.push({ text: "Recommendation is judgment", warn: true });
    } else if (v.label === LEGAL_LABEL) {
      pills.push({ text: "Exact contract passages", warn: false });
      pills.push({ text: "Dates re-derived by fixed rules · no model", warn: false });
    } else if (v.label.startsWith("figures_verified_")) {
      pills.push({ text: "Numbers match query rows", warn: false });
      pills.push(
        v.narrative === "verified"
          ? { text: "Summary checked (development checker)", warn: false }
          : v.narrative === "calculated"
            ? { text: "Answer calculated from those numbers", warn: false }
            : v.narrative === "numbers_checked"
              ? { text: "Every number in the summary checked", warn: false }
              : { text: "Summary withheld", warn: true },
      );
    } else if (v.label === DOCUMENT_LABEL) {
      pills.push({
        text: v.uncited_sentences ? "Cited sentences quote a source you can open" : "Every sentence quotes a source you can open",
        warn: false,
      });
      pills.push({
        text: v.claims === "fixed_rules" ? "Compared by fixed rules · no model" : "Claims checked (development checker)",
        warn: false,
      });
    } else {
      pills.push({ text: "Verification details unavailable", warn: true });
    }
  }
  if (view.done?.abstention && view.done.abstention.code !== "clarification_needed") {
    pills.push({ text: "No sources used", warn: true });
  }
  if (view.fakeLabel) {
    pills.push({ text: TEST_ALLOW_FAKE_MODEL ? "FAKE inference — not a model" : "Not from the real model", warn: true });
  }
  return pills;
}

/** The small Checked chip: only for a published answer whose own workflow's checks passed.
 * A General reply, an unknown label, a withheld summary or a fake-model reply never gets it. */
export function isChecked(view: RunView): boolean {
  // A decision brief never gets it: its recommendation is judgment, not a checked claim.
  return (
    view.done?.outcome === "published" &&
    view.done.verification?.label !== CONSULTANT_LABEL &&
    (view.done.verification?.label !== DOCUMENT_LABEL ||
      (view.done.verification.quotes === "exact_spans_of_cited_versions" &&
        view.done.verification.relevance === "question_matched")) &&
    verificationText(view.done)?.tone === "ok" &&
    !view.fakeLabel
  );
}
