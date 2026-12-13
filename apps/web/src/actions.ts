/**
 * M6 actions API: email drafts from verified reports, approval, send, cancel and
 * scheduled tasks (ADR 0603). Approval tokens are kept in memory only.
 */

import { API_BASE_URL, ApiError, type ApiErrorBody, FETCH_CREDENTIALS } from "./api.js";
import { bearer } from "./sessionToken.js";

export interface Recipient {
  user_id: string;
  display_name: string;
  email: string;
  /** Asked with a report: whether this person may see it (null otherwise). */
  can_receive?: boolean | null;
  /** The signed-in employee's manager, as an administrator recorded it. */
  is_my_manager?: boolean;
}

export interface Delivery {
  execution_key: string;
  message_id: string;
  status: string;
  status_reason: string | null;
  attempts: number;
  smtp_accepted_at: string | null;
  confirmed_at: string | null;
  uncertain_since: string | null;
  mailpit_id: string | null;
  /** ADR 0604: "gmail" once queued for the tenant's Gmail; Mailpit otherwise. */
  provider?: "mailpit" | "gmail";
  provider_message_id?: string | null;
  provider_accepted_at?: string | null;
}

/** The PDF bound to a draft version: approving the version approves these exact bytes. */
export interface DraftAttachment {
  filename: string;
  content_type: string;
  sha256: string;
  size_bytes: number;
}

export interface Draft {
  action_id: string;
  status: string;
  status_reason: string | null;
  origin: "user" | "briefing";
  source_run_id: string;
  version: number;
  draft_sha256: string;
  recipient: Recipient;
  subject: string | null;
  body: string | null;
  content_withheld: boolean;
  has_attachment: boolean;
  attachment: DraftAttachment | null;
  edited: boolean;
  approval_expires_at: string | null;
  delivery: Delivery | null;
  created_at: string;
  updated_at: string;
  /** "report" (a verified report, PDF attached) or "drive_answer" (cited Drive PDFs). */
  source_kind?: "report" | "drive_answer";
  /** Bound into the draft: changing it needs a new draft. */
  provider?: "mailpit" | "gmail";
  /** The From address Gmail will use (Gmail drafts only). */
  sender?: string | null;
}

export type Provider = "mailpit" | "gmail";

export interface Approval {
  approval_token: string;
  action_id: string;
  version: number;
  draft_sha256: string;
  expires_at: string;
}

export interface Occurrence {
  occurrence_id: string;
  due_at: string;
  status: string;
  status_reason: string | null;
  run_id: string | null;
  action_id: string | null;
  /** A "Run now" run rather than a due one. */
  manual?: boolean;
  /** The email's own state (draft, queued, delivered, ...) when the run made one. */
  email_status?: string | null;
  finished_at?: string | null;
}

/** A scheduled task (the API calls them briefings). */
export interface Schedule {
  schedule_id: string;
  title?: string | null;
  question: string;
  recipient: Recipient;
  to_manager?: boolean;
  interval_seconds: number;
  /** "08:00:00" local time in `timezone`, on the `weekdays` bitmask (Mon = 1 ... Sun = 64). */
  run_time?: string | null;
  weekdays?: number | null;
  timezone?: string | null;
  /** "Every day at 08:00", "Sun-Thu at 09:30". */
  rule?: string;
  auto_send?: boolean;
  next_run_at: string;
  active: boolean;
  created_at: string;
  occurrences: Occurrence[];
}

/** What the Scheduled tasks form sends (create, or the changed fields of an edit). */
export interface TaskFields {
  title: string | null;
  question: string;
  /** null with toManager. */
  recipientUserId: string | null;
  toManager: boolean;
  /** "HH:MM" */
  runTime: string;
  weekdays: number;
  timezone: string;
  autoSend: boolean;
}

function taskBody(t: TaskFields): Record<string, unknown> {
  return {
    title: t.title?.trim() ? t.title.trim() : null,
    question: t.question.trim(),
    ...(t.toManager ? { to_manager: true } : { recipient_user_id: t.recipientUserId }),
    run_time: t.runTime,
    weekdays: t.weekdays,
    timezone: t.timezone,
    auto_send: t.autoSend,
  };
}

async function call<T>(token: string, path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(`${API_BASE_URL}/api/v1/actions${path}`, {
    method,
    headers: {
      Authorization: bearer(token),
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error =
      data && typeof data === "object" && "error" in data
        ? (data as { error: ApiErrorBody }).error
        : { code: "http_error", message: `Request failed (${response.status})`, request_id: null };
    throw new ApiError(response.status, error);
  }
  return data as T;
}

/** A fetched attachment and whether its bytes are the ones the draft version names. */
export interface FetchedAttachment {
  blob: Blob;
  sha256: string | null; // computed here, or null where Web Crypto is unavailable
  matches: boolean | null;
}

export async function sha256Hex(bytes: ArrayBuffer): Promise<string | null> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) return null;
  const digest = new Uint8Array(await subtle.digest("SHA-256", bytes));
  return Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("");
}

/**
 * The PDF of a draft version, fetched with the session (access is checked again on every
 * open). The digest of the received bytes is compared with the one the draft hash binds.
 */
export async function fetchAttachment(token: string, d: Draft): Promise<FetchedAttachment> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/actions/email-drafts/${encodeURIComponent(d.action_id)}/attachment?version=${d.version}`,
    { headers: { Authorization: bearer(token) }, credentials: FETCH_CREDENTIALS, cache: "no-store" },
  );
  if (!response.ok) {
    const data: unknown = await response.json().catch(() => null);
    const error =
      data && typeof data === "object" && "error" in data
        ? (data as { error: ApiErrorBody }).error
        : { code: "http_error", message: `Request failed (${response.status})`, request_id: null };
    throw new ApiError(response.status, error);
  }
  const bytes = await response.arrayBuffer();
  const sha256 = await sha256Hex(bytes);
  const expected = d.attachment?.sha256 ?? null;
  return {
    blob: new Blob([bytes], { type: "application/pdf" }),
    sha256,
    matches: sha256 === null || expected === null ? null : sha256 === expected,
  };
}

const ref = (d: Draft) => ({ version: d.version, draft_sha256: d.draft_sha256 });

export const actions = {
  recipients: (token: string, runId?: string) =>
    call<Recipient[]>(token, runId ? `/recipients?run_id=${encodeURIComponent(runId)}` : "/recipients"),
  drafts: (token: string) => call<Draft[]>(token, "/email-drafts"),
  draft: (token: string, id: string) => call<Draft>(token, `/email-drafts/${id}`),
  create: (token: string, sourceRunId: string, recipientUserId: string, provider: Provider = "mailpit") =>
    call<Draft>(token, "/email-drafts", "POST", {
      source_run_id: sourceRunId,
      recipient_user_id: recipientUserId,
      ...(provider === "gmail" ? { provider } : {}),
    }),
  edit: (token: string, d: Draft, recipientUserId: string, subject: string, body: string) =>
    call<Draft>(token, `/email-drafts/${d.action_id}`, "PUT", {
      ...ref(d),
      recipient_user_id: recipientUserId,
      subject,
      body,
    }),
  approve: (token: string, d: Draft) =>
    call<Approval>(token, `/email-drafts/${d.action_id}/approve`, "POST", ref(d)),
  send: (token: string, d: Draft, approval: Approval) =>
    call<Draft>(token, `/email-drafts/${d.action_id}/send`, "POST", {
      ...ref(d),
      approval_token: approval.approval_token,
    }),
  cancel: (token: string, d: Draft) =>
    call<Draft>(token, `/email-drafts/${d.action_id}/cancel`, "POST"),
  schedules: (token: string) => call<Schedule[]>(token, "/briefings"),
  createTask: (token: string, t: TaskFields) => call<Schedule>(token, "/briefings", "POST", taskBody(t)),
  updateTask: (token: string, id: string, t: TaskFields) =>
    call<Schedule>(token, `/briefings/${id}`, "PATCH", taskBody(t)),
  deactivate: (token: string, id: string) =>
    call<Schedule>(token, `/briefings/${id}/deactivate`, "POST"),
  activate: (token: string, id: string) => call<Schedule>(token, `/briefings/${id}/activate`, "POST"),
  runNow: (token: string, id: string) => call<Schedule>(token, `/briefings/${id}/run`, "POST"),
  deleteTask: (token: string, id: string) => call<null>(token, `/briefings/${id}`, "DELETE"),
};

/** The same states for a Gmail draft (ADR 0604): Gmail has no receipt lookup, so an
 * uncertain send stays uncertain for a person to check in the Sent folder. */
export const GMAIL_STATUS_TEXT: Record<string, string> = {
  uncertain:
    "Delivery uncertain — Gmail may have accepted it. It will not be re-sent; check the sender's Gmail Sent folder.",
  delivered: "Accepted by Gmail",
  blocked: "Blocked — access, the Gmail connection or settings changed before sending",
};

export function statusText(d: Pick<Draft, "status" | "provider">): string {
  const gmail = d.provider === "gmail" ? GMAIL_STATUS_TEXT[d.status] : undefined;
  if (gmail) return gmail;
  return STATUS_TEXT[d.status] ?? d.status;
}

/** Plain-language delivery states, including the explicit uncertain state. */
export const STATUS_TEXT: Record<string, string> = {
  draft: "Pending approval — review it, then Approve this version and Send now. Nothing has been sent.",
  approved: "Approved — not sent yet",
  queued: "Queued for delivery",
  sending: "Sending",
  uncertain:
    "Delivery uncertain — the mail server may have accepted it. It is being checked against Mailpit and will not be re-sent blindly.",
  delivered: "Delivered to Mailpit",
  blocked: "Blocked — access or settings changed before sending",
  failed: "Failed — not delivered",
  cancelled: "Cancelled",
};
