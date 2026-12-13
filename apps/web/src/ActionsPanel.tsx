import { Alert, Button, Card, Field, StatusPill, type StatusTone } from "@eaios/ui";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  actions,
  fetchAttachment,
  statusText,
  type Approval,
  type Draft,
  type Recipient,
} from "./actions";
import { ApiError } from "./api";
import { draftStatusLabel } from "./emailDraft";
import { Icon } from "./shell/ui";

function tone(status: string): StatusTone {
  if (status === "delivered") return "ok";
  if (["blocked", "failed", "cancelled"].includes(status)) return "error";
  if (["draft", "uncertain", "approved", "queued", "sending"].includes(status)) return "warn";
  return "unknown";
}

function message(err: unknown): string {
  if (err instanceof ApiError) return err.status === 401 ? "Your session has ended. Sign in again." : err.message;
  return "Could not reach the API.";
}

export function RecipientSelect({
  id,
  recipients,
  value,
  onChange,
}: {
  id: string;
  recipients: Recipient[];
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <div>
      <label htmlFor={id} className="l">
        Recipient (people in your organization only)
      </label>
      <select
        id={id}
        className="f"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">Choose a recipient…</option>
        {recipients.map((r) => (
          <option key={r.user_id} value={r.user_id}>
            {r.display_name} ({r.email})
          </option>
        ))}
      </select>
    </div>
  );
}

function fileSize(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/**
 * The PDF the email will carry. It opens here from bytes fetched with the session, so the
 * employee reviews the exact file before approving; the received bytes are hashed and
 * compared with the digest the approval binds.
 */
export function AttachmentReview({ token, draft }: { token: string; draft: Draft }) {
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [check, setCheck] = useState<boolean | null>(null);
  useEffect(() => () => void (url && URL.revokeObjectURL(url)), [url]);
  // A new version (or another draft) must be fetched again.
  useEffect(() => {
    setUrl(null);
    setCheck(null);
  }, [draft.action_id, draft.version]);

  if (!draft.has_attachment && draft.source_kind === "drive_answer") {
    return (
      <p className="text-xs text-muted-fg">
        No attachment: the message is the cited answer with each source PDF and page listed, exactly as shown. If a
        cited PDF changes in Drive, this draft can no longer be sent.
      </p>
    );
  }
  if (!draft.has_attachment) {
    return (
      <p className="text-xs text-muted-fg">
        No PDF attachment: this draft was prepared before report PDFs were added and is sent as plain text, exactly
        as shown. Prepare a new draft from the report to attach a PDF.
      </p>
    );
  }
  const file = draft.attachment;
  if (!file) return null; // content withheld

  const load = async (show: (blob: Blob) => void) => {
    setBusy(true);
    setError(null);
    try {
      const fetched = await fetchAttachment(token, draft);
      setCheck(fetched.matches);
      if (fetched.matches === false) {
        setError("The PDF received does not match this draft version. Do not approve it; reload the draft.");
        return;
      }
      show(fetched.blob);
    } catch (err) {
      setError(
        err instanceof ApiError && (err.status === 404 || err.status === 422)
          ? err.message || "This attachment is not available to you (your access may have changed)."
          : "Could not load the PDF attachment.",
      );
    } finally {
      setBusy(false);
    }
  };
  const download = (blob: Blob) => {
    const href = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = href;
    link.download = file.filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 60_000);
  };

  return (
    <div className="attach" data-attachment={file.sha256}>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Icon k="pdf" />
        <span className="font-medium break-all">{file.filename}</span>
        <span className="text-muted-fg">
          PDF · {fileSize(file.size_bytes)}
        </span>
      </div>
      <p className="text-xs text-muted-fg break-all">
        SHA-256 {file.sha256}
        {check === true ? " · matches the file you opened" : ""}
      </p>
      <p className="text-xs text-muted-fg">
        Approving this version approves this exact PDF. Editing the message keeps the same PDF.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button
          variant="secondary"
          disabled={busy}
          aria-expanded={url !== null}
          onClick={() => (url ? setUrl(null) : void load((blob) => setUrl(URL.createObjectURL(blob))))}
        >
          {url ? "Hide PDF" : "Open PDF"}
        </Button>
        <Button variant="secondary" disabled={busy} onClick={() => void load(download)}>
          Download PDF
        </Button>
      </div>
      {error ? <Alert>{error}</Alert> : null}
      {url ? (
        <iframe className="h-[32rem] w-full rounded-md border border-border" title={`Attachment: ${file.filename}`} src={`${url}#view=FitH`} />
      ) : null}
    </div>
  );
}

function DraftEditor({
  token,
  draft,
  recipients,
  onChanged,
}: {
  token: string;
  draft: Draft;
  recipients: Recipient[];
  onChanged: (d: Draft) => void;
}) {
  const [subject, setSubject] = useState(draft.subject ?? "");
  const [body, setBody] = useState(draft.body ?? "");
  const [to, setTo] = useState(draft.recipient.user_id);
  const [approval, setApproval] = useState<Approval | null>(null); // memory only
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [expiredNotice, setExpiredNotice] = useState(false);

  useEffect(() => {
    setSubject(draft.subject ?? "");
    setBody(draft.body ?? "");
    setTo(draft.recipient.user_id);
  }, [draft]);

  // An approval is only usable for the exact version it names and until it expires.
  // When it lapses, drop it so "Approve this version" is offered again.
  useEffect(() => {
    if (!approval) return;
    if (approval.version !== draft.version || approval.draft_sha256 !== draft.draft_sha256) {
      setApproval(null);
      return;
    }
    const left = new Date(approval.expires_at).getTime() - Date.now();
    const timer = setTimeout(() => {
      setApproval(null);
      setExpiredNotice(true);
    }, Math.max(0, left));
    return () => clearTimeout(timer);
  }, [approval, draft.version, draft.draft_sha256]);

  const editable = ["draft", "approved"].includes(draft.status) && !draft.content_withheld;
  const dirty = subject !== (draft.subject ?? "") || body !== (draft.body ?? "") || to !== draft.recipient.user_id;

  const act = async (fn: () => Promise<Draft | null>) => {
    setBusy(true);
    setError(null);
    try {
      const next = await fn();
      if (next) onChanged(next);
    } catch (err) {
      setError(message(err));
      if (err instanceof ApiError && err.code === "approval_rejected") setApproval(null);
      try {
        onChanged(await actions.draft(token, draft.action_id));
      } catch {
        /* keep the current view */
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="draft-edit">
      <div className="flex flex-wrap items-center gap-2">
        <StatusPill tone={tone(draft.status)}>{draftStatusLabel(draft.status)}</StatusPill>
        <span className="text-xs text-muted-fg">
          Version {draft.version}
          {draft.edited ? " (edited)" : ""} · {draft.origin === "briefing" ? "scheduled briefing" : draft.source_kind === "drive_answer" ? "from a Drive answer" : "from a report"}
        </span>
      </div>
      <p className="text-sm">
        {draft.provider === "gmail" ? (
          <>
            <b>Gmail</b> · From {draft.sender ?? "the connected account"} · To {draft.recipient.email}
            <br />
          </>
        ) : null}
        {statusText(draft)}
      </p>
      {draft.status_reason ? <p className="text-xs text-muted-fg">Reason: {draft.status_reason}</p> : null}
      {draft.content_withheld ? (
        <Alert>You no longer have access to the source report, so this draft's content is hidden.</Alert>
      ) : (
        <>
          <RecipientSelect id={`to-${draft.action_id}`} recipients={recipients} value={to} onChange={setTo} />
          <Field
            id={`subject-${draft.action_id}`}
            label="Subject"
            value={subject}
            maxLength={200}
            disabled={!editable}
            onChange={(e) => setSubject(e.target.value.replace(/[\r\n]/g, " "))}
          />
          <div>
            <label htmlFor={`body-${draft.action_id}`} className="l">
              Message
            </label>
            <textarea
              id={`body-${draft.action_id}`}
              className="f body"
              value={body}
              disabled={!editable}
              onChange={(e) => setBody(e.target.value)}
            />
          </div>
          <AttachmentReview token={token} draft={draft} />
        </>
      )}
      {draft.delivery ? (
        <p className="text-xs text-muted-fg break-all">
          Delivery {draft.delivery.status} · attempts {draft.delivery.attempts} · Message-ID {draft.delivery.message_id}
          {draft.delivery.provider === "gmail" && draft.delivery.provider_message_id
            ? ` · Gmail id ${draft.delivery.provider_message_id}`
            : ""}
        </p>
      ) : null}
      {error ? <Alert>{error}</Alert> : null}
      <div className="flex flex-wrap gap-2">
        {editable && dirty ? (
          <Button disabled={busy || !to || !subject || !body} onClick={() => void act(() => actions.edit(token, draft, to, subject, body))}>
            Save as new version
          </Button>
        ) : null}
        {editable && !dirty && !approval ? (
          <Button
            disabled={busy}
            onClick={() =>
              void act(async () => {
                const a = await actions.approve(token, draft);
                setExpiredNotice(false);
                setApproval(a);
                return actions.draft(token, draft.action_id);
              })
            }
          >
            Approve this version
          </Button>
        ) : null}
        {editable && !dirty && approval ? (
          <Button
            disabled={busy}
            onClick={() =>
              void act(async () => {
                const sent = await actions.send(token, draft, approval);
                setApproval(null); // consumed: one send per approval
                return sent;
              })
            }
          >
            Send now
          </Button>
        ) : null}
        {["draft", "approved", "queued"].includes(draft.status) ? (
          <Button variant="secondary" disabled={busy} onClick={() => void act(() => actions.cancel(token, draft))}>
            Cancel
          </Button>
        ) : null}
      </div>
      {expiredNotice && !approval ? (
        <p className="text-xs text-muted-fg" role="status">
          Your approval expired before sending. Review the draft and approve this version again.
        </p>
      ) : null}
      {approval && editable ? (
        <p className="text-xs text-muted-fg">
          You approved version {approval.version}. The approval expires at{" "}
          {new Date(approval.expires_at).toLocaleTimeString()} and any edit cancels it.
        </p>
      ) : null}
    </div>
  );
}

/**
 * Approvals: the employee's email drafts (from the chat and from scheduled tasks). Drafts are prepared from
 * a verified report in the chat ("Send email"); `focusDraftId` opens the one just prepared.
 */
export function ActionsPanel({ token, focusDraftId }: { token: string; focusDraftId: string | null }) {
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [open, setOpen] = useState<string | null>(focusDraftId);
  const focused = useRef<HTMLLIElement | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [r, d] = await Promise.all([actions.recipients(token), actions.drafts(token)]);
      setRecipients(r);
      setDrafts(d);
    } catch (err) {
      setError(message(err));
    }
  }, [token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // A draft just prepared from the chat: reload the list, open it and bring it into view.
  useEffect(() => {
    if (!focusDraftId) return;
    setOpen(focusDraftId);
    void refresh();
  }, [focusDraftId, refresh]);
  useEffect(() => {
    if (focusDraftId && drafts.some((d) => d.action_id === focusDraftId)) {
      focused.current?.scrollIntoView({ block: "nearest" });
    }
  }, [focusDraftId, drafts]);

  // Delivery runs in the background; refresh while anything is in flight.
  useEffect(() => {
    if (!drafts.some((d) => ["queued", "sending", "uncertain"].includes(d.status))) return;
    const timer = setTimeout(() => void refresh(), 2000);
    return () => clearTimeout(timer);
  }, [drafts, refresh]);

  const replace = (d: Draft) => setDrafts((all) => all.map((x) => (x.action_id === d.action_id ? d : x)));

  return (
    <Card
      title={
        <>
          <Icon k="mail" /> Your drafts
          <span className="grow" />
          <Button variant="secondary" onClick={() => void refresh()}>
            Refresh
          </Button>
        </>
      }
    >
      {error ? <Alert>{error}</Alert> : null}
      {drafts.length === 0 ? (
        <p className="muted">
          No drafts yet. Ask something in the chat, then press <b>Send email</b> under the answer.
        </p>
      ) : null}
      <ul className="drafts">
        {drafts.map((d) => (
          <li
            key={d.action_id}
            ref={d.action_id === focusDraftId ? focused : undefined}
            className="draft"
            data-draft={d.action_id}
          >
            <div>
              <b>{d.subject ?? "(content hidden)"}</b> <StatusPill tone={tone(d.status)}>{draftStatusLabel(d.status)}</StatusPill>
              <div className="meta">
                to {d.recipient.display_name} · version {d.version}
                {d.edited ? " (edited)" : ""} · {d.origin === "briefing" ? "scheduled task" : d.source_kind === "drive_answer" ? "from a Drive answer" : "from a report"} ·{" "}
                {new Date(d.updated_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}
              </div>
            </div>
            <button
              type="button"
              className="btn sm"
              onClick={() => setOpen(open === d.action_id ? null : d.action_id)}
              aria-expanded={open === d.action_id}
              aria-label={`${open === d.action_id ? "Close" : "Review"} ${d.subject ?? "draft"}`}
            >
              {open === d.action_id ? "Close" : "Review"}
            </button>
            {open === d.action_id ? (
              <DraftEditor token={token} draft={d} recipients={recipients} onChanged={replace} />
            ) : null}
          </li>
        ))}
      </ul>

      <p className="muted note">
        Emails from your scheduled tasks that wait for your review appear in this list too. Development delivery goes
        to the local Mailpit inbox; a draft prepared for Gmail goes only through the connected Gmail account.
      </p>
    </Card>
  );
}
