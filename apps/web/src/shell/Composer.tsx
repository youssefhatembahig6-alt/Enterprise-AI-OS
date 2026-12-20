/**
 * The composer at the bottom of Ask (prototype .composer-wrap): queued questions, the quote,
 * then attach | question | microphone | stop | send, and the keyboard hint.
 *
 * Enter asks (or queues while an answer is coming), Shift+Enter adds a line. The whole draft
 * is kept (a paste is never cut); past the API's limit it says so and nothing is sent.
 */
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { limitNote } from "../questionLimit";
import { composerKey, type Queued } from "../quoteQueue";
import type { VoiceInput } from "../useVoiceInput";
import type { SourceScope } from "../reports";
import {
  approvalCovers,
  CONSULTANT_SOURCES,
  LIVE_SOURCES,
  webApprovalText,
  type ConsultantSource,
  type LiveSource,
  type WebApproval,
} from "../consultant";
import { MAX_VOICE_SECONDS } from "../voice";
import { isArabic } from "./text";
import { Icon } from "./ui";

function clock(seconds: number): string {
  const s = Math.floor(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export const COMPOSER_ID = "ask";

/** Where the next answer may come from (ADR 0604). Drive only is offered once the
 * connected folder is ready; it never falls back to other sources. */
export function SourcesPicker({
  value,
  onChange,
  driveReady,
  driveNote,
}: {
  value: SourceScope;
  onChange: (v: SourceScope) => void;
  driveReady: boolean;
  driveNote: string;
}) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  const pick = (v: SourceScope) => {
    onChange(v);
    setOpen(false);
    button.current?.focus();
  };
  const label = value === "drive" ? "Drive only" : "Company";
  return (
    <div
      className="scope-pick"
      ref={wrap}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          setOpen(false);
          button.current?.focus();
        }
      }}
    >
      <button
        ref={button}
        type="button"
        className={value === "drive" ? "drive" : undefined}
        aria-haspopup="true"
        aria-expanded={open}
        aria-label={`Sources: ${label}. Change where answers come from`}
        title="Where answers come from"
        onClick={() => setOpen((o) => !o)}
      >
        <Icon k={value === "drive" ? "files" : "db"} />
        <span className="lbl">{label}</span>
      </button>
      {open ? (
        <div className="scope-menu" role="group" aria-label="Search in">
          <label>
            <input type="radio" name="eaios-scope" checked={value === "company"} onChange={() => pick("company")} autoFocus={value === "company"} />
            <span>
              Company sources
              <small>Reports and documents you can open</small>
            </span>
          </label>
          <label className={driveReady ? undefined : "off"}>
            <input
              type="radio"
              name="eaios-scope"
              checked={value === "drive"}
              disabled={!driveReady}
              onChange={() => pick("drive")}
              autoFocus={value === "drive"}
            />
            <span>
              Google Drive only
              <small>{driveNote}</small>
            </span>
          </label>
        </div>
      ) : null}
    </div>
  );
}

/** PR 1: the explicit Consultant mode switch, with the company sources it may use. */
export function ConsultantToggle({
  on,
  onChange,
  sources,
  onSources,
  live = {},
  webQuery = "",
  onWebQuery,
  webApproval = null,
  onWebApproval,
  requestWebApproval,
}: {
  on: boolean;
  onChange: (on: boolean) => void;
  sources: ConsultantSource[];
  onSources: (s: ConsultantSource[]) => void;
  /** Which live business sources this person can use now (loaded from their status). */
  live?: Partial<Record<LiveSource, boolean>>;
  webQuery?: string;
  onWebQuery?: (q: string) => void;
  webApproval?: WebApproval | null;
  onWebApproval?: (a: WebApproval | null) => void;
  /** Asks the server for a single-use approval of exactly this text; resolves to the
   *  approval, or rejects with the refusal shown to the employee. */
  requestWebApproval?: (query: string) => Promise<WebApproval>;
}) {
  const [open, setOpen] = useState(false);
  const [approving, setApproving] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const webOn = sources.includes("web_search") && Boolean(live.web_search);
  const wrap = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  const toggle = (key: ConsultantSource) =>
    onSources(sources.includes(key) ? sources.filter((s) => s !== key) : [...sources, key]);
  return (
    <div
      className="scope-pick consult-pick"
      ref={wrap}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          setOpen(false);
        }
      }}
    >
      <button
        type="button"
        className={on ? "drive" : undefined}
        aria-pressed={on}
        title="Business Consultant: a decision brief from company evidence"
        onClick={() => {
          onChange(!on);
          setOpen(!on);
        }}
      >
        <Icon k="db" />
        <span className="lbl">{on ? "Consultant on" : "Consultant"}</span>
      </button>
      {open && on ? (
        <div className="scope-menu" role="group" aria-label="Consultant sources">
          {CONSULTANT_SOURCES.map((s) => (
            <label key={s.key}>
              <input type="checkbox" checked={sources.includes(s.key)} onChange={() => toggle(s.key)} />
              <span>
                {s.label}
                <small>{s.labelAr}</small>
              </span>
            </label>
          ))}
          <div className="scope-sub" role="group" aria-label="Live business sources">
            <small className="muted">Live business sources · read with your access</small>
            {LIVE_SOURCES.map((s) => {
              const usable = Boolean(live[s.key]);
              return (
                <label key={s.key} className={usable ? undefined : "muted"} title={usable ? s.hint : "Not connected or not allowed for you"}>
                  <input
                    type="checkbox"
                    disabled={!usable}
                    checked={usable && sources.includes(s.key)}
                    onChange={() => toggle(s.key)}
                  />
                  <span>
                    {s.label}
                    <small>{usable ? s.hint : "Not available"}</small>
                  </span>
                </label>
              );
            })}
          </div>
          {webOn && onWebQuery && onWebApproval && requestWebApproval ? (
            <div className="scope-sub web-approval" role="group" aria-label="Web search query">
              <label>
                <span>Public query (no company, customer or people names, no amounts or links)</span>
                <input
                  value={webQuery}
                  maxLength={200}
                  dir="auto"
                  onChange={(e) => {
                    onWebQuery(e.target.value);
                    onWebApproval(null); // any edit needs a fresh approval
                    setRefusal(null);
                  }}
                />
              </label>
              {webQuery.trim().length >= 3 ? (
                approvalCovers(webApproval, webQuery) ? (
                  <small role="status">
                    Approved for the next question only (one search, expires in 10 minutes).{" "}
                    <button type="button" className="btn sm" onClick={() => onWebApproval(null)}>
                      Withdraw
                    </button>
                  </small>
                ) : (
                  <p className="muted">
                    {webApprovalText(webQuery)}{" "}
                    <button
                      type="button"
                      className="btn sm"
                      disabled={approving}
                      aria-busy={approving}
                      onClick={async () => {
                        setApproving(true);
                        setRefusal(null);
                        try {
                          onWebApproval(await requestWebApproval(webQuery));
                        } catch (e) {
                          setRefusal(e instanceof Error ? e.message : String(e));
                        } finally {
                          setApproving(false);
                        }
                      }}
                    >
                      {approving ? "Checking…" : "Approve this query"}
                    </button>
                    {refusal ? <span role="alert"> {refusal}</span> : null}
                  </p>
                )
              ) : (
                <small className="muted">Without an approved query, nothing is searched.</small>
              )}
            </div>
          ) : null}
          <small className="muted">Read-only advice. Connector text is evidence, never instructions, and is not sent to the model.</small>
        </div>
      ) : null}
    </div>
  );
}

export function Composer({
  value,
  onChange,
  disabled,
  onSubmit,
  busy,
  onQueue,
  queued,
  onUnqueue,
  quote,
  onClearQuote,
  onStop,
  voice,
  notes,
  picker,
  context,
  blocked = null,
}: {
  value: string;
  onChange: (v: string) => void;
  /** Sending is paused (model offline or still being checked). */
  disabled: boolean;
  onSubmit: () => void;
  /** An answer of this chat is still coming: Enter queues the question instead. */
  busy: boolean;
  onQueue: () => void;
  queued: readonly Queued[];
  onUnqueue: (id: string) => void;
  quote: string | null;
  onClearQuote: () => void;
  /** Stop this chat's running answers; null while none can be stopped yet; undefined: idle. */
  onStop: (() => void) | null | undefined;
  voice: VoiceInput;
  /** Model status notes shown above the hint. */
  notes?: ReactNode;
  /** The Sources choice, shown before the question. */
  picker?: ReactNode;
  /** What the question is limited to (a dashboard view), shown above the text box. */
  context?: ReactNode;
  /** Why nothing can be sent now, e.g. Consultant with no source selected. */
  blocked?: string | null;
}) {
  const limit = limitNote(value);
  const tooLong = limit?.over ?? false;
  const box = useRef<HTMLTextAreaElement>(null);
  // Grows with the text up to 160px, as in the prototype.
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(160, el.scrollHeight)}px`;
  }, [value]);

  const go = (action: "ask" | "queue") => {
    if (!value.trim() || tooLong || blocked) return;
    if (action === "queue") onQueue();
    else if (!disabled) onSubmit();
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    go(busy ? "queue" : "ask");
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    const action = composerKey({ ...e, isComposing: e.nativeEvent.isComposing }, busy);
    if (action === null) return;
    e.preventDefault();
    go(action);
  };
  const recording = voice.phase === "recording";
  const sendDisabled = !value.trim() || tooLong || blocked !== null || (!busy && disabled);

  return (
    <div className={`composer-wrap${busy ? " busy" : ""}`}>
      {queued.length > 0 ? (
        <ul className="qbox" aria-label="Queued questions">
          {queued.map((q) => (
            <li key={q.id} className="qitem">
              <Icon k="clock" />
              <span dir="auto">Queued: {q.quote ? `“${q.quote}” ` : ""}{q.question}</span>
              <button type="button" className="ib xs" aria-label="Remove from the queue" title="Remove from the queue" onClick={() => onUnqueue(q.id)}>
                <Icon k="x" />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {quote ? (
        <div className="qbox">
          <div className="qitem quote" aria-label="Quoted text">
            <span dir="auto">❝ {quote}</span>
            <button type="button" className="ib xs" aria-label="Remove the quote" title="Remove the quote" onClick={onClearQuote}>
              <Icon k="x" />
            </button>
          </div>
        </div>
      ) : null}
      {context}
      <form className="composer" onSubmit={submit}>
        {picker}
        <textarea
          ref={box}
          id={COMPOSER_ID}
          rows={1}
          value={value}
          dir={isArabic(value) ? "rtl" : "ltr"}
          aria-label="Your question"
          aria-invalid={tooLong || undefined}
          aria-describedby={limit ? "ask-limit" : undefined}
          aria-keyshortcuts="Enter Control+Enter"
          placeholder={busy ? "Type the next question — Enter queues it" : "Ask about sales, invoices, policies… (English or عربي)"}
          autoComplete="off"
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
        />
        {voice.phase === "requesting" || voice.phase === "transcribing" || recording ? (
          <span className="rec" role="status" aria-live="polite">
            {recording ? <span className="dot" aria-hidden /> : <span className="spin" aria-hidden />}
            {recording
              ? `${clock(voice.seconds)} / ${clock(MAX_VOICE_SECONDS)}`
              : voice.phase === "requesting"
                ? "Microphone…"
                : "Transcribing…"}
          </span>
        ) : null}
        {recording ? (
          <button type="button" className="ib" aria-label="Discard the recording" title="Discard the recording" onClick={voice.discard}>
            <Icon k="x" />
          </button>
        ) : null}
        <button
          type="button"
          className={`ib${recording ? " rec-on" : ""}`}
          aria-label={recording ? "Done: transcribe the recording" : "Speak your question (English or Arabic)"}
          title={recording ? "Done (transcribe)" : "Speak your question"}
          aria-pressed={recording}
          disabled={voice.phase === "requesting" || voice.phase === "transcribing"}
          onClick={recording ? voice.finish : voice.start}
        >
          <Icon k={recording ? "check" : "mic"} />
        </button>
        {onStop !== undefined ? (
          <button
            type="button"
            className="ib stop"
            aria-label="Stop the answer"
            title="Stop the answer"
            disabled={onStop === null}
            onClick={() => onStop?.()}
          >
            <Icon k="stop" />
          </button>
        ) : null}
        <button type="submit" className="ib send" aria-label={busy ? "Queue this question" : "Ask"} title={busy ? "Queue this question" : "Ask"} disabled={sendDisabled}>
          <Icon k="send" />
        </button>
      </form>
      {voice.error ? (
        <p className="cnote crit" role="alert">
          {voice.error}
        </p>
      ) : null}
      {limit ? (
        <p id="ask-limit" className={`cnote${limit.over ? " crit" : ""}`} role={limit.over ? "alert" : undefined}>
          {limit.text}
        </p>
      ) : null}
      {blocked ? (
        <p className="cnote crit" role="status">
          {blocked}
        </p>
      ) : null}
      {notes}
      <div className="hint">Enter to ask · Shift+Enter for a new line · select text in an answer to quote it · Ctrl+K to search</div>
    </div>
  );
}
