/**
 * One question and its answer card (prototype .q + .ans): handler and check chips, the
 * steps the server reported, the cited sentences or the verified report table, the server's
 * chart, the verification line and the actions (Copy, Quote, Make PDF, Send email, Ask
 * again). Everything shown comes from the run's own events; nothing is predefined.
 */
import { useEffect, useState } from "react";
import { actions, type Provider, type Recipient } from "../actions";
import { ApiError, busyText, modelFailureText } from "../api";
import type { Turn } from "../chatState";
import {
  formatClockTime,
  formatCompletedDuration,
  formatFullDateTime,
  formatLiveElapsed,
} from "../chatTime";
import { copyWhole } from "../clipboard";
import { gmailRecipientBlocked, prepareEmailDraft, recipientChoice } from "../emailDraft";
import { viewText } from "../dashboard";
import type { GmailStatus } from "../google";
import { fetchRunFigure, fetchRunPdf, type RunFigure, type RunPdf } from "../reports";
import { citationKind, citationNumber, HANDLER_LABELS, quotedPassages, runKind, type RunView } from "../runView";
import { suggestTask } from "../scheduledTasks";
import type { TaskFields } from "../actions";
import { checkLink } from "../evidenceLink";
import { answerChecks, isChecked, verificationText } from "../verification";
import { citationMeta, citationName } from "./citations";
import { isArabic } from "./text";
import { Icon, Modal } from "./ui";
import { PROGRESS_AR } from "../consultant";
import { DocsComparison } from "./DocsComparison";
import { DecisionBrief } from "./DecisionBrief";

/** The answer as plain text (Copy): the sentences, or the report title and its table. */
function answerText(view: RunView): string {
  const arabic = view.sentences.length > 0 && view.sentences.every((s) => s.arabic);
  const lines: string[] = [];
  if (view.done?.abstention) lines.push(view.done.abstention.message);
  if (view.arabicSummary) lines.push(view.arabicSummary);
  if (view.table) {
    lines.push(view.title ?? "Verified result");
    const head = ["Figure", ...view.table.rows.map((_, i) => view.table?.row_labels?.[i] ?? "Value")];
    lines.push(head.join("\t"));
    for (const column of view.table.columns) {
      const cells = view.table.rows.map((row) => row.find((c) => c.column === column.key)?.display ?? "");
      lines.push([column.label, ...cells].join("\t"));
    }
  }
  for (const s of view.sentences) lines.push(arabic && s.arabic ? s.arabic : s.text);
  return lines.join("\n");
}

function firstSentence(text: string): string {
  return text.split(/(?<=[.!؟?])\s/)[0] ?? text;
}

/** Isolated 1s live elapsed timer so only this tiny span re-renders while streaming. */
function LiveElapsed({ startedAtMs, ar }: { startedAtMs: number; ar: boolean }) {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    setNow(performance.now());
    const id = window.setInterval(() => setNow(performance.now()), 1000);
    return () => window.clearInterval(id);
  }, [startedAtMs]);
  return <span className="live-elapsed">· {formatLiveElapsed(now - startedAtMs, ar)}</span>;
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
    <figure className="block report-figure" dir="ltr">
      {/* The server's caption (figure number, chart notes) stays available to screen readers. */}
      <img src={figure.image} alt={`Chart. ${figure.caption}`} />
    </figure>
  );
}

/** "Make PDF": the server makes the report's PDF; it is previewed here and can be saved. */
function PdfModal({ token, runId, title, onClose }: { token: string; runId: string; title: string; onClose: () => void }) {
  const [pdf, setPdf] = useState<(RunPdf & { url: string }) | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => () => void (pdf && URL.revokeObjectURL(pdf.url)), [pdf]);
  const make = async () => {
    setBusy(true);
    setError(null);
    try {
      const made = await fetchRunPdf(token, runId);
      setPdf({ ...made, url: URL.createObjectURL(made.blob) });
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
  useEffect(() => {
    void make();
    // Made once when the box opens; Remake asks again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const download = () => {
    if (!pdf) return;
    const link = document.createElement("a");
    link.href = pdf.url;
    link.download = pdf.filename;
    link.click();
  };
  return (
    <Modal label={`PDF of ${title}`} onClose={onClose} wide>
      <h2>Make PDF</h2>
      <p className="muted mlead">
        Made by the server from the verified report; nothing is stored or sent. {pdf ? `${pdf.filename} · ${Math.max(1, Math.round(pdf.blob.size / 1024))} KB` : null}
      </p>
      {pdf ? (
        <iframe className="pdfframe" title={`PDF preview: ${pdf.filename}`} src={`${pdf.url}#view=FitH`} />
      ) : !error ? (
        <div className="pdfframe loading" role="status">
          <span className="spin" aria-hidden /> Making the PDF…
        </div>
      ) : null}
      {error ? (
        <p className="alert" role="alert">
          {error}
        </p>
      ) : null}
      <div className="mfoot">
        <button type="button" className="btn" onClick={onClose}>
          Close
        </button>
        <button type="button" className="btn" disabled={busy} onClick={() => void make()}>
          <Icon k="redo" /> {busy ? "Making…" : "Remake"}
        </button>
        <button type="button" className="btn p" disabled={!pdf} onClick={download}>
          <Icon k="pdf" /> Save as PDF
        </button>
      </div>
    </Modal>
  );
}

/**
 * "Send email": a draft for this exact report (its own run id), with an optional subject and
 * note. Nothing is sent here: the draft waits in Approvals as Pending approval, where the
 * employee approves that version and presses Send now.
 */
function EmailModal({
  token,
  runId,
  title,
  onPrepared,
  onClose,
  gmail,
  driveAnswer = false,
}: {
  token: string;
  runId: string;
  title: string;
  onPrepared: (draftId: string) => void;
  onClose: () => void;
  /** The tenant's Gmail, when this person may send with it (ADR 0604). */
  gmail: GmailStatus | null;
  /** A cited Drive answer: the message is the answer and its sources, no PDF. */
  driveAnswer?: boolean;
}) {
  const [recipients, setRecipients] = useState<Recipient[] | null>(null);
  const gmailUsable = Boolean(gmail?.can_send);
  const provider: Provider = gmailUsable ? "gmail" : "draft";
  const [to, setTo] = useState("");
  const [subject, setSubject] = useState(title);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    actions.recipients(token, runId).then((list) => {
      setRecipients(list);
      // Start with the sender's manager when they may receive this content.
      const manager = list.find((r) => r.is_my_manager && r.can_receive !== false);
      if (manager) setTo((current) => current || manager.user_id);
    }, (err: unknown) =>
      setError(err instanceof ApiError ? err.message : "Could not load recipients."),
    );
  }, [token, runId]);
  const prepare = async () => {
    setBusy(true);
    setError(null);
    try {
      let draft = await prepareEmailDraft(token, runId, to, provider);
      const wantSubject = subject.trim() && subject.trim() !== draft.subject ? subject.trim() : null;
      if ((wantSubject || note.trim()) && !draft.content_withheld && draft.body !== null) {
        try {
          draft = await actions.edit(
            token,
            draft,
            to,
            wantSubject ?? draft.subject ?? title,
            note.trim() ? `${note.trim()}\n\n${draft.body}` : draft.body,
          );
        } catch {
          onPrepared(draft.action_id);
          setError("The draft was made, but your subject or note could not be added. Edit it in Approvals.");
          return;
        }
      }
      onPrepared(draft.action_id);
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not prepare the draft.");
    } finally {
      setBusy(false);
    }
  };
  if (gmail?.personal && !gmailUsable) {
    return (
      <Modal label="Connect Gmail" onClose={onClose}>
        <h2>Connect Gmail</h2>
        <p>{!gmail.connector_enabled || !gmail.live_send_enabled
          ? "Gmail sending is turned off for this workspace."
          : "Open New Chat and connect Gmail with the Google account you used to sign in."}</p>
        <button className="btn" onClick={onClose}>Close</button>
      </Modal>
    );
  }
  return (
    <Modal label={`Email ${title}`} onClose={onClose}>
      <h2>{driveAnswer ? "Prepare email" : "Send email"}</h2>
      <p className="muted">
        This saves a draft in <b>Approvals</b>. Nothing is sent here.
      </p>
      <p>{gmailUsable ? `From ${gmail?.sender} via Gmail` : "Review only. Connect Gmail to send a new draft."}</p>
      <label className="l" htmlFor="mail-to">
        To
      </label>
      <select
        id="mail-to"
        className="f"
        value={to}
        disabled={!recipients}
        onChange={(e) => {
          setTo(e.target.value);
          setError(null);
        }}
      >
        <option value="">{recipients ? "Choose a recipient…" : "Loading…"}</option>
        {(recipients ?? []).map((r) => {
          const choice = recipientChoice(r, driveAnswer ? "sources" : "report");
          const offList = provider === "gmail" && gmailRecipientBlocked(r.email, gmail?.allowed_recipients ?? []);
          const label = r.is_my_manager ? choice.label.replace(` (${r.email})`, ` (${r.email}) · your manager`) : choice.label;
          return (
            <option key={r.user_id} value={r.user_id} disabled={choice.disabled || offList}>
              {label}
              {offList && !choice.disabled ? " — not on the Gmail recipient list" : ""}
            </option>
          );
        })}
      </select>
      <label className="l" htmlFor="mail-subject">
        Subject
      </label>
      <input id="mail-subject" className="f" value={subject} maxLength={200} onChange={(e) => setSubject(e.target.value)} />
      <label className="l" htmlFor="mail-note">
        Note (optional)
      </label>
      <textarea id="mail-note" className="f" rows={3} value={note} placeholder={driveAnswer ? "Hi, here is the answer with its sources." : "Hi, the figures you asked for are attached."} onChange={(e) => setNote(e.target.value)} />
      <p className="muted small">
        {driveAnswer
          ? "The message is the cited answer with each source PDF and page. No file is attached."
          : "Attached: the verified report as a PDF, with its table and sources."}
      </p>
      {error ? (
        <p className="alert" role="alert">
          {error}
        </p>
      ) : null}
      <div className="mfoot">
        <button type="button" className="btn" onClick={onClose}>
          Cancel
        </button>
        <button type="button" className="btn p" disabled={!to || busy} onClick={() => void prepare()}>
          <Icon k="mail" /> {busy ? "Creating…" : "Create draft"}
        </button>
      </div>
    </Modal>
  );
}

export function Answer({
  turn,
  focused,
  onCite,
  onCancel,
  canEmail,
  token,
  onDraftPrepared,
  onQuote,
  onRetry,
  onCopied,
  onSchedule,
  gmail = null,
  onRecalculate,
}: {
  turn: Turn;
  focused: string | null;
  onCite: (citationId: string) => void;
  onCancel: () => void;
  canEmail: boolean;
  token: string;
  onDraftPrepared: (draftId: string) => void;
  onQuote: (text: string) => void;
  onRetry: () => void;
  onCopied: (ok: boolean) => void;
  onSchedule: (fields: TaskFields) => void;
  gmail?: GmailStatus | null;
  /** PR 1: re-run this decision brief with changed assumptions (a new turn). */
  onRecalculate?: (changes: { id: string; value: string }[]) => Promise<string | null>;
}) {
  const [modal, setModal] = useState<"pdf" | "mail" | null>(null);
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
  const calculated = ["calculated", "numbers_checked"].includes(String(view.done?.verification?.narrative));
  const arabic = view.sentences.length > 0 && view.sentences.every((s) => s.arabic);
  const ar = isArabic(turn.question) || navigator.language.startsWith("ar");
  const locale = ar ? "ar" : undefined;
  const askedInArabic = view.steps.some((s) => s.step === "translation");
  const finished = kind !== "running";
  const live = turn.running && !view.done;
  const handler = view.handler ?? view.done?.handler ?? null;
  const handlerLabel = view.handlerLabel ?? (handler ? HANDLER_LABELS[handler] : null) ?? null;
  const pills = finished ? answerChecks(view) : [];
  const stopped = view.done?.outcome === "cancelled";
  const checked = finished && isChecked(view);
  const sourceCount = new Set(view.citations.map((c) => c.document_id ?? c.evidence_id ?? c.citation_id)).size;
  const published = view.done?.outcome === "published" && Boolean(view.runId);
  // ADR 0604: a fully cited Drive-only answer may be emailed (the server checks again
  // that every sentence is cited and every cited PDF is unchanged).
  const driveAnswer =
    view.sourceScope === "drive" && view.sentences.length > 0 && view.sentences.every((x) => (x.citations ?? []).length > 0);
  const title = view.title ?? (driveAnswer ? "Answer from company PDFs" : "Verified report");
  const plain = answerText(view);
  const rtl = arabic || (askedInArabic && kind !== "report" && isArabic(plain));
  // What the report's figures mean (date basis, statuses, tax, currency): under Details.
  const definition =
    kind === "report" && view.definition
      ? `Definition: ${String(view.definition.date_basis ?? "order_date") === "invoice_issue_date" ? "invoice issue date" : "order date"} basis; included statuses ${(view.definition.included_statuses as string[]).join(", ")} (excluded ${(view.definition.excluded_statuses as string[]).join(", ") || "none"}); ${String(view.definition.tax_treatment)}; currency ${String(view.definition.currency)}.`
      : null;

  const steps = (
    <div className="steps" aria-live="polite">
      {view.steps.filter((s) => !(live && s.step === "model_wait" && s.state === "waiting")).map((s) => (
        <div key={s.step} className={["retrying", "waiting"].includes(s.state) ? "w" : "d"}>
          {["retrying", "waiting"].includes(s.state) ? "↻" : "✓"}{" "}
          <span>
            {s.step === "model_wait" ? busyText("waited", ar) : ar && PROGRESS_AR[s.label] ? PROGRESS_AR[s.label] : s.label}
            {s.state === "retrying" && s.attempt ? ` (repair ${s.attempt - 1} of ${(s.maxAttempts ?? 3) - 1})` : ""}
          </span>
        </div>
      ))}
      {live ? (
        <div className="now">
          <span className="dot" />
          <span>
            {view.reconnecting ? (ar ? "جارٍ إعادة الاتصال…" : "Reconnecting…")
              : turn.reopening ? (ar ? "جارٍ التحقق من صلاحياتك…" : "Re-checking your access…")
              : view.waiting ? busyText("waiting", ar)
              : ar ? "جارٍ التفكير" : "Thinking"}
            {!turn.reopening && turn.startedAtMs != null ? (
              <>
                {" "}
                <LiveElapsed startedAtMs={turn.startedAtMs} ar={ar} />
              </>
            ) : null}
          </span>
          {(view.runId || view.requestId) && !turn.reopening ? (
            <button type="button" className="linkish" onClick={onCancel}>
              {ar ? "إلغاء" : "Cancel"}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );

  const questionTime = formatClockTime(turn.createdAt, locale);
  const questionFullTime = formatFullDateTime(turn.createdAt, locale);
  const answerTime = formatClockTime(turn.finishedAt, locale);
  const answerFullTime = formatFullDateTime(turn.finishedAt, locale);
  const answerDuration = formatCompletedDuration(turn.durationMs, ar);
  const answerMeta =
    finished && (answerTime || answerDuration) ? (
      <span className="ans-meta" dir={ar ? "rtl" : "ltr"}>
        {answerTime ? (
          <time dateTime={turn.finishedAt ?? undefined} title={answerFullTime ?? undefined}>
            {answerTime}
          </time>
        ) : null}
        {answerTime && answerDuration ? <span aria-hidden>·</span> : null}
        {answerDuration ? <span>{ar ? "استغرق" : "Took"} {answerDuration}</span> : null}
      </span>
    ) : null;

  const question = (
    <div className="q" data-turn-id={turn.id} dir={isArabic(turn.question) ? "rtl" : "ltr"}>
      {turn.quote ? (
        <div className="qq" dir="auto">
          ❝ {turn.quote}
        </div>
      ) : turn.quoteHidden ? (
        <div className="qq">❝ Quoted text hidden: you no longer have access to the answer it came from.</div>
      ) : null}
      <div className="q-body">{turn.question}</div>
      {questionTime ? (
        <time
          className="msg-time"
          dir="ltr"
          dateTime={turn.createdAt ?? undefined}
          title={questionFullTime ?? undefined}
        >
          {questionTime}
        </time>
      ) : null}
    </div>
  );

  const modelBusy = view.error?.code === "model_busy";
  if (kind === "error" && !stopped) {
    return (
      <>
        {question}
        <div className="ans err">
          <div className="hd">
            {handlerLabel ? <span className="chip acc">{handlerLabel}</span> : null}
            <span className="chip crit">
              {saved && view.error?.code === "access_revoked" ? "Hidden" : modelBusy ? busyText("chip", ar) : view.error?.code?.startsWith("model") ? "Model unavailable" : "Didn't finish"}
            </span>
            {answerMeta}
          </div>
          {view.steps.length ? (
            <details className="stp">
              <summary>{view.steps.length} steps before it stopped</summary>
              {steps}
            </details>
          ) : null}
          <p className="txt" role="alert" dir={modelBusy ? "auto" : undefined}>
            {saved && view.error?.code === "access_revoked"
              ? "You no longer have access to this answer, so it is hidden."
              : modelBusy ? busyText("failed", ar)
              : (failure ?? view.error?.message ?? "The request did not complete.")}
            {modelFailureText(view.error?.detail) ? ` Reason: ${modelFailureText(view.error?.detail)}.` : ""}
            {view.error?.code ? <span className="muted small"> ({view.error.code}{view.error.detail ? ` · ${view.error.detail}` : ""})</span> : null}
          </p>
          <p className="muted small" dir="auto">{busyText("kept", modelBusy && ar)}</p>
          <div className="acts" dir="ltr">
            <button type="button" onClick={onRetry}>
              <Icon k="redo" /> Try again
            </button>
          </div>
        </div>
      </>
    );
  }

  const fields = canEmail && finished ? suggestTask(turn.question) : null;

  return (
    <>
      {question}
      <div className="ans" dir={rtl ? "rtl" : "ltr"}>
        <div className="hd">
          {handlerLabel ? (
            <span className="chip acc" title="Which part of the assistant answered">
              {handlerLabel}
            </span>
          ) : null}
          {view.dashboard ? (
            <span className="chip" dir="ltr" title={`Limited to this dashboard view · ${view.dashboard.source}`}>
              {viewText(view.dashboard)}
            </span>
          ) : null}
          {checked ? <span className="chip ok">✓ {arabic ? "تم التحقق" : "Checked"}</span> : null}
          {kind === "refusal" ? <span className="chip warn">{view.dashboard && view.done?.abstention?.code === "unsupported_request" ? "outside this view" : "limited by your access"}</span> : null}
          {stopped ? <span className="chip warn">{ar ? "تم الإيقاف" : "Stopped"}</span> : null}
          {pills
            .filter((p) => p.warn && p.text !== "No sources used")
            .map((p) => (
              <span key={p.text} className="chip warn">
                {p.text}
              </span>
            ))}
          {sourceCount && finished ? (
            <button type="button" className="chip" onClick={() => view.citations[0] && onCite(view.citations[0].citation_id)}>
              {sourceCount} source{sourceCount > 1 ? "s" : ""}
            </button>
          ) : null}
          {answerMeta}
        </div>
        {live ? steps : null}

        <div className={`txt${live && (view.sentences.length || view.table) ? " cursor" : ""}`}>
          {kind === "clarify" && view.done?.abstention ? <p dir="auto">{view.done.abstention.message}</p> : null}
          {kind === "refusal" && view.done?.abstention ? <p className="refuse" dir="auto">{view.done.abstention.message}</p> : null}
          {kind === "empty" ? <p className="muted">The run ended without an answer ({view.done?.outcome}).</p> : null}
          {view.table ? (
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
            </>
          ) : null}
          {(kind === "answer" || (live && !view.table)) && arabic ? (
            <>
              {view.sentences.map((s, i) => (
                <p key={i} dir="rtl" lang="ar">
                  {s.arabic} {s.citations.map(cite)}
                </p>
              ))}
              <p className="muted small" dir="rtl" lang="ar">
                ترجمة آلية. المرجع هو النص الإنجليزي الأصلي أدناه.
              </p>
            </>
          ) : kind === "answer" || (live && !view.table) ? (
            sentences
          ) : null}
          {kind === "answer" && askedInArabic && !arabic ? (
            <p className="muted small" dir="rtl" lang="ar">
              هذه الإجابة متاحة بالإنجليزية فقط.
            </p>
          ) : null}
        </div>

        {kind === "brief" && view.brief ? (
          <div className="block">
            <DecisionBrief
              brief={view.brief}
              originalQuestion={isArabic(turn.question) ? turn.question : undefined}
              cite={cite}
              ar={ar || Boolean(view.brief.arabic)}
              onRecalculate={published && view.brief.assumptions.length ? onRecalculate : undefined}
              openEvidence={published ? (id, provider) => checkLink(token, id, provider) : undefined}
            />
            {published && view.runId && <DocsComparison key={view.runId} token={token} runId={view.runId} />}
          </div>
        ) : null}
        {view.table ? (
          <div className="block tw" dir="ltr">
            <table>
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
        ) : null}
        {kind === "report" && published && view.runId ? <ReportFigure token={token} runId={view.runId} /> : null}
        {kind === "report" && !calculated ? <div className="txt block">{sentences}</div> : null}
        {kind === "answer" && arabic
          ? quotedPassages(view).map((c) => (
              <figure key={c.citation_id} className="original-quote block" dir="ltr">
                <blockquote dir="auto">{c.quote}</blockquote>
                <figcaption>
                  {cite(c.citation_id)}{" "}
                  <button type="button" className="linkish" onClick={() => onCite(c.citation_id)}>
                    {citationName(c)}
                  </button>{" "}
                  · {citationMeta(c)}
                </figcaption>
              </figure>
            ))
          : null}

        {finished && verification?.tone === "warn" && (kind === "report" || kind === "answer") ? (
          <p className="check warn" role="note" dir="ltr">
            ! {verification.text}
          </p>
        ) : null}

        {finished && (view.steps.length || verification || definition) ? (
          <details className="stp details" dir="ltr">
            <summary>Details</summary>
            {definition ? <p className="muted small">{definition}</p> : null}
            {verification?.tone === "ok" || pills.some((p) => !p.warn) ? (
              <p className="muted small">
                {[...pills.filter((p) => !p.warn).map((p) => p.text), verification?.tone === "ok" ? verification.text : null]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            ) : null}
            {view.steps.length ? steps : null}
          </details>
        ) : null}

        {finished ? (
          <div className="acts" dir="ltr">
            {plain ? (
              <button
                type="button"
                onClick={() => {
                  void copyWhole(plain).then(onCopied);
                }}
              >
                <Icon k="copy" /> Copy
              </button>
            ) : null}
            {plain ? (
              <button type="button" onClick={() => onQuote(firstSentence(plain))}>
                <Icon k="quote" /> Quote
              </button>
            ) : null}
            {kind === "report" && published ? (
              <button type="button" onClick={() => setModal("pdf")}>
                <Icon k="pdf" /> Make PDF
              </button>
            ) : null}
            {kind === "report" && published && canEmail ? (
              <button type="button" onClick={() => setModal("mail")}>
                <Icon k="mail" /> Send email
              </button>
            ) : null}
            {kind === "answer" && published && canEmail && driveAnswer ? (
              <button type="button" onClick={() => setModal("mail")}>
                <Icon k="mail" /> Prepare email
              </button>
            ) : null}
            <button type="button" onClick={onRetry}>
              <Icon k="redo" /> Ask again
            </button>
          </div>
        ) : null}
        {fields ? (
          <div className="task-hint" role="note" dir="ltr">
            <Icon k="clock" />
            <span>This sounds like something to repeat. The assistant can do it on a schedule.</span>
            <button type="button" className="btn sm" onClick={() => onSchedule(fields)}>
              Set up a scheduled task
            </button>
          </div>
        ) : null}
      </div>
      {modal === "pdf" && view.runId ? <PdfModal token={token} runId={view.runId} title={title} onClose={() => setModal(null)} /> : null}
      {modal === "mail" && view.runId ? (
        <EmailModal
          token={token}
          runId={view.runId}
          title={title}
          onPrepared={onDraftPrepared}
          onClose={() => setModal(null)}
          gmail={gmail}
          driveAnswer={driveAnswer}
        />
      ) : null}
    </>
  );
}
