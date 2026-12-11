/**
 * The signed-in app in the NileTech Assistant shell (ui-demo/eaios-ui-demo.html):
 * icon rail | chat sidebar | main canvas | Sources panel. The Ask view is the chat;
 * the Files, Approvals, Activity and Settings views host the existing panels, passed in
 * by App and kept mounted so their state survives navigation.
 *
 * Every question is one POST /api/v1/chat with the signed-in user's token. There is no
 * source picker: the server's orchestrator chooses the handler (General, Documents, Sales
 * report, Contracts or Code) and each answer shows which one replied. The server checks
 * access, verifies the answer and re-checks access whenever a citation is opened.
 *
 * Chats are saved by the server for this employee only (M8) and listed under Recents after
 * a reload or a new sign-in. Every time a chat is reopened (from Recents, or by coming back
 * to Ask from another page) its saved answers are hidden at once and replayed from their
 * runs, so access is checked again and revoked content never reappears; Delete removes a
 * chat after confirmation.
 */

import {
  useCallback,
  useEffect,
  useReducer,
  useRef,
  useState,
  type CSSProperties,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { api, ApiError, modelFailureText, TEST_ALLOW_FAKE_MODEL, type Identity, type ModelStatus } from "./api";
import { canSend, composerNotice, mayBeBrief, statusButton, type CheckOutcome } from "./modelStatusView";
import { limitNote, overLimit } from "./questionLimit";
import {
  activeConversation,
  canRevalidate,
  chatReducer,
  isLive,
  INITIAL_CHAT,
  unopened,
  type Conversation,
  type Turn,
} from "./chatState";
import { actions, type Recipient } from "./actions";
import { prepareEmailDraft, recipientChoice } from "./emailDraft";
import { history } from "./history";
import { cancelReport, fetchRunFigure, fetchRunPdf, type ChatStart, type Citation, type RunFigure, type RunPdf } from "./reports";
import { askNext, executeChatTurn, replayRun } from "./runStream";
import {
  answerDocuments,
  citationKind,
  citationNumber,
  clarifyView,
  EMPTY_RUN,
  HANDLER_LABELS,
  newRequestId,
  quotedPassages,
  runKind,
  type AnswerDocument,
  type RunView,
} from "./runView";
import { EvidenceDetail, PassageDetail } from "./sourceViews";
import { composerKey, nextQueued, quoteFrom, withoutChat, type Queued } from "./quoteQueue";
import { SearchDialog } from "./SearchDialog";
import { copyText } from "./clipboard";
import { useVoiceInput, type VoiceInput } from "./useVoiceInput";
import { MAX_VOICE_SECONDS, withTranscript } from "./voice";
import { startTrail, stepTo, visit, type Place, type Trail } from "./trail";
import type { SearchRow } from "./chatSearch";
import type { TaskFields } from "./actions";
import { suggestTask } from "./scheduledTasks";
import { dragTarget, keyWidth, maxWidth, readWidth, SIDE_DEFAULT, SIDE_MIN, writeWidth } from "./sideWidth";
import { GENERAL_LABEL, LEGAL_LABEL, verificationText } from "./verification";

export type ShellView = "chat" | "files" | "approvals" | "tasks" | "activity" | "settings";

const EMPTY_TURNS: Turn[] = [];
const CONFIRM_OFFLINE_MS = 5_000;

const INDEPENDENT_NOTE =
  "The assistant picks the right source for each question. Chats are saved to your account. A question may continue the last ones in the same chat (\"and the month before?\"); earlier answers are not sent to the assistant unless you quote them.";

// The prototype's icon set (stroke paths, 24×24).
const ICONS = {
  chat: '<path d="M3 11.5 12 4l9 7.5"/><path d="M5 10v10h14V10"/>',
  files: '<path d="M4 6h6l2 2h8v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/>',
  appr: '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/>',
  act: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  tasks: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/><path d="M12 13.5v3l2 1.2"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-2.8 1.2V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-2.9-1.2l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1A1.7 1.7 0 0 0 3.1 14H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.2-2.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1A1.7 1.7 0 0 0 10 3.1V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 2.9 1.2l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1A1.7 1.7 0 0 0 20.9 10H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  pen: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 1 1 3 3L7 19l-4 1 1-4z"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  panel: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>',
  sidebar: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  check: '<path d="M5 12l5 5 9-10"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="1.5" fill="currentColor"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  quote: '<path d="M7 7h4v4c0 3-1.5 5-4 6"/><path d="M14 7h4v4c0 3-1.5 5-4 6"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
  trash: '<path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 13h10l1-13"/><path d="M9 7V4h6v3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  forward: '<path d="M9 5l7 7-7 7"/>',
  up: '<path d="M12 19V5M5 12l7-7 7 7"/>',
  theme: '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor"/>',
} as const;

function Svg({ k, size }: { k: keyof typeof ICONS; size?: number }) {
  return (
    <svg
      className="i"
      viewBox="0 0 24 24"
      aria-hidden
      style={size ? { width: size, height: size } : undefined}
      dangerouslySetInnerHTML={{ __html: ICONS[k] }}
    />
  );
}

function initials(name: string): string {
  const parts = name.replace(/\(.*?\)/g, "").trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

function shortName(name: string): string {
  // Display name without its parenthetical note, e.g. "Sales Reader (unauthorized …)".
  return name.replace(/\(.*?\)/g, "").trim() || name;
}

function scopeText(identity: Identity): string {
  const dept = identity.attributes.department;
  const clearance = identity.attributes.clearance;
  const admin = identity.capabilities.some((c) => c.capability.endsWith(".admin"));
  return [
    dept ? dept.charAt(0).toUpperCase() + dept.slice(1) : "No department",
    clearance ? `up to ${clearance.charAt(0).toUpperCase() + clearance.slice(1)}` : null,
    admin ? "admin" : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

function shortModel(name: string | null | undefined, revision: string | null | undefined): string {
  const base = (name ?? "model").split("/").pop() ?? "model";
  return revision ? `${base} @${revision.slice(0, 7)}` : base;
}

function verifyPills(view: RunView, served: ModelStatus | null): { text: string; warn: boolean }[] {
  const pills: { text: string; warn: boolean }[] = [];
  const v = view.done?.verification;
  if (v) {
    if (v.label === GENERAL_LABEL) {
      // Only the General badge, unless the reply is not from the real model (below).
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
    } else if (v.label === "answer_quotes_verified_dev_checked") {
      pills.push({
        text: v.uncited_sentences ? "Cited sentences quote a source you can open" : "Every sentence quotes a source you can open",
        warn: false,
      });
      pills.push({ text: "Claims checked (development checker)", warn: false });
    } else {
      pills.push({ text: "Verification details unavailable", warn: true });
    }
  }
  const sources = new Set(view.citations.map((c) => c.document_id ?? c.evidence_id)).size;
  if (view.done?.outcome === "published" && sources) {
    pills.push({ text: `${sources} source${sources === 1 ? "" : "s"} allowed`, warn: false });
  }
  if (view.done?.abstention && view.done.abstention.code !== "clarification_needed") {
    pills.push({ text: "No sources used", warn: true });
  }
  if (view.fakeLabel) {
    // An old answer from the development double (normal builds never send new ones).
    pills.push({ text: TEST_ALLOW_FAKE_MODEL ? "FAKE inference — not a model" : "Not from the real model", warn: true });
  }
  if (view.done?.inference === "gateway" && view.done.outcome === "published" && v?.label !== GENERAL_LABEL) {
    const m = v?.model ?? (served?.verified ? { name: served.chat?.model, revision: served.chat?.revision } : null);
    pills.push({ text: `Real model · ${m ? shortModel(m.name, m.revision) : "gateway"}`, warn: false });
  }
  return pills;
}

function citationName(c: Citation): string {
  if (citationKind(c) === "document") return `${c.repository ? `${c.repository}/` : ""}${c.title ?? "Document"}`;
  return c.label ?? c.column ?? "Query result";
}

function citationMeta(c: Citation): string {
  if (citationKind(c) === "evidence") return `SQL evidence · row ${(c.row ?? 0) + 1} · ${c.column}`;
  return [
    `version ${c.version}`,
    c.page ? `page ${c.page}` : null,
    c.line_start ? `lines ${c.line_start}–${c.line_end}` : null,
    c.heading_path?.length && !c.repository ? c.heading_path.join(" › ") : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

function CheckingNote() {
  return (
    <p className="offline-note checking-note" role="status">
      Checking model connection…
    </p>
  );
}

/** Under the composer while a question cannot be sent: still checking, or offline. */
/** 0:07 */
function clock(seconds: number): string {
  const s = Math.floor(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// Hidden sidebar: a visual preference kept on this computer (never a token, ADR 0101).
const SIDE_KEY = "eaios-sidebar-hidden";
function readSideHidden(): boolean {
  try {
    return window.localStorage.getItem(SIDE_KEY) === "1";
  } catch {
    return false;
  }
}
function writeSideHidden(hidden: boolean): void {
  try {
    if (hidden) window.localStorage.setItem(SIDE_KEY, "1");
    else window.localStorage.removeItem(SIDE_KEY);
  } catch {
    /* storage unavailable: the choice lasts for this window only */
  }
}

/** Under an answer to a recurring request: offer to make it a scheduled task. */
function TaskHint({
  question,
  enabled,
  onSchedule,
}: {
  question: string;
  enabled: boolean;
  onSchedule: (fields: TaskFields) => void;
}) {
  if (!enabled) return null;
  const fields = suggestTask(question);
  if (!fields) return null;
  return (
    <div className="task-hint" role="note">
      <Svg k="tasks" />
      <span>This sounds like something to repeat. The assistant can do it on a schedule.</span>
      <button type="button" className="btn small" onClick={() => onSchedule(fields)}>
        Set up a scheduled task
      </button>
    </div>
  );
}

function ModelNote({ check, sendable }: { check: CheckOutcome; sendable: boolean }) {
  const notice = composerNotice(check, sendable);
  if (notice === "checking") return <CheckingNote />;
  if (notice === "offline") return <OfflineNote />;
  return null;
}

function OfflineNote() {
  return (
    <p className="offline-note" role="status">
      Real model offline: sending is paused until the server is connected to the real model. Your saved chats stay
      available.
    </p>
  );
}

function Composer({
  id,
  placeholder,
  value,
  onChange,
  disabled,
  onSubmit,
  onUpload,
  busy = false,
  onQueue,
  queued = [],
  onUnqueue,
  quote = null,
  onClearQuote,
  onStop,
  voice,
}: {
  id: string;
  placeholder: string;
  value: string;
  onChange: (v: string) => void;
  disabled: boolean;
  onSubmit: () => void;
  onUpload: () => void;
  /** An answer is still coming: Ctrl+Enter queues the question instead. */
  busy?: boolean;
  onQueue?: () => void;
  queued?: readonly Queued[];
  onUnqueue?: (id: string) => void;
  quote?: string | null;
  onClearQuote?: () => void;
  /** An answer of this chat is running: the send button becomes Stop (null: not yet stoppable). */
  onStop?: (() => void) | null;
  /** Voice questions: record, then the transcript is added to the box. */
  voice?: VoiceInput;
}) {
  // The whole draft is kept (no maxLength, which cut a paste silently); past the API's
  // limit it says so and nothing is sent or queued until it is shortened.
  const limit = limitNote(value);
  const tooLong = limit?.over ?? false;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!disabled && !tooLong && value.trim()) onSubmit();
  };
  const onKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    const action = composerKey({ ...e, isComposing: e.nativeEvent.isComposing }, busy);
    if (action === null || !(e.ctrlKey || e.metaKey)) return; // Enter alone submits the form
    e.preventDefault();
    if (!value.trim() || tooLong) return;
    if (action === "queue") onQueue?.();
    else if (!disabled) onSubmit();
  };
  return (
    <form className="composer" onSubmit={submit}>
      {queued.length > 0 ? (
        <ul className="queued" aria-label="Queued questions">
          {queued.map((q) => (
            <li key={q.id}>
              <span className="qtext" dir="auto">
                {q.quote ? <em>“{q.quote}” </em> : null}
                {q.question}
              </span>
              <button type="button" className="iconbtn" aria-label="Remove from the queue" title="Remove from the queue" onClick={() => onUnqueue?.(q.id)}>
                <Svg k="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {quote ? (
        <div className="quoting" aria-label="Quoted text">
          <Svg k="quote" size={14} />
          <span dir="auto">{quote}</span>
          <button type="button" className="iconbtn" aria-label="Remove the quote" title="Remove the quote" onClick={onClearQuote}>
            <Svg k="close" size={12} />
          </button>
        </div>
      ) : null}
      <input
        id={id}
        className="ask"
        value={value}
        aria-invalid={tooLong || undefined}
        aria-describedby={limit ? `${id}-limit` : undefined}
        placeholder={busy ? "Type the next question, then Ctrl+Enter to queue it" : placeholder}
        autoComplete="off"
        aria-label="Your question"
        dir="auto"
        aria-keyshortcuts="Control+Enter"
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
      />
      <div className="bar">
        <button type="button" className="iconbtn" aria-label="Upload a document" title="Upload a document" onClick={onUpload}>
          <Svg k="plus" />
        </button>
        {voice?.phase === "recording" ? (
          <span className="rec" role="status" aria-live="polite">
            <span className="dot" aria-hidden />
            Listening… {clock(voice.seconds)} / {clock(MAX_VOICE_SECONDS)}
          </span>
        ) : voice?.phase === "requesting" ? (
          <span className="rec busy" role="status" aria-live="polite">
            <span className="spin" aria-hidden />
            Waiting for the microphone…
          </span>
        ) : voice?.phase === "transcribing" ? (
          <span className="rec busy" role="status" aria-live="polite">
            <span className="spin" aria-hidden />
            Transcribing…
          </span>
        ) : null}
        <span className="sp" />
        {voice?.phase === "recording" ? (
          <>
            <button type="button" className="iconbtn" aria-label="Discard the recording" title="Discard" onClick={voice.discard}>
              <Svg k="close" />
            </button>
            <button type="button" className="iconbtn mic on" aria-label="Done: transcribe the recording" title="Done (transcribe)" onClick={voice.finish}>
              <Svg k="check" />
            </button>
          </>
        ) : voice ? (
          <button
            type="button"
            className="iconbtn mic"
            aria-label="Ask by voice (English or Arabic)"
            title="Ask by voice (English or Arabic)"
            disabled={voice.phase !== "idle"}
            onClick={voice.start}
          >
            <Svg k="mic" />
          </button>
        ) : null}
        {onStop !== undefined ? (
          <button
            type="button"
            className="send stop"
            aria-label="Stop the answer"
            title="Stop the answer"
            disabled={onStop === null}
            onClick={() => onStop?.()}
          >
            <Svg k="stop" />
          </button>
        ) : (
          <button type="submit" className="send" aria-label="Ask" disabled={disabled || tooLong || !value.trim()}>
            <Svg k="up" />
          </button>
        )}
      </div>
      {voice?.error ? (
        <p className="limit over" role="alert">
          {voice.error}
        </p>
      ) : null}
      {limit ? (
        <p id={`${id}-limit`} className={limit.over ? "limit over" : "limit"} role={limit.over ? "alert" : undefined}>
          {limit.text}
        </p>
      ) : null}
    </form>
  );
}

/**
 * "Send email" under a verified report: choose a recipient, then prepare a draft for this
 * exact report (its own run id). Nothing is sent here: the draft opens in Approvals as
 * Pending approval, where the employee approves that version and presses Send now.
 */
function EmailDraftForm({
  token,
  runId,
  title,
  onPrepared,
}: {
  token: string;
  runId: string;
  title: string;
  onPrepared: (draftId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [recipients, setRecipients] = useState<Recipient[] | null>(null);
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!open || recipients) return;
    actions.recipients(token, runId).then(setRecipients, (err: unknown) =>
      setError(err instanceof ApiError ? err.message : "Could not load recipients."),
    );
  }, [open, recipients, token, runId]);
  if (!open) {
    return (
      <button type="button" className="btn small" onClick={() => setOpen(true)}>
        Send email
      </button>
    );
  }
  const prepare = async () => {
    setBusy(true);
    setError(null);
    try {
      const draft = await prepareEmailDraft(token, runId, to);
      onPrepared(draft.action_id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not prepare the draft.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="emailform" role="group" aria-label={`Email ${title}`}>
      <label>
        <span>Email “{title}” to</span>
        <select
          aria-label="Recipient"
          value={to}
          onChange={(e) => {
            setTo(e.target.value);
            setError(null); // the last error was about the previous choice
          }}
          disabled={!recipients}
        >
          <option value="">{recipients ? "Choose a recipient…" : "Loading…"}</option>
          {(recipients ?? []).map((r) => {
            const choice = recipientChoice(r);
            return (
              <option key={r.user_id} value={r.user_id} disabled={choice.disabled}>
                {choice.label}
              </option>
            );
          })}
        </select>
      </label>
      <div className="acts">
        <button type="button" className="btn small" disabled={!to || busy} onClick={() => void prepare()}>
          Prepare draft for approval
        </button>
        <button type="button" className="btn small" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
      <p className="note">Nothing is sent now: the draft waits in Approvals until you approve it and press Send now.</p>
      {error ? (
        <p className="errbox" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

/** The report's chart, drawn by the server from the verified table above it. */
function ReportFigure({ token, runId }: { token: string; runId: string }) {
  const [figure, setFigure] = useState<RunFigure | null>(null);
  useEffect(() => {
    let live = true;
    setFigure(null);
    fetchRunFigure(token, runId)
      .then((f) => {
        if (live) setFigure(f);
      })
      .catch(() => {
        // The chart is extra: the verified table above already carries every figure.
      });
    return () => {
      live = false;
    };
  }, [token, runId]);
  if (!figure) return null;
  return (
    <figure className="report-figure">
      <img src={figure.image} alt={`Chart. ${figure.caption}`} />
      <figcaption dir="auto">{figure.caption}</figcaption>
    </figure>
  );
}

/** "Make PDF": the report as a PDF, made on request and previewed in the chat. */
function ReportPdf({ token, runId, title }: { token: string; runId: string; title: string }) {
  const [pdf, setPdf] = useState<(RunPdf & { url: string }) | null>(null);
  const [shown, setShown] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => () => void (pdf && URL.revokeObjectURL(pdf.url)), [pdf]);
  const make = async () => {
    setBusy(true);
    setError(null);
    try {
      const made = await fetchRunPdf(token, runId);
      setPdf({ ...made, url: URL.createObjectURL(made.blob) });
      setShown(true);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 404
          ? "This report is no longer available to you (your access may have changed)."
          : err instanceof ApiError
            ? err.message
            : "Could not make the PDF.",
      );
    } finally {
      setBusy(false);
    }
  };
  const download = () => {
    if (!pdf) return;
    const link = document.createElement("a");
    link.href = pdf.url;
    link.download = pdf.filename;
    link.click();
  };
  if (!pdf) {
    return (
      <>
        <button type="button" className="btn small" disabled={busy} onClick={() => void make()}>
          {busy ? "Making PDF…" : "Make PDF"}
        </button>
        {error ? (
          <p className="errbox" role="alert">
            {error}
          </p>
        ) : null}
      </>
    );
  }
  return (
    <div className="pdfpreview" role="group" aria-label={`PDF of ${title}`}>
      <div className="pdfhead">
        <span aria-hidden="true">📄</span>
        <span className="name">{pdf.filename}</span>
        <span className="note">PDF · {Math.max(1, Math.round(pdf.blob.size / 1024))} KB</span>
        <span className="acts">
          <button type="button" className="btn small" aria-expanded={shown} onClick={() => setShown((v) => !v)}>
            {shown ? "Hide preview" : "Show preview"}
          </button>
          <button type="button" className="btn small" onClick={download}>
            Download
          </button>
          <button type="button" className="btn small" disabled={busy} onClick={() => void make()}>
            {busy ? "Making…" : "Remake"}
          </button>
        </span>
      </div>
      {shown ? <iframe title={`PDF preview: ${pdf.filename}`} src={`${pdf.url}#view=FitH`} /> : null}
      <p className="note">Made from the verified report above; nothing is stored or sent.</p>
      {error ? (
        <p className="errbox" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function Answer({
  turn,
  served,
  badge,
  focused,
  onCite,
  onCancel,
  canEmail,
  token,
  onDraftPrepared,
}: {
  turn: Turn;
  served: ModelStatus | null;
  badge: string;
  focused: string | null;
  onCite: (citationId: string) => void;
  onCancel: () => void;
  canEmail: boolean;
  token: string;
  onDraftPrepared: (draftId: string) => void;
}) {
  const { view, failure } = turn;
  const kind = runKind(view, failure);
  const saved = turn.id.startsWith("s-"); // replayed from a saved chat
  const verification = view.done ? verificationText(view.done) : null;
  const cite = (id: string) => {
    const c = view.citations.find((x) => x.citation_id === id);
    if (!c) return null;
    return (
      <button
        key={id}
        type="button"
        className="cite"
        aria-expanded={focused === id}
        aria-label={citationKind(c) === "document" ? `Open source: ${citationName(c)}` : `Show SQL evidence for ${citationName(c)}`}
        onClick={() => onCite(id)}
      >
        {citationNumber(view, id)}
      </button>
    );
  };
  const sentences = view.sentences.map((s, i) => (
    <p key={i} dir="auto">
      {s.text} {s.citations.map(cite)}
    </p>
  ));
  // An Arabic question: the Arabic reply first, then the exact English it stands for.
  const calculated = ["calculated", "numbers_checked"].includes(String(view.done?.verification?.narrative));
  const arabic = view.sentences.length > 0 && view.sentences.every((s) => s.arabic);
  const askedInArabic = view.steps.some((s) => s.step === "translation");
  const arabicAnswer = (
    <>
      {view.sentences.map((s, i) => (
        <p key={i} dir="rtl" lang="ar">
          {s.arabic} {s.citations.map(cite)}
        </p>
      ))}
      <p className="note" dir="rtl" lang="ar">
        ترجمة آلية. المرجع هو النص الإنجليزي الأصلي أدناه.
      </p>
      {quotedPassages(view).map((c) => (
        <figure key={c.citation_id} className="original-quote">
          <blockquote dir="auto">{c.quote}</blockquote>
          <figcaption>
            {cite(c.citation_id)}{" "}
            <button type="button" className="linkish" onClick={() => onCite(c.citation_id)}>
              {citationName(c)}
            </button>{" "}
            · {citationMeta(c)}
          </figcaption>
        </figure>
      ))}
    </>
  );
  const names = [...new Map(view.citations.map((c) => [citationName(c), c])).keys()];
  const finished = kind !== "running";
  const handler = view.handler ?? view.done?.handler ?? null;
  const handlerLabel = view.handlerLabel ?? (handler ? HANDLER_LABELS[handler] : null) ?? null;

  return (
    <div className="a">
      <span className="badge">{badge}</span>
      <div className="body">
        {handlerLabel ? (
          <span className={`chip handler h-${handler ?? "unknown"}`} title="Which part of the assistant answered">
            {handlerLabel}
          </span>
        ) : null}
        <div className="steps" aria-live="polite">
          {view.steps.map((s) => (
            <span key={s.step} className={`step${s.state === "retrying" ? " warn" : ""}`}>
              {s.label}
              {s.state === "retrying" && s.attempt ? ` (repair ${s.attempt - 1} of ${(s.maxAttempts ?? 3) - 1})` : ""}
            </span>
          ))}
          {turn.running && !view.done ? (
            <span className="step run">
              {view.reconnecting ? "Reconnecting…" : turn.reopening ? "Re-checking your access…" : "Working…"}{" "}
              {view.runId && !turn.reopening ? (
                <button type="button" className="linkish" onClick={onCancel}>
                  Cancel
                </button>
              ) : null}
            </span>
          ) : null}
        </div>

        {kind === "error" ? (
          <div className="errbox" role="alert">
            {saved && view.error?.code === "access_revoked"
              ? "You no longer have access to this answer, so it is hidden."
              : (failure ?? view.error?.message ?? "The request did not complete.")}
            {modelFailureText(view.error?.detail) ? ` Reason: ${modelFailureText(view.error?.detail)}.` : ""}
            {view.error?.code ? ` (${view.error.code}${view.error.detail ? ` · ${view.error.detail}` : ""})` : ""}
          </div>
        ) : null}
        {kind === "clarify" && view.done?.abstention ? <p className="clarify" dir="auto">{view.done.abstention.message}</p> : null}
        {kind === "refusal" && view.done?.abstention ? <p className="refuse" dir="auto">{view.done.abstention.message}</p> : null}
        {kind === "empty" ? <p className="note">The run ended without an answer ({view.done?.outcome}).</p> : null}

        {kind === "report" && view.table ? (
          <>
            {view.arabicSummary ? (
              <p dir="rtl" lang="ar">
                {view.arabicSummary}
              </p>
            ) : null}
            <p>
              <b>{view.title ?? "Verified result"}</b>
            </p>
            {calculated ? sentences : null}
            <div className="tw">
              <table className="res">
                <thead>
                  <tr>
                    <th>Figure</th>
                    {view.table.rows.map((_, i) => (
                      <th key={i} className="n">
                        {view.table?.row_labels?.[i] ?? "Value"}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {view.table.columns.map((column) => (
                    <tr key={column.key}>
                      <td>{column.label}</td>
                      {view.table?.rows.map((cells, i) => {
                        const cell = cells.find((c) => c.column === column.key);
                        return (
                          <td key={i} className="n">
                            {cell ? (
                              <>
                                {cell.display} {cite(cell.citation_id)}
                              </>
                            ) : null}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {view.done?.outcome === "published" && view.runId ? <ReportFigure token={token} runId={view.runId} /> : null}
            {calculated ? null : sentences}
            {view.definition ? (
              <p className="note">
                Definition: {String(view.definition.date_basis ?? "order_date") === "invoice_issue_date" ? "invoice issue date" : "order date"} basis; included statuses {(view.definition.included_statuses as string[]).join(", ")}{" "}
                (excluded {(view.definition.excluded_statuses as string[]).join(", ") || "none"});{" "}
                {String(view.definition.tax_treatment)}; currency {String(view.definition.currency)}.
              </p>
            ) : null}
          </>
        ) : null}

        {kind === "answer" ? (arabic ? arabicAnswer : sentences) : null}
        {kind === "answer" && askedInArabic && !arabic ? (
          <p className="note" dir="rtl" lang="ar">
            هذه الإجابة متاحة بالإنجليزية فقط.
          </p>
        ) : null}

        {finished ? (
          <div className="verify">
            {verifyPills(view, served).map((p) => (
              <span key={p.text} className={`vpill${p.warn ? " w" : ""}`}>
                {p.text}
              </span>
            ))}
          </div>
        ) : null}
        {verification && (kind === "report" || kind === "answer") ? <p className="note">{verification.text}</p> : null}
        {names.length && finished && !arabic ? (
          <div className="srcrow">
            {names.map((n) => (
              <span key={n} className="chip">
                {n}
              </span>
            ))}
          </div>
        ) : null}
        {kind === "report" && view.done?.outcome === "published" && view.runId ? (
          <div className="reportacts">
            <ReportPdf token={token} runId={view.runId} title={view.title ?? "Verified report"} />
            {canEmail ? (
              <EmailDraftForm token={token} runId={view.runId} title={view.title ?? "Verified report"} onPrepared={onDraftPrepared} />
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function SourceCard({
  token,
  runId,
  citation,
  n,
  on,
  openCount,
  onOpen,
}: {
  token: string;
  runId: string | null;
  citation: Citation;
  n: number;
  on: boolean;
  openCount: number;
  onOpen: () => void;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (on) ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [on]);
  const doc = citationKind(citation) === "document";
  return (
    <div ref={ref} className={`pcard${on ? " on" : ""}`}>
      <div className="top">
        <span className="num">{n}</span>
        <span className="name">{citationName(citation)}</span>
      </div>
      <div className="meta">
        <span>{citationMeta(citation)}</span>
      </div>
      {openCount > 0 ? (
        <div key={openCount} className="flex flex-col gap-2 text-[12.5px]">
          {doc && runId ? (
            <PassageDetail token={token} runId={runId} citation={citation} />
          ) : !doc ? (
            <EvidenceDetail token={token} citation={citation} compact />
          ) : (
            <p className="note">This source cannot be opened yet.</p>
          )}
        </div>
      ) : (
        <>
          {doc && citation.quote ? <blockquote>{citation.quote}</blockquote> : null}
          <div className="acts">
            <button type="button" className="btn small" onClick={onOpen}>
              {doc ? "Open passage" : "Show SQL evidence"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}

/** Media tab: one document an answer used, with its text and the quoted passage marked. */
function DocumentCard({
  token,
  document,
  open,
  onToggle,
}: {
  token: string;
  document: AnswerDocument;
  open: boolean;
  onToggle: () => void;
}) {
  const { citation, runId, numbers } = document;
  return (
    <div className={`pcard${open ? " on" : ""}`}>
      <div className="top">
        <span className="name" title={citationName(citation)}>
          {citationName(citation)}
        </span>
      </div>
      <div className="meta">
        <span>
          version {citation.version} · cited as {numbers.join(", ")}
        </span>
      </div>
      {open ? (
        <div key={`${runId}/${citation.citation_id}`} className="flex flex-col gap-2 text-[12.5px]">
          <PassageDetail token={token} runId={runId} citation={citation} whole />
        </div>
      ) : null}
      <div className="acts">
        <button type="button" className="btn small" aria-expanded={open} onClick={onToggle}>
          {open ? "Close document" : "Open document"}
        </button>
      </div>
    </div>
  );
}

export function ChatPage({
  token,
  identity,
  modelLabel,
  canEmail,
  showActivity,
  view,
  onNavigate,
  pages,
  onDraftPrepared,
  onScheduleTask,
  onSignOut,
  onSessionEnded,
}: {
  token: string;
  identity: Identity;
  /** e.g. "API unreachable" when the backend cannot be reached. */
  modelLabel: string | null;
  canEmail: boolean;
  showActivity: boolean;
  view: ShellView;
  onNavigate: (view: ShellView) => void;
  pages: Record<Exclude<ShellView, "chat">, ReactNode>;
  /** "Send email" prepared a draft for that exact report: show it in Approvals. */
  onDraftPrepared: (draftId: string) => void;
  /** A recurring request in the chat ("every day send my manager..."): open the
   * Scheduled tasks form filled in from it. Nothing is scheduled until it is saved. */
  onScheduleTask: (fields: TaskFields) => void;
  onSignOut: () => void;
  /** The server refused the session. Must be stable (it is an effect dependency). */
  onSessionEnded: () => void;
}) {
  const [state, dispatch] = useReducer(chatReducer, INITIAL_CHAT);
  // The latest state for callbacks that resolve later (a chat's history loading).
  const stateRef = useRef(state);
  stateRef.current = state;
  const [draft, setDraft] = useState("");
  // Voice: the transcript joins what is typed; the employee checks it, then sends it.
  const voice = useVoiceInput(token, (heard) => {
    setDraft((d) => withTranscript(d, heard.text));
    window.setTimeout(() => (document.getElementById("dockAsk") ?? document.getElementById("homeAsk"))?.focus(), 0);
  });
  // Quote: chat text the next question quotes. Queue: questions typed while an answer was
  // still coming (Ctrl+Enter), asked in order when the chat is free.
  const [quote, setQuote] = useState<string | null>(null);
  const [queue, setQueue] = useState<Queued[]>([]);
  const [chains, setChains] = useState(0); // messages whose questions are still being asked
  // Selected chat text, offered by a button beside it or by the right-click menu (``menu``).
  const [picked, setPicked] = useState<{ text: string; x: number; y: number; menu: boolean } | null>(null);
  const threadRef = useRef<HTMLDivElement | null>(null);
  // Recents: the server's list of this employee's chats, and the row awaiting a Delete confirmation.
  const [historyNote, setHistoryNote] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [open, setOpen] = useState(false); // narrow screens: rail + sidebar drawer
  const [menuOpen, setMenuOpen] = useState(false);
  const [searching, setSearching] = useState(false);
  const [panelOpen, setPanelOpen] = useState(false);
  const [sideHidden, setSideHidden] = useState(readSideHidden);
  useEffect(() => writeSideHidden(sideHidden), [sideHidden]);
  // Sidebar width, dragged by the handle on its right edge (wide screens only).
  const [sideWidth, setSideWidth] = useState(readWidth);
  const [resizing, setResizing] = useState(false);
  useEffect(() => writeWidth(sideWidth), [sideWidth]);
  const sideRef = useRef<HTMLElement | null>(null);
  const startResize = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const left = sideRef.current?.getBoundingClientRect().left ?? 56;
    const before = sideWidth;
    let hidden = false;
    setResizing(true);
    // Window listeners: the handle disappears with the sidebar when a drag hides it.
    const move = (ev: PointerEvent) => {
      if (hidden) return; // until the button is released (no text selection meanwhile)
      const target = dragTarget(ev.clientX - left, window.innerWidth);
      if (target.hide) {
        // Hidden, not shrunk: "Show the sidebar" brings it back at its earlier width.
        hidden = true;
        setSideWidth(before);
        setSideHidden(true);
        return;
      }
      setSideWidth(target.width);
    };
    const stop = () => {
      setResizing(false);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
  };
  const resizeKey = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const next = keyWidth(sideWidth, e.key, e.shiftKey, window.innerWidth);
    if (next === null) return;
    e.preventDefault();
    setSideWidth(next);
  };
  const [ptab, setPtab] = useState<"sources" | "media">("sources");
  const [focus, setFocus] = useState<{ turnId: string; citationId: string } | null>(null);
  // Each explicit open bumps the counter, remounting the detail view so it fetches again
  // (and the server re-checks access). 0 / missing = collapsed.
  const [opens, setOpens] = useState<Record<string, number>>({});
  const [openDocument, setOpenDocument] = useState<string | null>(null); // Media tab
  const shownDocuments = useRef(new Set<string>()); // turns whose document was opened once
  const controllers = useRef(new Map<string, AbortController>());
  // M8: the model status button. Checked on sign-in, every 30 s and when clicked (a click
  // skips the server's short cache). "Connected" only after the backend confirmed the
  // pinned model and authenticated gateway access (modelStatusView.ts).
  const [served, setServed] = useState<ModelStatus | null>(null);
  const [check, setCheck] = useState<CheckOutcome>({ kind: "checking" });
  const checkSeq = useRef(0);
  // The last result shown, and whether one failure after it is being checked again.
  const settled = useRef<CheckOutcome>({ kind: "checking" });
  const held = useRef(false);
  const again = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const recheck = useCallback(
    (refresh: boolean) => {
      const seq = ++checkSeq.current;
      clearTimeout(again.current);
      if (refresh) setCheck({ kind: "checking" });
      const settle = (outcome: CheckOutcome) => {
        if (seq !== checkSeq.current) return;
        if (!refresh && !held.current && mayBeBrief(settled.current, outcome, TEST_ALLOW_FAKE_MODEL)) {
          held.current = true;
          again.current = setTimeout(() => recheck(false), CONFIRM_OFFLINE_MS);
          return;
        }
        held.current = false;
        settled.current = outcome;
        setServed(outcome.kind === "status" ? outcome.status : null);
        setCheck(outcome);
        if (outcome.kind === "session_ended") onSessionEnded();
      };
      // Checking a failure again must not read the server's cached answer.
      api.modelStatus(token, refresh || held.current).then(
        (s) => settle({ kind: "status", status: s }),
        (err: unknown) =>
          settle({ kind: err instanceof ApiError && err.status === 401 ? "session_ended" : "backend_offline" }),
      );
    },
    [token, onSessionEnded],
  );
  useEffect(() => {
    const seq = checkSeq; // the ref object (not a rendered node); bumping it drops late replies
    recheck(false);
    const timer = setInterval(() => recheck(false), 30_000);
    return () => {
      seq.current++;
      clearInterval(timer);
      clearTimeout(again.current);
    };
  }, [recheck]);
  const button = statusButton(check, TEST_ALLOW_FAKE_MODEL);
  // Real-model only: a new question can be sent only while the backend has verified the
  // pinned Qwen model (authenticated readiness). Saved chats stay readable either way.
  const sendable = canSend(check, TEST_ALLOW_FAKE_MODEL);
  const threadEnd = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const live = controllers.current;
    return () => live.forEach((c) => c.abort());
  }, []);

  // Saved chats: listed once per sign-in (the token changes on every sign-in).
  useEffect(() => {
    let live = true;
    history.list(token).then(
      (items) => {
        if (!live) return;
        setHistoryNote(null);
        dispatch({
          type: "saved",
          items: items.map((c) => ({ serverId: c.conversation_id, title: c.title, updatedAt: c.updated_at })),
        });
      },
      () => live && setHistoryNote("Saved chats could not be loaded."),
    );
    return () => {
      live = false;
    };
  }, [token]);

  const conversation = activeConversation(state);
  const turns = conversation?.turns ?? EMPTY_TURNS;
  const lastTurn = turns[turns.length - 1] ?? null;
  const sourceCount = turns.reduce((n, t) => n + t.view.citations.length, 0);
  const documents = answerDocuments(turns);

  // A new answer that quotes a document shows that document beside it. Not for a reopened
  // chat, and not where the panel would cover the answer (the width used in shell.css).
  const newest = documents[0];
  useEffect(() => {
    if (!newest || newest.turnId !== lastTurn?.id || newest.turnId.startsWith("s-")) return;
    if (shownDocuments.current.has(newest.turnId)) return;
    shownDocuments.current.add(newest.turnId);
    if (!window.matchMedia("(min-width: 1181px)").matches) return;
    setOpenDocument(newest.key);
    setPtab("media");
    setPanelOpen(true);
  }, [newest, lastTurn?.id]);

  useEffect(() => {
    threadEnd.current?.scrollIntoView({ block: "end" });
  }, [turns.length, lastTurn?.view.done, lastTurn?.view.steps.length]);

  const go = (v: ShellView) => {
    setMenuOpen(false);
    setOpen(false);
    onNavigate(v);
  };

  const ask = useCallback(
    (question: string, quoted: string | null = null) => {
      const text = question.trim();
      if (!text || !sendable || overLimit(text)) return; // never sent shortened
      const current = activeConversation(state);
      const conversationId = current?.id ?? `local-${newRequestId()}`;
      let serverId = current?.serverId ?? null;
      // One message may hold several questions: the server answers the first and names the
      // others, which are asked here one after another in the same chat.
      const turn = async (asked: string, quiet: boolean, cited: string | null = null): Promise<string[]> => {
        const turnId = `t-${newRequestId()}`;
        dispatch({
          type: "ask",
          conversationId,
          turnId,
          question: asked,
          view: EMPTY_RUN,
          at: new Date().toISOString(),
          quiet,
          quote: cited,
        });
        const controller = new AbortController();
        controllers.current.set(turnId, controller);
        let started: ChatStart | null = null;
        let last: RunView | null = null;
        const failure = await executeChatTurn(
          token,
          asked,
          serverId,
          controller.signal,
          (next) => {
            last = next;
            dispatch({ type: "view", conversationId, turnId, view: next });
          },
          () => {}, // drafts are prepared explicitly with "Send email" under the report
          (start) => {
            started = start;
            if (!start.conversationId) return;
            serverId = start.conversationId;
            dispatch({ type: "bind", conversationId, serverId });
          },
          cited,
        );
        if (controllers.current.get(turnId) === controller) controllers.current.delete(turnId);
        if (controller.signal.aborted) return [];
        dispatch({ type: "finish", conversationId, turnId, failure });
        return quiet ? [] : askNext(started, last, failure);
      };
      setDraft("");
      setQuote(null);
      setChains((n) => n + 1);
      void (async () => {
        try {
          for (const next of await turn(text, false, quoted)) {
            if (!stateRef.current.conversations.some((c) => c.id === conversationId)) return;
            await turn(next, true);
          }
        } finally {
          setChains((n) => n - 1);
        }
      })();
    },
    [state, token, sendable],
  );

  // Reopen a chat (every time, not only the first): hide its saved answers at once, fetch
  // its turns again, then replay each answer from its run. The server re-checks current
  // access while replaying, so an answer the employee may no longer see stays hidden.
  // A clarifying question has no run.
  const reopen = useCallback(
    (conversation: Conversation) => {
      if (!canRevalidate(conversation) || !conversation.serverId) return;
      const conversationId = conversation.id;
      // A newer reply still streaming here keeps running; only saved answers are re-checked.
      conversation.turns.filter((t) => !isLive(t)).forEach((t) => controllers.current.get(t.id)?.abort());
      dispatch({ type: "revalidating", conversationId });
      setOpens({});
      setFocus(null);
      history.get(token, conversation.serverId).then(
        (detail) => {
          const turns: Turn[] = detail.turns.map((t) => ({
            id: `s-${t.turn_id}`,
            question: t.question,
            quote: t.quote ?? null,
            quoteHidden: t.quote_hidden ?? false,
            view: t.run_id
              ? { ...EMPTY_RUN, runId: t.run_id, handler: t.handler, handlerLabel: t.handler_label }
              : clarifyView(t.reply ?? ""),
            failure: null,
            running: Boolean(t.run_id),
            reopening: Boolean(t.run_id),
          }));
          // Replies produced in this page and not hidden by the reopen (still streaming, or
          // finished while the history was loading) are kept as they are, not replayed.
          const current = stateRef.current.conversations.find((c) => c.id === conversationId);
          const liveRuns = new Set(
            (current?.turns ?? [])
              .filter((t) => t.view.runId && !t.reopening && !t.id.startsWith("s-"))
              .map((t) => t.view.runId),
          );
          dispatch({ type: "opened", conversationId, turns });
          for (const t of turns) {
            const runId = t.view.runId;
            if (!runId || liveRuns.has(runId)) continue; // live replies are not replayed
            const controller = new AbortController();
            controllers.current.get(t.id)?.abort();
            controllers.current.set(t.id, controller);
            void replayRun(token, runId, controller.signal, (next) =>
              dispatch({
                type: "view",
                conversationId,
                turnId: t.id,
                view: { ...next, handler: next.handler ?? t.view.handler, handlerLabel: next.handlerLabel ?? t.view.handlerLabel },
              }),
            ).then((failure) => {
              if (controllers.current.get(t.id) === controller) controllers.current.delete(t.id);
              if (controller.signal.aborted) return;
              dispatch({ type: "finish", conversationId, turnId: t.id, failure });
            });
          }
        },
        (err: unknown) => {
          if (err instanceof ApiError && err.status === 404) {
            dispatch({ type: "removed", conversationId });
            setQueue((q) => withoutChat(q, conversationId));
            setHistoryNote("That chat is no longer available.");
          } else {
            setHistoryNote("The chat could not be opened. Try again.");
          }
        },
      );
    },
    [token],
  );

  const removeSaved = async (conversation: Conversation) => {
    setConfirming(null);
    if (conversation.serverId) {
      try {
        await history.remove(token, conversation.serverId);
      } catch (err) {
        if (!(err instanceof ApiError && err.status === 404)) {
          setHistoryNote("The chat could not be deleted. Try again.");
          return;
        }
      }
    }
    conversation.turns.forEach((t) => controllers.current.get(t.id)?.abort());
    dispatch({ type: "removed", conversationId: conversation.id });
    setQueue((q) => withoutChat(q, conversation.id));
    setHistoryNote(null);
  };

  const cancel = async (turn: Turn) => {
    if (!turn.view.runId) return;
    try {
      await cancelReport(token, turn.view.runId);
    } catch {
      /* the run's own events report the outcome */
    }
  };

  // A citation click focuses its card and opens it: the passage or evidence is fetched
  // from the server at that moment, so the reader's current access is checked.
  const openCitation = (turnId: string, citationId: string) => {
    const key = `${turnId}/${citationId}`;
    setFocus({ turnId, citationId });
    setOpens((o) => ({ ...o, [key]: (o[key] ?? 0) + 1 }));
    setPtab("sources");
    setPanelOpen(true);
  };

  const closePanel = () => {
    setPanelOpen(false);
    setOpens({});
    setOpenDocument(null);
    setFocus(null);
  };

  const openChat = (c: Conversation) => {
    dispatch({ type: "select", id: c.id });
    reopen(c);
    setFocus(null);
    go("chat");
  };

  const openFound = (row: SearchRow) => {
    setSearching(false);
    const item = { serverId: row.serverId, title: row.title, updatedAt: row.updatedAt };
    dispatch({ type: "found", item }); // nothing changes when Recents already has it
    openChat(state.conversations.find((c) => c.serverId === row.serverId) ?? unopened(item));
  };

  const newChat = () => {
    dispatch({ type: "new" });
    setFocus(null);
    go("chat");
  };

  // Back and forward (top bar, Alt+Left and Alt+Right) between the pages and chats opened
  // since sign-in. The trail follows what is on screen, however it was opened.
  const [trail, setTrail] = useState<Trail<ShellView>>(() => startTrail({ view, chat: null }));
  const place: Place<ShellView> = { view, chat: view === "chat" ? state.activeId : null };
  useEffect(() => {
    setTrail((t) => visit(t, { view: place.view, chat: place.chat }));
  }, [place.view, place.chat]);
  const chatExists = (id: string) => state.conversations.some((c) => c.id === id);
  const target = { back: stepTo(trail, -1, chatExists), forward: stepTo(trail, 1, chatExists) };
  const travel = (way: "back" | "forward") => {
    const at = target[way];
    const to = at === null ? undefined : trail.places[at];
    if (at === null || !to) return;
    setTrail({ ...trail, at });
    if (to.view === "chat") {
      const chat = state.conversations.find((c) => c.id === to.chat);
      if (chat) {
        dispatch({ type: "select", id: chat.id });
        reopen(chat); // access is checked again, as from Recents
      } else {
        dispatch({ type: "new" });
      }
      setFocus(null);
    }
    go(to.view);
  };
  const travelRef = useRef(travel);
  travelRef.current = travel;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearching(true);
        return;
      }
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key === ".") {
        e.preventDefault();
        setSideHidden((h) => !h);
        return;
      }
      // On a Mac, Option with an arrow moves the cursor by a word.
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || navigator.platform.startsWith("Mac")) return;
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault(); // a browser would leave the app, which signs the employee out
      if (document.querySelector("dialog[open]")) return;
      travelRef.current(e.key === "ArrowLeft" ? "back" : "forward");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const short = shortName(identity.display_name);
  const badge = (identity.tenant.name || "A").slice(0, 1).toUpperCase();
  const anyRunning = turns.some((t) => t.running);
  const busy = anyRunning || chains > 0;
  // Stop: cancels this chat's running answers (each one once its run has started).
  const runningHere = turns.filter((t) => t.running && !t.view.done);
  const stopRuns = runningHere.filter((t) => t.view.runId && !t.reopening);
  const onStop = runningHere.length === 0 ? undefined : stopRuns.length === 0 ? null : () => stopRuns.forEach((t) => void cancel(t));
  const activeId = state.activeId;

  // The next queued question of this chat, as soon as it is free again.
  useEffect(() => {
    const found = nextQueued(queue, activeId, busy || !sendable);
    if (!found) return;
    setQueue(found.rest);
    ask(found.next.question, found.next.quote);
  }, [queue, activeId, busy, sendable, ask]);

  const queueDraft = () => {
    const text = draft.trim();
    if (!text || !activeId || overLimit(text)) return;
    setQueue((q) => [...q, { id: newRequestId(), conversationId: activeId, question: text, quote }]);
    setDraft("");
    setQuote(null);
  };

  /** Raw text selected inside the chat, or null (the browser's own menu is then shown). */
  const selectedInThread = (): { text: string; rect: DOMRect } | null => {
    const selection = window.getSelection();
    const root = threadRef.current;
    if (!selection || selection.isCollapsed || selection.rangeCount === 0 || !root) return null;
    const range = selection.getRangeAt(0);
    if (!root.contains(range.commonAncestorContainer)) return null;
    const text = selection.toString();
    return text.trim() ? { text, rect: range.getBoundingClientRect() } : null;
  };
  const onThreadMouseUp = (e: ReactMouseEvent) => {
    if (e.button !== 0) return; // a right-click opens the menu instead
    window.setTimeout(() => {
      const found = selectedInThread();
      setPicked((p) => (found ? { text: found.text, x: found.rect.left + found.rect.width / 2, y: found.rect.top, menu: false } : p?.menu ? p : null));
    }, 0);
  };
  const onThreadContextMenu = (e: ReactMouseEvent) => {
    const found = selectedInThread();
    if (!found) return;
    e.preventDefault(); // also keeps the desktop app's own menu closed
    setPicked({ text: found.text, x: Math.min(e.clientX, window.innerWidth - 150), y: Math.min(e.clientY, window.innerHeight - 90), menu: true });
  };
  const quotePicked = () => {
    const text = picked ? quoteFrom(picked.text) : null;
    setPicked(null);
    if (!text) return;
    setQuote(text);
    window.getSelection()?.removeAllRanges();
    document.getElementById(activeId ? "dockAsk" : "homeAsk")?.focus();
  };
  const copyPicked = () => {
    // Copied before the menu closes, while the selection is still there.
    if (picked) void copyText(picked.text);
    setPicked(null);
  };
  useEffect(() => {
    if (!picked) return;
    const close = () => setPicked(null);
    const onDown = (e: MouseEvent) => {
      if (!(e.target instanceof Element && e.target.closest(".pick"))) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    const onSelection = () => {
      if (!picked.menu && window.getSelection()?.isCollapsed) close();
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    document.addEventListener("selectionchange", onSelection);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
      document.removeEventListener("selectionchange", onSelection);
    };
  }, [picked]);
  useEffect(() => setPicked(null), [activeId, view]);
  const recents = state.conversations;
  const railButton = (v: ShellView, icon: keyof typeof ICONS, label: string) => (
    <button
      type="button"
      title={label}
      aria-label={label}
      aria-current={view === v ? "page" : undefined}
      onClick={() => {
        // Coming back to Ask from another page reopens the open chat (access re-checked).
        if (v === "chat" && view !== "chat" && conversation) reopen(conversation);
        go(v);
      }}
    >
      <Svg k={icon} />
    </button>
  );

  return (
    <div
      className={`eaios-shell app${panelOpen && view === "chat" ? " with-panel" : ""}${open ? " open" : ""}${sideHidden ? " side-hidden" : ""}${resizing ? " resizing" : ""}`}
      style={{ "--side-w": `${sideWidth}px` } as CSSProperties}
    >
      <nav className="rail" aria-label="Main">
        {railButton("chat", "chat", "Ask")}
        {railButton("files", "files", "Files and sources")}
        {railButton("approvals", "appr", "Approvals")}
        {canEmail ? railButton("tasks", "tasks", "Scheduled tasks") : null}
        {showActivity ? railButton("activity", "act", "Activity log") : null}
        <span className="sep" />
        {railButton("settings", "gear", "Settings")}
        <span className="grow" />
        <button
          type="button"
          className="me"
          aria-label="Account menu"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((m) => !m)}
        >
          <span className="avatar">{initials(identity.display_name)}</span>
        </button>
        {menuOpen ? (
          <div className="menu" role="menu">
            <div className="who">
              <b>{identity.display_name}</b>
              <small>
                {identity.roles.join(", ") || "member"} · {identity.tenant.name}
              </small>
            </div>
            <button type="button" role="menuitem" className="row" onClick={() => go("settings")}>
              <Svg k="gear" />
              Settings
            </button>
            <button type="button" role="menuitem" className="row" onClick={onSignOut}>
              <Svg k="lock" />
              Sign out
            </button>
          </div>
        ) : null}
      </nav>

      <aside className="side" id="eaios-side" aria-label="Conversations" ref={sideRef}>
        <div
          className="side-resize"
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize the sidebar"
          aria-controls="eaios-side"
          aria-valuemin={SIDE_MIN}
          aria-valuemax={maxWidth(typeof window === "undefined" ? 1280 : window.innerWidth)}
          aria-valuenow={sideWidth}
          title="Drag to resize. Double-click to reset."
          tabIndex={0}
          onPointerDown={startResize}
          onDoubleClick={() => setSideWidth(SIDE_DEFAULT)}
          onKeyDown={resizeKey}
        />
        <div className="side-head">
          <span className="brand">{identity.tenant.name.replace(/\s+Solutions$/, "")} Assistant</span>
          <span className="sp" />
          <button
            type="button"
            className="iconbtn"
            aria-label="Search chats"
            title="Search chats (Ctrl+K)"
            aria-haspopup="dialog"
            onClick={() => setSearching(true)}
          >
            <Svg k="search" />
          </button>
          <button
            type="button"
            className="iconbtn"
            aria-label="Hide the sidebar"
            title="Hide the sidebar (Ctrl+.)"
            aria-expanded
            aria-controls="eaios-side"
            onClick={() => {
              setSideHidden(true);
              setOpen(false);
            }}
          >
            <Svg k="sidebar" />
          </button>
        </div>
        <div className="side-scroll">
          <button type="button" className="row" onClick={newChat}>
            <Svg k="pen" />
            New chat
          </button>
          <div className="label">Recents</div>
          {historyNote ? <p className="side-empty" role="status">{historyNote}</p> : null}
          {recents.length === 0 ? (
            <p className="side-empty">
              Your saved chats appear here.
            </p>
          ) : (
            recents.map((c) =>
              confirming === c.id ? (
                <div key={c.id} className="row confirm" role="group" aria-label={`Delete chat: ${c.title}`}>
                  <span className="t">Delete this chat?</span>
                  <span className="sp" />
                  <button type="button" className="btn small danger" onClick={() => void removeSaved(c)}>
                    Delete
                  </button>
                  <button type="button" className="btn small" onClick={() => setConfirming(null)}>
                    Cancel
                  </button>
                </div>
              ) : (
                <div key={c.id} className="recent" data-conversation={c.serverId ?? undefined}>
                  <button
                    type="button"
                    className="row"
                    aria-current={view === "chat" && c.id === state.activeId ? "page" : undefined}
                    disabled={!c.serverId && c.turns.some((t) => t.running)}
                    onClick={() => openChat(c)}
                  >
                    <span className="t" dir="auto">{c.title}</span>
                  </button>
                  <button
                    type="button"
                    className="iconbtn del"
                    aria-label={`Delete chat: ${c.title}`}
                    title="Delete chat"
                    disabled={!c.serverId}
                    onClick={() => setConfirming(c.id)}
                  >
                    <Svg k="trash" size={15} />
                  </button>
                </div>
              ),
            )
          )}
        </div>
      </aside>
      {searching ? (
        <SearchDialog
          token={token}
          conversations={state.conversations}
          onOpen={openFound}
          onClose={() => setSearching(false)}
        />
      ) : null}
      <div className="scrim" aria-hidden onClick={() => setOpen(false)} />

      <main className="canvas">
        <div className="topbar">
          <div className="left">
            <button type="button" className="iconbtn menu-btn" aria-label="Open menu" onClick={() => setOpen(true)}>
              <Svg k="menu" />
            </button>
            <button
              type="button"
              className="iconbtn side-show"
              aria-label="Show the sidebar"
              title="Show the sidebar (Ctrl+.)"
              aria-expanded={false}
              aria-controls="eaios-side"
              onClick={() => setSideHidden(false)}
            >
              <Svg k="sidebar" />
            </button>
            {(["back", "forward"] as const).map((way) => (
              <button
                key={way}
                type="button"
                className="iconbtn"
                aria-label={way === "back" ? "Back" : "Forward"}
                title={way === "back" ? "Back (Alt+Left)" : "Forward (Alt+Right)"}
                disabled={target[way] === null}
                onClick={() => travel(way)}
              >
                <Svg k={way} />
              </button>
            ))}
          </div>
          <div className="scope">
            <span>Limited to what</span>
            <b style={{ color: "var(--fg)" }}>{short}</b>
            <span>can open:</span>
            <span className="chip">{scopeText(identity)}</span>
            {modelLabel ? <span className="chip warn">{modelLabel}</span> : null}
            <button
              type="button"
              className={`chip status ${button.tone}`}
              title={button.title}
              aria-label={`Model status: ${button.label}. ${button.title}`}
              aria-live="polite"
              onClick={() => recheck(true)}
            >
              <span className="dot" aria-hidden />
              {button.label}
            </button>
          </div>
          <div className="right">
            {view === "chat" ? (
              <button
                type="button"
                className="iconbtn"
                aria-label="Sources and media panel"
                title="Sources and media"
                aria-pressed={panelOpen}
                onClick={() => (panelOpen ? closePanel() : setPanelOpen(true))}
              >
                <Svg k="panel" />
              </button>
            ) : null}
            <button type="button" className="iconbtn" aria-label="Appearance" title="Appearance" onClick={() => go("settings")}>
              <Svg k="theme" />
            </button>
          </div>
        </div>

        {view === "chat" && !conversation ? (
          <section className="view home">
            <h1>What can I find for you today, {short}?</h1>
            <Composer
              id="homeAsk"
              placeholder="Ask about policies, contracts, budgets, sales…"
              value={draft}
              onChange={setDraft}
              disabled={!sendable}
              onSubmit={() => ask(draft, quote)}
              onUpload={() => go("files")}
              quote={quote}
              onClearQuote={() => setQuote(null)}
              voice={voice}
            />
            <ModelNote check={check} sendable={sendable} />
            <p className="asknote">{INDEPENDENT_NOTE}</p>
          </section>
        ) : null}

        {view === "chat" && conversation ? (
          <section className="view convo" aria-label="Conversation">
            <div className="thread" ref={threadRef} onMouseUp={onThreadMouseUp} onContextMenu={onThreadContextMenu}>
              {turns.map((turn) => (
                <div key={turn.id} style={{ display: "contents" }}>
                  <div className="u" dir="auto">
                    {turn.quote ? (
                      <blockquote className="uquote" dir="auto">
                        {turn.quote}
                      </blockquote>
                    ) : turn.quoteHidden ? (
                      <blockquote className="uquote">Quoted text hidden: you no longer have access to the answer it came from.</blockquote>
                    ) : null}
                    {turn.question}
                  </div>
                  <Answer
                    turn={turn}
                    served={served}
                    badge={badge}
                    focused={focus?.turnId === turn.id ? focus.citationId : null}
                    onCite={(id) => openCitation(turn.id, id)}
                    onCancel={() => void cancel(turn)}
                    canEmail={canEmail}
                    token={token}
                    onDraftPrepared={onDraftPrepared}
                  />
                  <TaskHint
                    question={turn.question}
                    enabled={canEmail && Boolean(turn.view.done)}
                    onSchedule={onScheduleTask}
                  />
                </div>
              ))}
              <div ref={threadEnd} />
            </div>
            <div className="dock">
              <Composer
                id="dockAsk"
                placeholder="Ask a follow-up…"
                value={draft}
                onChange={setDraft}
                disabled={busy || !sendable}
                onSubmit={() => ask(draft, quote)}
                onUpload={() => go("files")}
                busy={busy}
                onQueue={queueDraft}
                queued={queue.filter((q) => q.conversationId === activeId)}
                onUnqueue={(id) => setQueue((q) => q.filter((item) => item.id !== id))}
                quote={quote}
                onClearQuote={() => setQuote(null)}
                onStop={onStop}
                voice={voice}
              />
              <ModelNote check={check} sendable={sendable} />
            <p className="asknote">{INDEPENDENT_NOTE}</p>
            </div>
            {picked ? (
              <div
                className={picked.menu ? "pick at-cursor" : "pick"}
                role="menu"
                aria-label="Selected text"
                style={{ left: picked.x, top: picked.y }}
                onMouseDown={(e) => e.preventDefault()}
              >
                <button type="button" role="menuitem" onClick={quotePicked}>
                  <Svg k="quote" size={14} />
                  Quote
                </button>
                {picked.menu ? (
                  <button type="button" role="menuitem" onClick={copyPicked}>
                    <Svg k="copy" size={14} />
                    Copy
                  </button>
                ) : null}
              </div>
            ) : null}
          </section>
        ) : null}

        {(Object.keys(pages) as Exclude<ShellView, "chat">[]).map((key) => (
          <section key={key} className="view" hidden={view !== key}>
            <div className="page">{pages[key]}</div>
          </section>
        ))}
      </main>

      <aside className="panel" aria-label="Sources and media">
        <div className="panel-head">
          <div className="seg" role="tablist" aria-label="Panel tabs">
            <button type="button" role="tab" aria-selected={ptab === "sources"} onClick={() => setPtab("sources")}>
              Sources<b>{sourceCount}</b>
            </button>
            <button type="button" role="tab" aria-selected={ptab === "media"} onClick={() => setPtab("media")}>
              Media<b>{documents.length}</b>
            </button>
          </div>
          <span className="sp" />
          <button type="button" className="iconbtn" aria-label="Close panel" onClick={closePanel}>
            <Svg k="close" />
          </button>
        </div>
        <div className="panel-body" role="tabpanel">
          {ptab === "media" ? (
            documents.length === 0 ? (
              <p className="pempty">Documents used in an answer appear here, with the quoted passage highlighted.</p>
            ) : (
              documents.map((d) => (
                <DocumentCard
                  key={d.key}
                  token={token}
                  document={d}
                  open={openDocument === d.key}
                  onToggle={() => setOpenDocument(openDocument === d.key ? null : d.key)}
                />
              ))
            )
          ) : sourceCount === 0 ? (
            <p className="pempty">
              Sources used in this chat appear here. Click a numbered citation in an answer to jump to its passage.
            </p>
          ) : (
            <>
              <p className="note">Opening a source asks the server again, so your current access is checked.</p>
              {turns
                .filter((t) => t.view.citations.length > 0)
                .map((t) => (
                  <div key={t.id} style={{ display: "contents" }}>
                    <div className="pgroup">{t.question}</div>
                    {t.view.citations.map((c) => {
                      const key = `${t.id}/${c.citation_id}`;
                      return (
                        <SourceCard
                          key={key}
                          token={token}
                          runId={t.view.runId}
                          citation={c}
                          n={citationNumber(t.view, c.citation_id)}
                          on={focus?.turnId === t.id && focus.citationId === c.citation_id}
                          openCount={opens[key] ?? 0}
                          onOpen={() => openCitation(t.id, c.citation_id)}
                        />
                      );
                    })}
                  </div>
                ))}
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
