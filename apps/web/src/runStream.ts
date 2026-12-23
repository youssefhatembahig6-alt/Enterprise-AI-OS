/**
 * Runs one question against POST /api/v1/chat and keeps folding its events into a
 * RunView. After a dropped connection it resumes from GET /api/v1/runs/{id}/events, after
 * the last event it applied; the question is never posted twice.
 * Returns a user-facing failure message, or null when the stream ended normally.
 */

import { ApiError } from "./api.js";
import { chatRequestWaits, resumeReport, startReport, type AskMode, type ChatStart, type ReportEvent, type SourceScope } from "./reports.js";
import { applyEvent, EMPTY_RUN, newRequestId, type RunView } from "./runView.js";
import type { ConsultantInput } from "./consultant.js";
import type { DashboardRequest } from "./dashboard.js";

const MAX_RECONNECTS = 5;

/** How often to ask whether a question that has no run yet waits for a busy model. */
const WAIT_CHECK_MS = 2000;

/** The wait before reconnect ``attempt`` (1, 2, ...); a user abort ends it at once. */
function backoff(attempt: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const finish = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", finish);
      resolve();
    };
    const timer = setTimeout(finish, Math.min(1000 * attempt, 4000));
    signal.addEventListener("abort", finish);
  });
}

/** The server reads a question before its run and its events exist. Until ``signal`` says
 * that the answer has started, tell ``onWaiting`` whether the reading waits for the model.
 * Only a notice: when it cannot be read, the question itself goes on. */
function watchWaiting(
  token: string,
  requestId: string,
  signal: AbortSignal,
  onWaiting: (waiting: boolean) => void,
): void {
  let asking = false;
  const timer = setInterval(async () => {
    if (asking) return;
    asking = true;
    const waits = await chatRequestWaits(token, requestId, signal).catch(() => false);
    asking = false;
    if (!signal.aborted) onWaiting(waits);
  }, WAIT_CHECK_MS);
  signal.addEventListener("abort", () => clearInterval(timer));
}

/** An event the view already contains (a replay may overlap what was shown). */
function alreadyApplied(view: RunView, event: ReportEvent): boolean {
  return event.id !== null && event.id <= view.lastId;
}

export async function executeRun(
  token: string,
  question: string,
  mode: AskMode,
  signal: AbortSignal,
  onView: (view: RunView) => void,
  conversationId: string | null = null,
  onStart?: (start: ChatStart) => void,
  quote: string | null = null,
  sources: SourceScope = "company",
  consultant: ConsultantInput | null = null,
  dashboard: DashboardRequest | null = null,
): Promise<string | null> {
  const requestId = newRequestId();
  let view: RunView = { ...EMPTY_RUN, requestId };
  const started = new AbortController();
  const showWaiting = (waiting: boolean) => {
    if (Boolean(view.waiting) === waiting) return;
    view = { ...view, waiting };
    onView(view);
  };
  const onEvent = (event: ReportEvent) => {
    if (alreadyApplied(view, event)) return;
    view = applyEvent(view, event);
    onView(view);
  };
  try {
    onView(view); // from now on the question can be stopped
    watchWaiting(token, requestId, started.signal, showWaiting);
    const { runId, ended } = await startReport(
      token,
      question,
      requestId,
      onEvent,
      signal,
      mode,
      conversationId,
      (start) => {
        started.abort();
        showWaiting(false);
        onStart?.(start);
      },
      quote,
      sources,
      consultant,
      dashboard,
    );
    if (runId && !view.runId) {
      view = { ...view, runId };
      onView(view);
    }
    let state = ended;
    for (let attempt = 1; state === "dropped" && attempt <= MAX_RECONNECTS; attempt++) {
      const id = view.runId;
      if (!id || signal.aborted) break;
      view = { ...view, reconnecting: true };
      onView(view);
      await backoff(attempt, signal);
      if (signal.aborted) break;
      state = await resumeReport(token, id, view.lastId, onEvent, signal);
    }
    if (state === "dropped" && !signal.aborted) {
      return "Lost the connection to the server. The run may still finish; try again later.";
    }
    return null;
  } catch (err) {
    if (signal.aborted) return null;
    if (err instanceof ApiError) {
      return err.status === 503
        ? "Reporting is not configured on this server."
        : err.status === 401
          ? "Your session has ended. Sign in again."
          : err.message;
    }
    return "Could not reach the API.";
  } finally {
    started.abort();
  }
}

/**
 * One chat turn: the server's orchestrator picks the handler (no source is chosen in the
 * UI); the exchange is saved to ``conversationId`` (or a new conversation, reported through
 * ``onStart``). A published SQL report is reported exactly once, when its stream has ended
 * (not when it was aborted). The Chat page and the regression tests use this function.
 */
export async function executeChatTurn(
  token: string,
  question: string,
  conversationId: string | null,
  signal: AbortSignal,
  onView: (view: RunView) => void,
  onReportPublished: (runId: string, title: string) => void,
  onStart?: (start: ChatStart) => void,
  quote: string | null = null,
  sources: SourceScope = "company",
  consultant: ConsultantInput | null = null,
  dashboard: DashboardRequest | null = null,
): Promise<string | null> {
  let last: RunView | null = null;
  // A question about a dashboard view is answered from the sales data only, so neither the
  // Consultant nor the Drive choice of another chat is sent with it.
  if (dashboard) [sources, consultant] = ["company", null];
  // Consultant mode is explicit; everything else keeps the server's automatic routing.
  const failure = await executeRun(
    token,
    question,
    consultant ? "consultant" : "auto",
    signal,
    (view) => {
      last = view;
      onView(view);
    },
    conversationId,
    onStart,
    quote,
    consultant ? "company" : sources,
    consultant,
    dashboard,
  );
  const final = last as RunView | null;
  if (!signal.aborted && final?.table && final.done?.outcome === "published" && final.runId) {
    onReportPublished(final.runId, final.title ?? "Verified report");
  }
  return failure;
}

/** What to ask next when one message held several questions: nothing after a failure or a
 * cancelled answer. A refusal does not stop the others. */
export function askNext(start: ChatStart | null, final: RunView | null, failure: string | null): string[] {
  const outcome = final?.done?.outcome;
  return start && !failure && (outcome === "published" || outcome === "abstained") ? start.next : [];
}

/**
 * Reopen a saved answer: replay its run from the first event. The server re-checks the
 * employee's current access while replaying, so revoked content is not shown again.
 */
export async function replayRun(
  token: string,
  runId: string,
  signal: AbortSignal,
  onView: (view: RunView) => void,
): Promise<string | null> {
  let view: RunView = { ...EMPTY_RUN, runId };
  const onEvent = (event: ReportEvent) => {
    if (alreadyApplied(view, event)) return;
    view = applyEvent(view, event);
    onView(view);
  };
  try {
    let state: "done" | "dropped" = "dropped";
    for (let attempt = 0; state === "dropped" && attempt <= MAX_RECONNECTS; attempt++) {
      if (attempt > 0) await backoff(attempt, signal);
      if (signal.aborted) return null;
      state = await resumeReport(token, runId, view.lastId, onEvent, signal);
    }
    return state === "dropped" && !signal.aborted ? "Could not load this answer. Try again later." : null;
  } catch (err) {
    if (signal.aborted) return null;
    if (err instanceof ApiError) {
      return err.status === 404
        ? "This answer is no longer available to you."
        : err.status === 401
          ? "Your session has ended. Sign in again."
          : err.message;
    }
    return "Could not reach the API.";
  }
}
