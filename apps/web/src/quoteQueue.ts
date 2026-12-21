/**
 * Quote and queue in the chat composer.
 *
 * Quote: select text in the chat, then press Quote (the button by the selection or the
 * right-click menu). The quote shows above the text box and is sent with the next question;
 * the server reads the question with it and saves it with that turn.
 *
 * Queue: while an answer is still coming, Ctrl+Enter (Cmd+Enter on a Mac) keeps the typed
 * question, shown in grey in the text box, and asks it when the chat is free again, in order.
 */

import type { DashboardView } from "./dashboard.js";

/** The longest quote the server accepts (ChatRequest.quote). */
export const MAX_QUOTE = 2000;

/** The selected text as a quote: one line of words, at most ``MAX_QUOTE`` characters. */
export function quoteFrom(selected: string): string | null {
  const flat = selected.replace(/\s+/g, " ").trim();
  if (!flat) return null;
  return flat.length <= MAX_QUOTE ? flat : `${flat.slice(0, MAX_QUOTE - 1).trimEnd()}…`;
}

export interface Queued {
  id: string;
  conversationId: string;
  question: string;
  quote: string | null;
  /** The dashboard view of the chat when the question was queued. */
  dashboard?: DashboardView | null;
}

/** What a key press in the text box does: Enter asks; Ctrl+Enter asks, or queues while busy. */
export function composerKey(
  key: { key: string; ctrlKey: boolean; metaKey: boolean; shiftKey: boolean; isComposing?: boolean },
  busy: boolean,
): "ask" | "queue" | null {
  if (key.key !== "Enter" || key.shiftKey || key.isComposing) return null;
  if (key.ctrlKey || key.metaKey) return busy ? "queue" : "ask";
  return busy ? "queue" : "ask"; // as in the prototype: Enter during an answer queues the question
}

/** The next question to ask in ``conversationId`` and the queue without it, when it is free.
 * With ``sourceMissing`` only a dashboard question, which needs no chosen source, can go. */
export function nextQueued(
  queue: readonly Queued[],
  conversationId: string | null,
  busy: boolean,
  sourceMissing = false,
): { next: Queued; rest: Queued[] } | null {
  if (busy || conversationId === null) return null;
  const index = queue.findIndex((q) => q.conversationId === conversationId);
  const next = queue[index];
  if (next === undefined || (sourceMissing && !next.dashboard)) return null;
  return { next, rest: queue.filter((_, i) => i !== index) };
}

/** The queued questions of other chats are kept; those of a deleted chat are dropped. */
export function withoutChat(queue: readonly Queued[], conversationId: string): Queued[] {
  return queue.filter((q) => q.conversationId !== conversationId);
}

