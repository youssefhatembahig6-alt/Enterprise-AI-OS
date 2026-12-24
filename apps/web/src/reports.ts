/**
 * Report runs over Server-Sent Events (docs/contracts/reports.md).
 *
 * POST /api/v1/chat is read with fetch (so the bearer token stays in a header) and a
 * small SSE parser. Fetch has no automatic reconnection: on a dropped stream the
 * caller replays from GET /api/v1/runs/{id}/events?after=<last id>.
 */

import { API_BASE_URL, ApiError, type ApiErrorBody, FETCH_CREDENTIALS } from "./api.js";
import type { ConsultantInput } from "./consultant.js";
import type { DashboardRequest } from "./dashboard.js";
import { bearer } from "./sessionToken.js";

export type ReportEventType =
  | "status"
  | "token"
  | "citation"
  | "approval_required"
  | "error"
  | "done";

export interface ReportEvent {
  id: number | null;
  event: ReportEventType;
  data: Record<string, unknown>;
}

export interface TableCell {
  column: string;
  value: string | number;
  display: string;
  citation_id: string;
  ref: { evidence_id: string; row: number; column: string };
}

export interface ReportTable {
  columns: { key: string; label: string; type: "integer" | "money" }[];
  rows: TableCell[][];
  /** The period of each row, when there are several (a comparison). */
  row_labels?: string[];
}

export interface Citation {
  citation_id: string;
  // M2 report citations reference a SQL evidence cell.
  evidence_id?: string;
  row?: number;
  column?: string;
  label?: string;
  // M3 document citations reference an exact span of a document version.
  document_id?: string;
  title?: string;
  version?: number;
  page?: number | null;
  heading_path?: string[];
  quote?: string;
  /** English of an Arabic `quote`: a machine translation, checked by fixed rules. The answer
   *  was checked against it; `quote` stays the document's own words. */
  translation?: string;
  // M5 code citations: repository, file, revision and exact lines.
  repository?: string;
  path?: string;
  commit?: string;
  line_start?: number;
  line_end?: number;
  url?: string;
}

export interface DocumentCitation {
  citation_id: string;
  document_id: string;
  title: string;
  version: number;
  current_version: number;
  is_current_version: boolean;
  filename: string;
  media_type: string;
  byte_size: number;
  char_start: number;
  char_end: number;
  offset_unit: "unicode_code_point";
  text_sha256: string;
  before: string;
  quote: string;
  after: string;
  integrity: "verified" | "mismatch";
  repository?: string | null;
  path?: string | null;
  commit?: string | null;
  line_start?: number | null;
  line_end?: number | null;
  url?: string | null;
}

export type AskMode = "auto" | "documents" | "report" | "legal" | "code" | "general" | "consultant";
/** Where an answer may come from (ADR 0604): everything the employee can open, or only the
 * connected Google Drive folder's PDFs (no fallback to any other source). */
export type SourceScope = "company" | "drive";

export interface Verification {
  label: string;
  narrative: string;
  inference_mode: "gateway" | "fake";
  inference_label?: string;
  /** Documents: sentences without a quote, which say what the documents do not state. */
  uncited_sentences?: number;
  relevance?: string;
  quotes?: string;
  /** Documents: "fixed_rules" when no model wrote or judged the sentences. */
  claims?: string;
  /** M8 general replies: the served chat model that produced it (gateway mode). */
  model?: { name: string | null; revision: string | null };
  checker: null | {
    model: string;
    revision: string;
    status: string;
    threshold: number;
    threshold_status: string;
  };
}

export interface DonePayload {
  finished_at?: string | null;
  duration_ms?: number | null;
  message_id: string | null;
  /** M8: a clarifying question (no run) names its handler here. */
  handler?: string;
  outcome: "published" | "abstained" | "failed" | "cancelled";
  verification: Verification | null;
  abstention: { code: string; message: string } | null;
  inference: string | null;
}

export interface Evidence {
  evidence_id: string;
  run_id: string;
  report_key: string;
  executed_sql: string;
  parameters: Record<string, unknown>;
  columns: { name: string; type: string }[];
  rows: (string | number | null)[][];
  row_count: number;
  semantics: Record<string, unknown>;
  dataset_fingerprint: string;
  policy_epoch: number;
  executed_at: string;
  result_sha256: string;
  integrity: "verified" | "mismatch";
}

/** Incremental SSE parser: feed text chunks, get complete events back. */
export class SseParser {
  private buffer = "";

  push(chunk: string): ReportEvent[] {
    this.buffer += chunk.replace(/\r\n/g, "\n");
    const events: ReportEvent[] = [];
    let index = this.buffer.indexOf("\n\n");
    while (index >= 0) {
      const block = this.buffer.slice(0, index);
      this.buffer = this.buffer.slice(index + 2);
      const event = parseBlock(block);
      if (event) events.push(event);
      index = this.buffer.indexOf("\n\n");
    }
    return events;
  }
}

function parseBlock(block: string): ReportEvent | null {
  let id: number | null = null;
  let event: string | null = null;
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (!line || line.startsWith(":")) continue; // comment = heartbeat
    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    const value = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
    if (field === "id") id = Number.parseInt(value, 10);
    else if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  if (!event || data.length === 0) return null;
  return { id, event: event as ReportEventType, data: JSON.parse(data.join("\n")) };
}

async function errorFrom(response: Response): Promise<ApiError> {
  const body: unknown = await response.json().catch(() => null);
  const error =
    body && typeof body === "object" && "error" in body
      ? (body as { error: ApiErrorBody }).error
      : { code: "http_error", message: `Request failed (${response.status})`, request_id: null };
  return new ApiError(response.status, error);
}

/**
 * Feeds the events of one response to ``onEvent``. "dropped" means the connection ended
 * before the run did, cleanly or with a read error, so the caller may resume it. An HTTP
 * error, a user abort and an error thrown by ``onEvent`` are thrown: they are not retried.
 */
async function readStream(
  response: Response,
  onEvent: (event: ReportEvent) => void,
  signal: AbortSignal,
): Promise<"done" | "dropped"> {
  if (!response.ok) throw await errorFrom(response);
  if (!response.body) return "dropped";
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  const parser = new SseParser();
  for (;;) {
    let chunk: ReadableStreamReadResult<string>;
    try {
      chunk = await reader.read();
    } catch (err) {
      if (signal.aborted) throw err;
      return "dropped";
    }
    if (chunk.done) return "dropped";
    for (const event of parser.push(chunk.value)) {
      onEvent(event);
      if (event.event === "done") return "done";
      if (event.event === "error" && event.id === null) return "done"; // stream-level refusal
    }
  }
}

function headers(token: string): HeadersInit {
  return { Authorization: bearer(token), "Content-Type": "application/json" };
}

/** What the server decided before the first event: run, handler and conversation (M8). */
export interface ChatStart {
  runId: string | null;
  conversationId: string | null;
  handler: string | null;
  /** The other questions of the same message, to be asked next in the same chat. */
  next: string[];
}

const MAX_NEXT = 2;

/** ``X-Next-Questions``: percent-encoded JSON. Anything else means there are none. */
export function nextQuestions(header: string | null): string[] {
  if (!header) return [];
  try {
    const value: unknown = JSON.parse(decodeURIComponent(header));
    if (!Array.isArray(value)) return [];
    return value.filter((q): q is string => typeof q === "string" && q.trim() !== "" && q.length <= 1000).slice(0, MAX_NEXT);
  } catch {
    return [];
  }
}

export async function startReport(
  token: string,
  question: string,
  clientRequestId: string,
  onEvent: (event: ReportEvent) => void,
  signal: AbortSignal,
  mode: AskMode = "auto",
  conversationId: string | null = null,
  onStart?: (start: ChatStart) => void,
  quote: string | null = null,
  sources: SourceScope = "company",
  consultant: ConsultantInput | null = null,
  dashboard: DashboardRequest | null = null,
): Promise<{ runId: string | null; ended: "done" | "dropped" }> {
  const response = await fetch(`${API_BASE_URL}/api/v1/chat`, {
    method: "POST",
    headers: headers(token),
    body: JSON.stringify({
      question,
      client_request_id: clientRequestId,
      mode,
      ...(conversationId ? { conversation_id: conversationId } : {}),
      ...(quote ? { quote } : {}),
      ...(sources === "drive" ? { sources } : {}),
      ...(mode === "consultant" && consultant ? { consultant } : {}),
      ...(dashboard ? { dashboard } : {}),
    }),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
    signal,
  });
  const runId = response.headers.get("X-Run-ID");
  if (response.ok) {
    onStart?.({
      runId,
      conversationId: response.headers.get("X-Conversation-ID"),
      handler: response.headers.get("X-Handler"),
      next: nextQuestions(response.headers.get("X-Next-Questions")),
    });
  }
  return { runId, ended: await readStream(response, onEvent, signal) };
}

/** Reads a run's events after id ``after``. A network failure is "dropped", as above. */
export async function resumeReport(
  token: string,
  runId: string,
  after: number,
  onEvent: (event: ReportEvent) => void,
  signal: AbortSignal,
): Promise<"done" | "dropped"> {
  let response: Response;
  try {
    response = await fetch(
      `${API_BASE_URL}/api/v1/runs/${encodeURIComponent(runId)}/events?after=${after}`,
      { headers: headers(token), credentials: FETCH_CREDENTIALS, cache: "no-store", signal },
    );
  } catch (err) {
    if (signal.aborted) throw err;
    return "dropped";
  }
  if (response.status === 503) {
    // The server could not check the session just now (a database or Redis blip): that is
    // not a sign-out, so resume again instead of saying the session ended (review Dec 10).
    const err = await errorFrom(response);
    if (err.code === "temporarily_unavailable") return "dropped";
    throw err;
  }
  return readStream(response, onEvent, signal);
}

function chatRequest(token: string, requestId: string, action = "", init: RequestInit = {}): Promise<Response> {
  return fetch(`${API_BASE_URL}/api/v1/chat/requests/${encodeURIComponent(requestId)}${action}`, {
    ...init,
    headers: headers(token),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
}

/** Whether a question that has no run yet waits for a busy model. False when the server is
 * not reading it (any more), or could not say. */
export async function chatRequestWaits(token: string, requestId: string, signal: AbortSignal): Promise<boolean> {
  const response = await chatRequest(token, requestId, "", { signal });
  if (!response.ok) return false;
  const body = (await response.json()) as { state?: unknown };
  return body.state === "waiting";
}

/** Stops a question by its client_request_id: before its run exists, or the run it became. */
export async function cancelChatRequest(token: string, requestId: string): Promise<void> {
  const response = await chatRequest(token, requestId, "/cancel", { method: "POST" });
  if (!response.ok) throw await errorFrom(response);
}

export async function cancelReport(token: string, runId: string): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/api/v1/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
    headers: headers(token),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  if (!response.ok) throw await errorFrom(response);
}

export async function fetchEvidence(token: string, evidenceId: string): Promise<Evidence> {
  const response = await fetch(`${API_BASE_URL}/api/v1/evidence/${encodeURIComponent(evidenceId)}`, {
    headers: headers(token),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as Evidence;
}

/** The cited passage, sliced by Unicode code points on the server (no UTF-16 math here). */
export async function fetchDocumentCitation(
  token: string,
  runId: string,
  citationId: string,
  whole = false,
): Promise<DocumentCitation> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/runs/${encodeURIComponent(runId)}/citations/${encodeURIComponent(citationId)}${whole ? "?whole=true" : ""}`,
    { headers: headers(token), credentials: FETCH_CREDENTIALS, cache: "no-store" },
  );
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as DocumentCitation;
}

/** The original file of the version a citation quotes; access is checked on every call. */
export async function fetchCitationFile(token: string, runId: string, citationId: string): Promise<Blob> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/runs/${encodeURIComponent(runId)}/citations/${encodeURIComponent(citationId)}/file`,
    { headers: headers(token), credentials: FETCH_CREDENTIALS, cache: "no-store" },
  );
  if (!response.ok) throw await errorFrom(response);
  return response.blob();
}

/** The chart of a published verified report: the same figure its PDF attachment carries. */
export interface RunFigure {
  run_id: string;
  kind: "single_stacked" | "single_separate" | "comparison" | "bars" | "line" | "bars_line" | "grouped_bars" | "pie";
  periods: string[];
  currency: string;
  caption: string;
  /** A ``data:image/png;base64,`` URL (the CSP allows ``img-src data:``, not blob:). */
  image: string;
}

/** Only an inline PNG is ever put in an ``<img>``: never a remote or script URL. */
export function isFigureImage(url: unknown): url is string {
  return typeof url === "string" && /^data:image\/png;base64,[A-Za-z0-9+/]+=*$/.test(url);
}

/**
 * The run's chart, or ``null`` when it has none (not a sales report with net, tax and
 * gross columns, or the caller no longer has access: the server answers 404 for all).
 */
export async function fetchRunFigure(token: string, runId: string): Promise<RunFigure | null> {
  const response = await fetch(`${API_BASE_URL}/api/v1/runs/${encodeURIComponent(runId)}/figure`, {
    headers: headers(token),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  if (response.status === 404) return null;
  if (!response.ok) throw await errorFrom(response);
  const figure = (await response.json()) as RunFigure;
  return isFigureImage(figure.image) && typeof figure.caption === "string" ? figure : null;
}

export interface RunPdf {
  blob: Blob;
  filename: string;
  sha256: string | null;
}

/** The ``filename*=UTF-8''…`` (or plain ``filename=``) of a Content-Disposition header. */
export function dispositionFilename(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const star = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (star?.[1]) {
    try {
      return decodeURIComponent(star[1]);
    } catch {
      return fallback;
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header);
  return plain?.[1] ?? fallback;
}

/**
 * The verified report as a PDF, made on request by the server from the published run
 * (the same document a report email attaches). Nothing is stored or sent.
 */
export async function fetchRunPdf(token: string, runId: string): Promise<RunPdf> {
  const response = await fetch(`${API_BASE_URL}/api/v1/runs/${encodeURIComponent(runId)}/report.pdf`, {
    headers: headers(token),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  if (!response.ok) throw await errorFrom(response);
  const bytes = await response.arrayBuffer();
  const head = new Uint8Array(bytes.slice(0, 5));
  if (String.fromCharCode(...head) !== "%PDF-") {
    throw new ApiError(502, { code: "not_a_pdf", message: "The server did not return a PDF.", request_id: null });
  }
  return {
    blob: new Blob([bytes], { type: "application/pdf" }),
    filename: dispositionFilename(response.headers.get("Content-Disposition"), "verified-sales-report.pdf"),
    sha256: response.headers.get("X-Content-SHA256"),
  };
}

export interface DocumentSummary {
  document_id: string;
  title: string;
  department: string;
  classification: string;
  permission_state: "verified" | "unknown";
  current_version: number;
  searchable: boolean;
  status: "queued" | "parsing" | "indexing" | "ready" | "failed" | "needs_ocr" | "unknown";
  error: { code: string; message: string } | null;
  can_administer: boolean;
  can_read: boolean;
  /** Orders this file added to the sales data (administrators only; null when none). */
  sales_orders?: SalesOrdersImport | null;
}

export interface SalesOrdersImport {
  status: "imported" | "conflict" | "invalid";
  orders: number;
  period_start: string | null;
  period_end: string | null;
  currency: string | null;
  message: string | null;
}

/** Delete an uploaded document; its orders leave the sales data with it. */
export async function deleteDocument(token: string, documentId: string): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/api/v1/documents/${encodeURIComponent(documentId)}`, {
    method: "DELETE",
    headers: headers(token),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  if (!response.ok) throw await errorFrom(response);
}

export async function listDocuments(token: string, signal?: AbortSignal): Promise<DocumentSummary[]> {
  const response = await fetch(`${API_BASE_URL}/api/v1/documents`, {
    signal,
    headers: headers(token),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as DocumentSummary[];
}

export interface UploadRequest {
  filename: string;
  contentBase64: string;
  department: string;
  classification: string | null; // null: upload with unknown permissions
  groups: string[];
  departmentRestricted: boolean;
  countries: string[];
}

export async function uploadDocument(token: string, req: UploadRequest): Promise<string> {
  const body: Record<string, unknown> = {
    filename: req.filename,
    content_base64: req.contentBase64,
    department: req.department,
  };
  if (req.classification) {
    body.permissions = {
      classification: req.classification,
      department_restricted: req.departmentRestricted,
      allowed_countries: req.countries.length ? req.countries : ["*"],
      grants: req.groups.map((group) => ({ effect: "allow", group })),
    };
  }
  const response = await fetch(`${API_BASE_URL}/api/v1/documents`, {
    method: "POST",
    headers: headers(token),
    body: JSON.stringify(body),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  if (!response.ok) throw await errorFrom(response);
  return ((await response.json()) as { document_id: string }).document_id;
}

/** PR 1: run a published decision brief again with changed assumptions. The new run is
 * saved after the original in the same chat; stream it with ``resumeReport``. */
export async function recalculateBrief(
  token: string,
  runId: string,
  changes: { id: string; value: string }[],
  clientRequestId: string,
): Promise<{ runId: string; conversationId: string | null }> {
  const response = await fetch(
    `${API_BASE_URL}/api/v1/consultant/runs/${encodeURIComponent(runId)}/recalculate`,
    {
      method: "POST",
      headers: headers(token),
      body: JSON.stringify({ changes, client_request_id: clientRequestId }),
      credentials: FETCH_CREDENTIALS,
      cache: "no-store",
    },
  );
  if (!response.ok) throw await errorFrom(response);
  const body = (await response.json()) as { run_id: string; conversation_id: string | null };
  return { runId: body.run_id, conversationId: body.conversation_id };
}
