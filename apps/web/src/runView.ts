/**
 * Pure state for one run of POST /api/v1/chat (docs/contracts/reports.md): the
 * events of one stream folded into what the chat shows. No browser APIs, so it also runs
 * under node:test.
 */

import type { DecisionBrief } from "./consultant";
import { readView, type DashboardView } from "./dashboard.js";
import type { Citation, DonePayload, ReportEvent, ReportTable } from "./reports";

export interface Step {
  step: string;
  label: string;
  state: string;
  attempt?: number;
  maxAttempts?: number;
}

export interface Sentence {
  text: string;
  citations: string[];
  /** The same sentence in Arabic, when the question was Arabic. */
  arabic?: string;
}

export interface RunView {
  runId: string | null;
  /** The client_request_id of a question asked here: names it before it has a run. */
  requestId?: string;
  /** Every slot of the model is in use and the question waits for a free one. */
  waiting?: boolean;
  lastId: number;
  steps: Step[];
  title: string | null;
  table: ReportTable | null;
  definition: Record<string, unknown> | null;
  /** A report's figures as one Arabic sentence, when the question was Arabic. */
  arabicSummary: string | null;
  sentences: Sentence[];
  citations: Citation[];
  done: DonePayload | null;
  error: { code: string; message: string; detail?: string } | null;
  fakeLabel: string | null;
  reconnecting: boolean;
  /** M8: the handler the server's orchestrator chose (from the run's first event). */
  handler: string | null;
  handlerLabel: string | null;
  /** ADR 0604: "drive" when the answer could come only from the connected Drive folder. */
  sourceScope?: "company" | "drive";
  /** The dashboard view the server limited this answer to (docs/contracts/dashboard.md). */
  dashboard?: DashboardView | null;
  /** PR 1: the validated decision brief of a consultant run. */
  brief?: DecisionBrief | null;
}

export const EMPTY_RUN: RunView = {
  runId: null,
  lastId: 0,
  steps: [],
  title: null,
  table: null,
  definition: null,
  arabicSummary: null,
  sentences: [],
  citations: [],
  done: null,
  error: null,
  fakeLabel: null,
  reconnecting: false,
  handler: null,
  handlerLabel: null,
};

export function newRequestId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(12));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function applyEvent(view: RunView, event: ReportEvent): RunView {
  const next: RunView = { ...view, reconnecting: false, waiting: false };
  if (event.id !== null) next.lastId = Math.max(view.lastId, event.id);
  const d = event.data;
  if (typeof d.inference_label === "string") next.fakeLabel = d.inference_label;
  if (!next.runId && typeof d.run_id === "string") next.runId = d.run_id;
  if (!next.handler && typeof d.handler === "string") next.handler = d.handler;
  if (!next.handlerLabel && typeof d.handler_label === "string") next.handlerLabel = d.handler_label;
  if (d.source_scope === "drive") next.sourceScope = "drive";
  if (!next.dashboard && d.dashboard) next.dashboard = readView(d.dashboard);
  switch (event.event) {
    case "status": {
      const step: Step = {
        step: String(d.step),
        label: String(d.label),
        state: String(d.state),
        attempt: typeof d.attempt === "number" ? d.attempt : undefined,
        maxAttempts: typeof d.max_attempts === "number" ? d.max_attempts : undefined,
      };
      next.waiting = step.step === "model_wait" && step.state === "waiting";
      const others = view.steps.filter((s) => s.step !== step.step);
      next.steps = [...others, step];
      break;
    }
    case "token":
      if (d.part === "table") {
        next.table = d.table as ReportTable;
        next.title = typeof d.title === "string" ? d.title : null;
        next.definition = (d.definition as Record<string, unknown>) ?? null;
        next.arabicSummary = typeof d.arabic === "string" ? d.arabic : null;
      } else if (d.part === "brief") {
        next.brief = d.brief as DecisionBrief;
      } else if (d.part === "text") {
        next.sentences = [
          ...view.sentences,
          {
            text: String(d.text),
            citations: (d.citations as string[]) ?? [],
            ...(typeof d.arabic === "string" ? { arabic: d.arabic } : {}),
          },
        ];
      }
      break;
    case "citation":
      next.citations = [...view.citations, d as unknown as Citation];
      break;
    case "error":
      next.error = {
        code: String(d.code),
        message: String(d.message),
        ...(typeof d.detail === "string" ? { detail: d.detail } : {}),
      };
      break;
    case "done":
      next.done = d as unknown as DonePayload;
      break;
    case "approval_required":
      break; // reserved; never sent
  }
  return next;
}

/** What kind of answer a finished run is, for rendering. */
export type RunKind = "running" | "report" | "answer" | "brief" | "clarify" | "refusal" | "error" | "empty";

export function runKind(view: RunView, failure: string | null): RunKind {
  if (failure || view.error) return "error";
  if (!view.done) return "running";
  if (view.done.abstention?.code === "clarification_needed") return "clarify";
  if (view.done.abstention) return "refusal";
  if (view.done.outcome === "published" && view.brief) return "brief";
  if (view.done.outcome === "published" && view.table) return "report";
  if (view.done.outcome === "published" && view.sentences.length > 0) return "answer";
  if (view.done.outcome === "failed" || view.done.outcome === "cancelled") return "error";
  return "empty";
}

export function citationNumber(view: RunView, id: string): number {
  return view.citations.findIndex((c) => c.citation_id === id) + 1;
}

/** A citation either opens a document passage (document_id) or SQL evidence. */
export function citationKind(c: Citation): "document" | "evidence" {
  return c.document_id ? "document" : "evidence";
}

/** The exact passages an answer quotes, in citation order. */
export function quotedPassages(view: RunView): Citation[] {
  return view.citations.filter((c) => citationKind(c) === "document" && c.quote);
}

/** One document an answer quotes: its first citation there, and every citation number. */
export interface AnswerDocument {
  key: string;
  turnId: string;
  runId: string;
  citation: Citation;
  numbers: number[];
}

/** The documents used in a chat, each version once (its latest answer), newest first. */
export function answerDocuments(turns: { id: string; view: RunView }[]): AnswerDocument[] {
  const found = new Map<string, AnswerDocument>();
  for (const { id, view } of [...turns].reverse()) {
    if (!view.runId || view.done?.outcome !== "published") continue;
    for (const c of view.citations) {
      if (citationKind(c) !== "document") continue;
      const key = `${c.document_id}/${c.version}`;
      const seen = found.get(key);
      if (!seen) {
        found.set(key, { key, turnId: id, runId: view.runId, citation: c, numbers: [citationNumber(view, c.citation_id)] });
      } else if (seen.turnId === id) {
        seen.numbers.push(citationNumber(view, c.citation_id));
      }
    }
  }
  return [...found.values()];
}

/** Labels for the handlers (also used when a saved clarifying question is reopened). */
export const HANDLER_LABELS: Record<string, string> = {
  general: "General",
  documents: "Documents",
  report: "Sales report (SQL)",
  legal: "Contracts",
  code: "Code repositories",
  consultant: "Business Consultant",
  clarify: "Clarifying question",
};

/** A saved clarifying question has no run: rebuild the view the live stream showed. */
export function clarifyView(message: string): RunView {
  return {
    ...EMPTY_RUN,
    handler: "clarify",
    handlerLabel: HANDLER_LABELS.clarify ?? "Clarifying question",
    done: {
      message_id: null,
      handler: "clarify",
      outcome: "abstained",
      verification: null,
      abstention: { code: "clarification_needed", message },
      inference: null,
    },
  };
}
