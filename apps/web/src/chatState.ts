/**
 * Chat page state (M8). Conversations are saved by the server for the signed-in employee
 * (GET/DELETE /api/v1/conversations); this reducer holds what the page shows: the Recents
 * list, the open conversation's turns and the answers streaming in. Nothing is written to
 * browser storage (ADR 0101). Each turn is one independent POST /api/v1/chat run: the
 * backend's orchestrator picks the handler and receives no earlier turns.
 */

import type { DashboardView } from "./dashboard.js";
import { EMPTY_RUN, type RunView } from "./runView.js";

export interface Turn {
  id: string;
  question: string;
  /** Text from the chat that the question quoted (Quote). */
  quote?: string | null;
  /** The quote came from an answer the employee may no longer see (withheld by the server). */
  quoteHidden?: boolean;
  /** The dashboard view this question was asked about, so Try again keeps it. */
  dashboard?: DashboardView | null;
  view: RunView;
  failure: string | null;
  running: boolean;
  /** A saved answer being replayed after the chat was reopened: its earlier content is
   * hidden until the server has re-checked access and sent it again. */
  reopening?: boolean;
  /** ISO timestamp when the question was sent (from live send or server history). */
  createdAt?: string | null;
  /** Monotonic ms when a live turn started (used only for the live elapsed timer). */
  startedAtMs?: number | null;
  /** ISO timestamp when the assistant reply completed, if recorded. */
  finishedAt?: string | null;
  /** Actual measured response duration in milliseconds, if recorded. */
  durationMs?: number | null;
}

export interface Conversation {
  /** Page-local key: the server id for saved conversations, `local-…` until the first reply. */
  id: string;
  /** The server's conversation id, once known (X-Conversation-ID or the Recents list). */
  serverId: string | null;
  title: string;
  /** When it was last used (ISO time), for the search list. */
  updatedAt?: string;
  turns: Turn[];
  /** False for a Recents entry whose turns have not been fetched yet. */
  loaded: boolean;
}

export interface ChatState {
  conversations: Conversation[]; // most recently used first
  activeId: string | null; // null: the empty "new chat" screen
}

export const INITIAL_CHAT: ChatState = { conversations: [], activeId: null };

export interface SavedConversation {
  serverId: string;
  title: string;
  updatedAt?: string;
}

export type ChatAction =
  | { type: "new" }
  | { type: "select"; id: string }
  | { type: "ask"; conversationId: string; turnId: string; question: string; view: RunView; at?: string; startedAtMs?: number; quiet?: boolean; quote?: string | null; dashboard?: DashboardView | null }
  | { type: "view"; conversationId: string; turnId: string; view: RunView }
  | { type: "finish"; conversationId: string; turnId: string; failure: string | null; finishedAt?: string; durationMs?: number }
  | { type: "bind"; conversationId: string; serverId: string }
  | { type: "saved"; items: SavedConversation[] }
  | { type: "found"; item: SavedConversation }
  | { type: "revalidating"; conversationId: string }
  | { type: "opened"; conversationId: string; turns: Turn[] }
  | { type: "removed"; conversationId: string };

/** A saved answer with its content removed: only the run id and the handler label remain. */
export function hiddenView(view: RunView): RunView {
  return { ...EMPTY_RUN, runId: view.runId, handler: view.handler, handlerLabel: view.handlerLabel };
}

/** Whether reopening this chat can replay its answers now (no answer is still streaming). */
/** A reply streaming live in this page (not a saved answer being replayed). */
export function isLive(turn: Turn): boolean {
  return turn.running && !turn.reopening;
}

/** Whether reopening this chat can re-check its saved answers: it is saved on the server.
 * A newer reply that is still streaming does not prevent it; that reply is left alone. */
export function canRevalidate(conversation: Conversation): boolean {
  return Boolean(conversation.serverId);
}

/** A saved chat whose turns have not been fetched yet. */
export function unopened(item: SavedConversation): Conversation {
  return { id: item.serverId, ...item, turns: [], loaded: false };
}

export function titleFor(question: string): string {
  const flat = question.replace(/\s+/g, " ").trim();
  return flat.length > 48 ? `${flat.slice(0, 47)}…` : flat;
}

function updateTurn(
  state: ChatState,
  conversationId: string,
  turnId: string,
  change: (turn: Turn) => Turn,
): ChatState {
  return {
    ...state,
    conversations: state.conversations.map((c) =>
      c.id !== conversationId
        ? c
        : { ...c, turns: c.turns.map((t) => (t.id === turnId ? change(t) : t)) },
    ),
  };
}

export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.type) {
    case "new":
      return { ...state, activeId: null };
    case "select":
      return state.conversations.some((c) => c.id === action.id)
        ? { ...state, activeId: action.id }
        : state;
    case "ask": {
      const turn: Turn = {
        id: action.turnId,
        question: action.question,
        quote: action.quote ?? null,
        dashboard: action.dashboard ?? null,
        view: action.view,
        failure: null,
        running: true,
        createdAt: action.at ?? null,
        startedAtMs: action.startedAtMs ?? null,
        finishedAt: null,
        durationMs: null,
      };
      const existing = state.conversations.find((c) => c.id === action.conversationId);
      // A question the app asks itself (the second one of a message) opens no chat: the
      // employee may have moved to another one, or deleted this one.
      if (action.quiet && !existing) return state;
      if (existing) {
        const moved = { ...existing, updatedAt: action.at, turns: [...existing.turns, turn] };
        return {
          activeId: action.quiet ? state.activeId : existing.id,
          conversations: [moved, ...state.conversations.filter((c) => c.id !== existing.id)],
        };
      }
      const created: Conversation = {
        id: action.conversationId,
        serverId: null,
        title: titleFor(action.question),
        updatedAt: action.at,
        turns: [turn],
        loaded: true,
      };
      return { activeId: created.id, conversations: [created, ...state.conversations] };
    }
    case "view":
      return updateTurn(state, action.conversationId, action.turnId, (t) => ({ ...t, view: action.view }));
    case "finish":
      return updateTurn(state, action.conversationId, action.turnId, (t) => ({
        ...t,
        failure: action.failure,
        running: false,
        reopening: false,
        startedAtMs: null,
        finishedAt: t.view.done?.finished_at ?? t.finishedAt ?? action.finishedAt ?? null,
        durationMs: t.view.done?.duration_ms ?? t.durationMs ?? action.durationMs ?? null,
      }));
    case "bind":
      return {
        ...state,
        conversations: state.conversations.map((c) =>
          c.id === action.conversationId ? { ...c, serverId: action.serverId } : c,
        ),
      };
    case "saved": {
      // The server's list, merged with what this page already holds (a conversation that
      // is open or still waiting for its first reply keeps its turns).
      const known = new Map(state.conversations.filter((c) => c.serverId).map((c) => [c.serverId, c]));
      const ids = new Set(action.items.map((i) => i.serverId));
      // Not (yet) in the server's list: still waiting for its first reply, or saved after
      // the list was read.
      const pending = state.conversations.filter(
        (c) => !c.serverId || (c.loaded && c.turns.length > 0 && !ids.has(c.serverId)),
      );
      const listed = action.items.map((item) => known.get(item.serverId) ?? unopened(item));
      return { ...state, conversations: [...pending, ...listed] };
    }
    case "found":
      // A chat older than the listed ones, found by searching.
      return state.conversations.some((c) => c.serverId === action.item.serverId)
        ? state
        : { ...state, conversations: [...state.conversations, unopened(action.item)] };
    case "revalidating":
      // Reopening a saved chat: hide every saved answer at once (keep the question and the
      // handler label) until its run has been replayed with the current access check.
      // A clarifying question has no run and no company content; it stays as it is.
      return {
        ...state,
        conversations: state.conversations.map((c) =>
          c.id !== action.conversationId
            ? c
            : {
                ...c,
                turns: c.turns.map((t) =>
                  t.view.runId && !isLive(t)
                    ? {
                        ...t,
                        view: hiddenView(t.view),
                        failure: null,
                        running: true,
                        reopening: true,
                      }
                    : t,
                ),
              },
        ),
      };
    case "opened":
      // The saved turns from the server, except that a reply still streaming in this page
      // keeps its live turn (matched by run id, or appended if the server has not seen it
      // yet), so reopening never interrupts or replaces it.
      return {
        ...state,
        conversations: state.conversations.map((c) => {
          if (c.id !== action.conversationId) return c;
          // Kept from this page: replies that were not hidden by the reopen, i.e. a reply
          // still streaming, or one that finished while the history was loading (it then
          // has a run id and was never marked `reopening`). Hidden saved answers and
          // clarifying questions come from the server's list instead.
          const live = c.turns.filter((t) => (t.view.runId ? !t.reopening && !t.id.startsWith("s-") : isLive(t)));
          const byRun = new Map(live.filter((t) => t.view.runId).map((t) => [t.view.runId, t]));
          const used = new Set<string>();
          const turns = action.turns.map((t) => {
            const match = t.view.runId ? byRun.get(t.view.runId) : undefined;
            if (match) {
              used.add(match.id);
              return match;
            }
            return t;
          });
          return { ...c, turns: [...turns, ...live.filter((t) => !used.has(t.id))], loaded: true };
        }),
      };
    case "removed":
      return {
        activeId: state.activeId === action.conversationId ? null : state.activeId,
        conversations: state.conversations.filter((c) => c.id !== action.conversationId),
      };
  }
}

export function activeConversation(state: ChatState): Conversation | null {
  return state.conversations.find((c) => c.id === state.activeId) ?? null;
}
