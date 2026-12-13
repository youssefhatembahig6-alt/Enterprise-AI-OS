/**
 * The composer at the bottom of Ask (prototype .composer-wrap): queued questions, the quote,
 * then attach | question | microphone | stop | send, and the keyboard hint.
 *
 * Enter asks (or queues while an answer is coming), Shift+Enter adds a line. The whole draft
 * is kept (a paste is never cut); past the API's limit it says so and nothing is sent.
 */
import { useLayoutEffect, useRef, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { limitNote } from "../questionLimit";
import { composerKey, type Queued } from "../quoteQueue";
import type { VoiceInput } from "../useVoiceInput";
import { MAX_VOICE_SECONDS } from "../voice";
import { isArabic } from "./text";
import { Icon } from "./ui";

function clock(seconds: number): string {
  const s = Math.floor(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export const COMPOSER_ID = "ask";

export function Composer({
  value,
  onChange,
  disabled,
  onSubmit,
  onAttach,
  attachTitle,
  busy,
  onQueue,
  queued,
  onUnqueue,
  quote,
  onClearQuote,
  onStop,
  voice,
  notes,
}: {
  value: string;
  onChange: (v: string) => void;
  /** Sending is paused (model offline or still being checked). */
  disabled: boolean;
  onSubmit: () => void;
  onAttach: () => void;
  attachTitle: string;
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
    if (!value.trim() || tooLong) return;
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
  const sendDisabled = !value.trim() || tooLong || (!busy && disabled);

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
      <form className="composer" onSubmit={submit}>
        <button type="button" className="ib" aria-label={attachTitle} title={attachTitle} onClick={onAttach}>
          <Icon k="clip" />
        </button>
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
      {notes}
      <div className="hint">Enter to ask · Shift+Enter for a new line · select text in an answer to quote it · Ctrl+K to search</div>
    </div>
  );
}
