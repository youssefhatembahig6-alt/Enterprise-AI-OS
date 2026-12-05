import type { Conversation } from "./chatState.js";
import type { FoundConversation } from "./history.js";

export interface SearchRow {
  serverId: string;
  title: string;
  /** The matching question, when the title does not show it. */
  question: string | null;
  updatedAt: string | undefined;
}

const words = (text: string) => text.toLowerCase().split(/\s+/).filter(Boolean);

function contains(text: string, query: string): boolean {
  const low = text.toLowerCase();
  return words(query).every((w) => low.includes(w));
}

/** The rows for a search. Without a query: every saved chat, newest first. With one: the
 * chats whose title matches, at once, and then those the server found by their questions. */
export function searchRows(
  conversations: Conversation[],
  query: string,
  found: FoundConversation[],
): SearchRow[] {
  const rows = conversations.flatMap((c): SearchRow[] =>
    c.serverId && contains(c.title, query)
      ? [{ serverId: c.serverId, title: c.title, question: null, updatedAt: c.updatedAt }]
      : [],
  );
  const listed = new Set(rows.map((r) => r.serverId));
  for (const f of found) {
    if (listed.has(f.conversation_id)) continue;
    rows.push({
      serverId: f.conversation_id,
      title: f.title,
      question: contains(f.title, query) ? null : f.question,
      updatedAt: f.updated_at,
    });
  }
  return rows;
}

/** "now", "3m", "5h", "2d", "6w", "2y": how long ago a chat was used. */
export function ago(iso: string | undefined, now: number): string {
  const minutes = Math.floor((now - Date.parse(iso ?? "")) / 60_000);
  if (Number.isNaN(minutes)) return "";
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes}m`;
  if (minutes < 60 * 24) return `${Math.floor(minutes / 60)}h`;
  const days = Math.floor(minutes / 60 / 24);
  if (days < 30) return `${days}d`;
  return days < 365 ? `${Math.floor(days / 7)}w` : `${Math.floor(days / 365)}y`;
}
