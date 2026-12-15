/**
 * Private chat history (M8): the signed-in employee's own conversations, stored by the
 * server. Answers are not stored here: each turn names its run, which is replayed through
 * GET /api/v1/runs/{id}/events, so the employee's current access is checked again.
 */

import { API_BASE_URL, ApiError, type ApiErrorBody, FETCH_CREDENTIALS } from "./api.js";
import { bearer } from "./sessionToken.js";

export interface ConversationSummary {
  conversation_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

/** A chat found by its questions, with the newest question that matches. */
export interface FoundConversation extends ConversationSummary {
  question: string;
}

export interface SavedTurn {
  turn_id: string;
  question: string;
  handler: string;
  handler_label: string;
  run_id: string | null;
  reply: string | null;
  quote?: string | null;
  /** The quote came from an answer the caller may no longer see: its text is withheld. */
  quote_hidden?: boolean;
  created_at: string;
  finished_at?: string | null;
  duration_ms?: number | null;
}

export interface ConversationDetail extends ConversationSummary {
  turns: SavedTurn[];
}

async function call<T>(token: string, path: string, method = "GET", data?: unknown): Promise<T> {
  const response = await fetch(`${API_BASE_URL}/api/v1/conversations${path}`, {
    method,
    headers: { Authorization: bearer(token), ...(data ? { "Content-Type": "application/json" } : {}) },
    body: data ? JSON.stringify(data) : undefined,
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  if (response.status === 204) return undefined as T;
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error =
      body && typeof body === "object" && "error" in body
        ? (body as { error: ApiErrorBody }).error
        : { code: "http_error", message: `Request failed (${response.status})`, request_id: null };
    throw new ApiError(response.status, error);
  }
  return body as T;
}

export const history = {
  list: async (token: string): Promise<ConversationSummary[]> =>
    (await call<{ conversations: ConversationSummary[] }>(token, "")).conversations,
  search: async (token: string, query: string): Promise<FoundConversation[]> =>
    (await call<{ conversations: FoundConversation[] }>(token, "/search", "POST", { query })).conversations,
  get: (token: string, id: string) => call<ConversationDetail>(token, `/${encodeURIComponent(id)}`),
  remove: (token: string, id: string) => call<undefined>(token, `/${encodeURIComponent(id)}`, "DELETE"),
};
