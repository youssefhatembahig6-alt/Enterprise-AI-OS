/**
 * Durable per-folder state: what was last uploaded per path, the next sequence number
 * and the outbox of events not yet acknowledged by the backend. Written atomically
 * (temporary file + rename), so a crash leaves either the old or the new state.
 * No session token is ever written here.
 *
 * State that is missing, unparseable or structurally invalid is never repaired in place:
 * it is replaced by an empty state marked ``recovery``, which the engine resolves from the
 * server's inventory before it queues or sends anything (``engine.ts``).
 */

import { randomUUID } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { isRootIdentity, type RootIdentity } from "./boundary";
import { validRelative } from "./rules";

export interface FileRecord {
  sha256: string;
  size: number;
  mtime: string; // nanoseconds; "" forces a re-hash on the next scan
}

export interface OutboxEvent {
  event_id: string;
  seq: number;
  op: "upsert" | "delete";
  path: string;
  sha256?: string;
  size?: number;
  attempts: number;
  next_at: number; // epoch ms; 0 = send now
}

export interface FolderState {
  version: 1;
  folderId: string;
  /** The approved root as first synced (real path, device, inode); see boundary.ts. */
  root?: RootIdentity;
  sourceId: string | null;
  seq: number;
  files: Record<string, FileRecord>;
  outbox: OutboxEvent[];
  rejected: { path: string; reason: string; at: number }[];
  /** Set while sequence numbers and records cannot be trusted (state lost, or the server
   * called an event stale). Cleared only by a valid server inventory. */
  recovery?: { attempts: number; next_at: number };
}

export function emptyState(folderId: string): FolderState {
  return { version: 1, folderId, sourceId: null, seq: 0, files: {}, outbox: [], rejected: [] };
}

/** An empty state that must be rebuilt from the server's inventory. The pinned root is the
 * only thing carried over: it limits what may be read, so losing it would widen access. */
export function lostState(folderId: string, root?: RootIdentity): FolderState {
  return { ...emptyState(folderId), ...(root ? { root } : {}), recovery: { attempts: 0, next_at: 0 } };
}

const SHA256 = /^[0-9a-f]{64}$/;
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isCount(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 0;
}

export function isSha256(value: unknown): value is string {
  return typeof value === "string" && SHA256.test(value);
}

function validRecord(rel: string, value: unknown): boolean {
  return (
    validRelative(rel) &&
    isObject(value) &&
    (value.sha256 === "" || isSha256(value.sha256)) &&
    isCount(value.size) &&
    typeof value.mtime === "string"
  );
}

function validEvent(value: unknown, seq: number): value is OutboxEvent {
  return (
    isObject(value) &&
    typeof value.event_id === "string" &&
    UUID.test(value.event_id) &&
    isCount(value.seq) &&
    value.seq <= seq &&
    typeof value.path === "string" &&
    validRelative(value.path) &&
    (value.op === "delete" || (value.op === "upsert" && isSha256(value.sha256) && isCount(value.size))) &&
    isCount(value.attempts) &&
    Number.isFinite(value.next_at)
  );
}

/** Whether parsed JSON is a state this version wrote (older files lack the optional keys). */
function validState(raw: Record<string, unknown>, folderId: string): boolean {
  if (raw.version !== 1 || raw.folderId !== folderId) return false;
  if (raw.sourceId !== null && typeof raw.sourceId !== "string") return false;
  const seq = raw.seq;
  if (!isCount(seq)) return false;
  if (raw.root !== undefined && !isRootIdentity(raw.root)) return false;
  if (!isObject(raw.files) || !Object.entries(raw.files).every(([rel, r]) => validRecord(rel, r))) return false;
  const outbox: unknown = raw.outbox;
  if (!Array.isArray(outbox) || !outbox.every((e) => validEvent(e, seq))) return false;
  const events = outbox as OutboxEvent[];
  if (new Set(events.map((e) => e.path)).size !== events.length) return false;
  if (new Set(events.map((e) => e.event_id)).size !== events.length) return false;
  if (raw.rejected !== undefined && !(Array.isArray(raw.rejected) && raw.rejected.every(isObject))) return false;
  const recovery = raw.recovery;
  return recovery === undefined || (isObject(recovery) && isCount(recovery.attempts) && Number.isFinite(recovery.next_at));
}

export async function loadState(file: string, folderId: string): Promise<FolderState> {
  let raw: unknown;
  try {
    raw = JSON.parse(await readFile(file, "utf8"));
  } catch {
    return lostState(folderId);
  }
  if (!isObject(raw)) return lostState(folderId);
  if (!validState(raw, folderId)) {
    const root = raw.folderId === folderId && isRootIdentity(raw.root) ? raw.root : undefined;
    return lostState(folderId, root);
  }
  const state = raw as unknown as FolderState;
  state.rejected ??= [];
  return state;
}

export async function saveState(file: string, state: FolderState): Promise<void> {
  await mkdir(path.dirname(file), { recursive: true });
  const tmp = `${file}.${randomUUID()}.tmp`;
  await writeFile(tmp, JSON.stringify(state), { encoding: "utf8", mode: 0o600 });
  await rename(tmp, file);
}
