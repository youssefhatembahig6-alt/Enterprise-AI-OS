/**
 * Chats opened from the dashboard. Each has its own unsent question and its own dashboard
 * view, so investigating a figure never overwrites what the employee was writing, and the
 * view never reaches another chat. Every other chat shares the one ordinary draft, as before.
 * Pure state, kept in memory only.
 */
import type { DashboardView } from "./dashboard.js";

export interface ViewChat {
  /** Null after the employee removed the view: questions are ordinary questions again. */
  view: DashboardView | null;
  draft: string;
  quote: string | null;
}

/** By conversation id, or by a temporary key until the first question is sent. */
export type ViewChats = Readonly<Record<string, ViewChat>>;

export function openViewChat(chats: ViewChats, key: string, view: DashboardView, draft = ""): ViewChats {
  return { ...chats, [key]: { view, draft, quote: null } };
}

/** Changes an existing one; null when ``key`` is an ordinary chat. */
export function changeViewChat(chats: ViewChats, key: string, change: Partial<ViewChat>): ViewChats | null {
  const now = chats[key];
  return now ? { ...chats, [key]: { ...now, ...change } } : null;
}

/** The first question gives the chat its id: its view moves with it. */
export function moveViewChat(chats: ViewChats, from: string, to: string): ViewChats {
  const now = chats[from];
  if (!now || from === to) return chats;
  return { ...dropViewChat(chats, from), [to]: now };
}

export function dropViewChat(chats: ViewChats, key: string): ViewChats {
  return Object.fromEntries(Object.entries(chats).filter(([k]) => k !== key));
}

/** A saved dashboard chat opened again: it goes on inside the view of its latest answer. A
 * chat whose view was removed in this session is left as it is. */
export function restoreViewChat(chats: ViewChats, key: string, latest: DashboardView | null | undefined): ViewChats {
  return latest && !chats[key] ? openViewChat(chats, key, latest) : chats;
}
