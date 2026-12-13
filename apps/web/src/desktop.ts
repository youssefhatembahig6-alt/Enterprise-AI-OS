/**
 * The desktop shell's preload bridge (apps/desktop/src/preload.ts). Present only when
 * this React app runs inside Electron; the web build never has it. The session token
 * is handed to the main process in memory, never persisted. Saved passwords stay in the
 * main process: this app can save one and sign in with it, never read it back.
 */

import { API_BASE_URL, ApiError, type ApiErrorBody, FETCH_CREDENTIALS } from "./api";
import { bearer } from "./sessionToken.js";

export interface DesktopSyncStatus {
  folderId: string;
  phase: "idle" | "syncing" | "offline" | "signed_out" | "folder_gone" | "error";
  pending: number;
  skipped: number;
  unreadable?: number;
  rejected: number;
  lastSyncAt: number | null;
  detail: string | null;
}

export interface DesktopFolder {
  folderId: string;
  sourceId: string | null;
  name: string;
  root: string;
  /** Removal from the organization was requested and awaits server confirmation. */
  pendingRemoval?: boolean;
  removalError?: string | null;
  status: DesktopSyncStatus | null;
}

export interface SavedAccount {
  id: string;
  tenant: string;
  email: string;
  name: string;
}

export interface SavedAccounts {
  /** False when this computer has no protected password storage: nothing can be saved. */
  available: boolean;
  accounts: SavedAccount[];
}

export type SavedSignIn =
  | { ok: true; token: string }
  | { ok: false; code: "invalid_credentials" | "rate_limited" | "unreadable" | "unreachable" };

export interface DesktopBridge {
  version: number;
  setSession(token: string | null): Promise<void>;
  /** A newer token of the same session; watchers keep running. */
  renewSession(token: string): Promise<void>;
  savedAccounts(): Promise<SavedAccounts>;
  saveAccount(account: Omit<SavedAccount, "id">, password: string): Promise<void>;
  forgetAccount(id: string): Promise<SavedAccounts>;
  signInSaved(id: string): Promise<SavedSignIn>;
  chooseFolder(): Promise<string | null>;
  addFolder(root: string): Promise<DesktopFolder>;
  /** Stop syncing; with ``fromServer`` also remove it from the organization (durable,
   * retried until the server confirms; returns the still-pending folder or null). */
  removeFolder(folderId: string, fromServer?: boolean): Promise<DesktopFolder | null>;
  /** Resume a folder paused with ``folder_unconfirmed``. The desktop asks the owner in a
   * native dialog; resolves to false if they decline. */
  reapproveFolder(folderId: string): Promise<boolean>;
  listFolders(): Promise<DesktopFolder[]>;
  syncNow(folderId: string): Promise<void>;
  onStatus(listener: (status: DesktopSyncStatus) => void): () => void;
  /** ADR 0604: open Google's consent page in the system browser. The main process opens
   * only Google's own consent URL (or the local fake Google in development). */
  openGoogleConsent?(url: string): Promise<boolean>;
}

declare global {
  interface Window {
    eaiosDesktop?: DesktopBridge;
  }
}

export function desktop(): DesktopBridge | null {
  return typeof window !== "undefined" && window.eaiosDesktop ? window.eaiosDesktop : null;
}

export interface ServerFolder {
  source_id: string;
  folder_id: string;
  name: string;
  device: string | null;
  department: string;
  classification: string;
  shared_groups: string[];
  active_items: number;
  skipped_items: number;
  access: string;
}

async function call<T>(token: string, path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_BASE_URL}/api/v1/local-folders${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", Authorization: bearer(token) },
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

export const localFolders = {
  list: (t: string) => call<ServerFolder[]>(t, ""),
  share: (t: string, id: string, groups: string[]) =>
    call<ServerFolder>(t, `/${id}/sharing`, { method: "PUT", body: JSON.stringify({ groups }) }),
};
