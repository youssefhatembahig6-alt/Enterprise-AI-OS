/**
 * Local-folder sync engine (M5, ADR 0503). One instance per watched folder.
 *
 * reconcile(): scan -> compare with the durable state -> enqueue upsert/delete events.
 *   A file is hashed only when its size or mtime changed, and enqueued only when its
 *   SHA-256 changed, so duplicate or spurious watcher events (editors that write
 *   twice, touch, rename-then-write) produce no event. A newer event for a path
 *   replaces an unsent older one; sequence numbers only increase.
 * flush(): send queued events in batches. The backend applies each event id once, so
 *   a batch whose response was lost is safely re-sent. Network errors, timeouts, 429
 *   and 5xx keep the events queued with exponential backoff (offline retry); 401
 *   pauses until the user signs in again; 404 means the folder is gone.
 * recovery: when the durable state was lost, or the server called an event stale, the
 *   local sequence and records prove nothing. Nothing is queued or sent until the server's
 *   inventory is read; it then becomes the records the next scan is compared with, and
 *   the sequence continues above its highest. Uploads, deletes and the unreadable rule
 *   are the ordinary ones above. Old queued events are discarded, so whatever is still
 *   needed goes out with a fresh sequence and event id.
 *   Without a trusted root identity the folder stays paused (``folder_unconfirmed``) until
 *   its owner approves it again: an empty mount point would otherwise read as deletions.
 * start(): a watcher on the whole tree (``watch.ts``), debounced, plus a
 *   periodic full rescan (watchers can drop events, and deletes made while the app
 *   was closed are found by the first rescan).
 */

import { createHash, randomUUID } from "node:crypto";
import { canonicalPath, MAX_FILE_BYTES, validRelative } from "./rules";
import { ApprovedRootError, assertApprovedRoot, OutsideFolder, readInside, rootIdentity, sameRoot, type RootIdentity } from "./boundary";
import { isGone, scanFolder, under, type FileStat, type ScanResult } from "./scan";
import { loadState, lostState, saveState, type FileRecord, type FolderState, type OutboxEvent } from "./state";
import type { EventResult, InventoryItem, SendOutcome, Transport, WireEvent } from "./transport";
import { TreeWatcher } from "./watch";

export type SyncPhase = "idle" | "syncing" | "offline" | "signed_out" | "folder_gone" | "error";

export interface SyncStatus {
  folderId: string;
  phase: SyncPhase;
  pending: number;
  skipped: number;
  /** Directories or files that exist but could not be read in the last scan (retried). */
  unreadable: number;
  rejected: number;
  lastSyncAt: number | null;
  detail: string | null;
}

export interface EngineOptions {
  folderId: string;
  root: string;
  /** Root identity recorded outside the state file when the folder was approved. It takes
   * precedence over the state's copy, so losing the state cannot re-approve another folder. */
  approvedRoot?: RootIdentity;
  stateFile: string;
  transport: Transport;
  now?: () => number;
  debounceMs?: number;
  rescanMs?: number;
  batchEvents?: number;
  batchBytes?: number;
  onStatus?: (status: SyncStatus) => void;
  /** Test seam: replaces the file-system scan. */
  scan?: (root: RootIdentity, onDirectory?: (dir: string) => void) => Promise<ScanResult>;
}

const BACKOFF_BASE_MS = 1000;
// A file modified this recently is always re-hashed: a second write of the same size
// inside the file system's timestamp granularity would otherwise look unchanged
// (the "racy timestamp" problem; Git handles it the same way).
const RACY_WINDOW_MS = 2000;
const BACKOFF_MAX_MS = 5 * 60 * 1000;

export function backoff(attempts: number): number {
  return Math.min(BACKOFF_MAX_MS, BACKOFF_BASE_MS * 2 ** Math.max(0, attempts - 1));
}

/** One file per server path, read by its spelling on disk. If a folder holds both spellings
 * of a name, the canonical one is used, so the two never compete for the server's item. */
function byServerPath(scan: ScanResult): Map<string, { rel: string; stat: FileStat }> {
  const present = new Map<string, { rel: string; stat: FileStat }>();
  for (const [rel, stat] of scan.files) {
    const name = canonicalPath(rel);
    if (validRelative(name) && (rel === name || !present.has(name))) present.set(name, { rel, stat });
  }
  return present;
}

function isStale(r: EventResult): boolean {
  return r.result === "stale" || (r.result === "duplicate" && r.first_result === "stale");
}

export class FolderSync {
  private state!: FolderState;
  private readonly now: () => number;
  private skipped = 0;
  private unreadable = 0;
  private phase: SyncPhase = "idle";
  private detail: string | null = null;
  private lastSyncAt: number | null = null;
  private chain: Promise<unknown> = Promise.resolve();
  private watcher: TreeWatcher | null = null;
  private debounce: NodeJS.Timeout | null = null;
  private timer: NodeJS.Timeout | null = null;
  private stopped = false;
  /** Consecutive recoveries caused by stale results; the first retries at once, then backoff. */
  private staleRounds = 0;
  readonly watcherMode: { recursive: boolean } = { recursive: false };

  constructor(private readonly opts: EngineOptions) {
    this.now = opts.now ?? Date.now;
  }

  get snapshot(): FolderState {
    return this.state;
  }

  /** ``registered``: the folder was registered just now, so the server holds nothing yet and
   * the first sync may pin its root. Any other folder needs a root identity recorded earlier,
   * whatever its sequence: without one, its records may describe a different directory. */
  async load(options: { registered?: boolean } = {}): Promise<void> {
    this.state = await loadState(this.opts.stateFile, this.opts.folderId);
    if (this.state.seq === 0 && !options.registered) {
      this.state.recovery ??= { attempts: 0, next_at: 0 };
      // Older versions replaced a lost state by an empty one and pinned whatever was there.
      delete this.state.root;
    }
    if (this.opts.approvedRoot) this.state.root = this.opts.approvedRoot;
    if (!this.state.root && !options.registered) {
      this.state.recovery ??= { attempts: 0, next_at: 0 };
      // On disk before any approval, so that the inventory is read first even if the app
      // stops right after the owner approves.
      await this.persist();
    }
  }

  /** No trusted root identity is recorded for this existing folder: only its owner can tell
   * whether the directory there now is the approved one (``FolderManager.reapprove``). */
  get needsApproval(): boolean {
    return Boolean(this.state.recovery && !this.state.root);
  }

  setSource(sourceId: string): Promise<void> {
    return this.serial(async () => {
      // Records made for another source say nothing about this one.
      if (this.state.sourceId !== null && this.state.sourceId !== sourceId) {
        this.state = { ...lostState(this.opts.folderId), root: this.opts.approvedRoot };
      }
      this.state.sourceId = sourceId;
      await this.persist();
    });
  }

  /** Serialise reconcile and flush so the outbox is never mutated concurrently. */
  private serial<T>(task: () => Promise<T>): Promise<T> {
    const next = this.chain.then(task, task);
    this.chain = next.catch(() => undefined);
    return next;
  }

  private persist(): Promise<void> {
    return saveState(this.opts.stateFile, this.state);
  }

  private emit(): void {
    this.opts.onStatus?.({
      folderId: this.opts.folderId,
      phase: this.phase,
      pending: this.state?.outbox.length ?? 0,
      skipped: this.skipped,
      unreadable: this.unreadable,
      rejected: this.state?.rejected.length ?? 0,
      lastSyncAt: this.lastSyncAt,
      detail: this.detail,
    });
  }

  private enqueue(event: Omit<OutboxEvent, "event_id" | "seq" | "attempts" | "next_at">): void {
    // A newer state of the same path supersedes an unsent older event.
    this.state.outbox = this.state.outbox.filter((e) => e.path !== event.path);
    this.state.seq += 1;
    this.state.outbox.push({
      ...event,
      event_id: randomUUID(),
      seq: this.state.seq,
      attempts: 0,
      next_at: 0,
    });
  }

  /** The approved root, if it still resolves to the folder first synced. Sets the
   * phase and returns null when it is unavailable or has changed (nothing is read or
   * deleted then). */
  private async checkedRoot(): Promise<RootIdentity | null> {
    let current: RootIdentity;
    try {
      current = await rootIdentity(this.opts.root);
    } catch (err) {
      this.phase = "error";
      this.detail = err instanceof OutsideFolder ? "folder_changed" : isGone(err) ? "folder_unavailable" : "folder_unreadable";
      return null;
    }
    if (this.needsApproval) {
      this.phase = "error";
      this.detail = "folder_unconfirmed";
      return null;
    }
    if (!this.state.root) {
      this.state.root = current;
      await this.persist();
    } else if (!sameRoot(this.state.root, current)) {
      this.phase = "error";
      this.detail = "folder_changed"; // replaced by a link/junction or moved: never followed
      return null;
    }
    return current;
  }

  /** Resolve a pending recovery from the server's inventory. Returns false, changing no
   * record and queueing nothing, until a complete and valid inventory has been read. */
  private async recover(): Promise<boolean> {
    const pending = this.state.recovery;
    if (!pending) return true;
    const sourceId = this.state.sourceId;
    if (!sourceId || pending.next_at > this.now()) return false;
    this.phase = "syncing";
    this.emit();
    const outcome = await this.opts.transport.inventory(sourceId);
    if (this.stopped) return false;
    if (outcome.kind === "ok") {
      this.adopt(outcome.items);
      this.phase = "idle";
      this.detail = null;
      await this.persist();
      return true;
    }
    if (outcome.kind === "auth") {
      this.phase = "signed_out";
      this.detail = "Sign in to resume syncing.";
    } else {
      const attempts = pending.attempts + 1;
      this.state.recovery = { attempts, next_at: this.now() + backoff(attempts) };
      if (outcome.kind === "retry") {
        this.phase = "offline";
        this.detail = outcome.reason;
      } else if (outcome.kind === "gone") {
        this.phase = "folder_gone";
        this.detail = "The folder was removed on the server.";
      } else {
        this.phase = "error";
        this.detail = outcome.code;
      }
    }
    await this.persist();
    return false;
  }

  /** Make the server's inventory the records the next scan is compared with. Tombstones
   * only raise the sequence; every other path the server holds gets a record. */
  private adopt(items: InventoryItem[]): void {
    const local = new Map(Object.entries(this.state.files));
    let seq = this.state.seq;
    const files: [string, FileRecord][] = [];
    for (const item of items) {
      seq = Math.max(seq, item.last_seq ?? 0);
      if (item.state === "removed") continue;
      const sha256 = item.state === "active" ? (item.sha256 ?? "") : "";
      const name = canonicalPath(item.path);
      const known = local.get(name);
      // An empty mtime forces a re-hash; a record the server confirms needs none.
      const record = known && sha256 && known.sha256 === sha256 ? known : { sha256, size: 0, mtime: "" };
      files.push([name, record]);
    }
    this.state.files = Object.fromEntries(files);
    this.state.seq = seq;
    this.state.outbox = [];
    delete this.state.recovery;
  }

  /** The server called an event stale: its sequence for that path is ahead of ours. */
  private requireRecovery(): void {
    this.staleRounds += 1;
    const wait = this.staleRounds === 1 ? 0 : backoff(this.staleRounds - 1);
    this.state.recovery = { attempts: 0, next_at: wait ? this.now() + wait : 0 };
    if (wait) {
      this.phase = "error";
      this.detail = "updates_out_of_order";
    }
  }

  private reportRootError(error: unknown): void {
    if (!(error instanceof ApprovedRootError)) throw error;
    this.phase = "error";
    this.detail = error.reason;
    this.emit();
  }

  reconcile(): Promise<{ upserts: number; deletes: number }> {
    return this.serial(async () => {
      const root = await this.checkedRoot();
      if (!root) {
        this.emit();
        return { upserts: 0, deletes: 0 };
      }
      if (!(await this.recover())) {
        this.emit();
        return { upserts: 0, deletes: 0 };
      }
      let scan: ScanResult;
      let present: ReturnType<typeof byServerPath>;
      const updates = new Map<string, { record: FileRecord; changed: boolean }>();
      const missing = new Set<string>();
      const unreadable: string[] = [];
      const wall = Date.now();
      try {
        const visited = new Set<string>();
        scan = await (this.opts.scan ?? scanFolder)(root, (dir) => {
          visited.add(dir);
          this.watcher?.add(dir);
        });
        this.watcher?.keep(visited);
        unreadable.push(...scan.unreadable);
        present = byServerPath(scan);
        for (const [name, { rel, stat }] of present) {
          const known = this.state.files[name];
          const racy = stat.mtimeMs > wall - RACY_WINDOW_MS;
          if (known && !racy && known.size === stat.size && known.mtime === stat.mtime) continue;
          try {
            const data = await readInside(root, rel, MAX_FILE_BYTES);
            const sha = createHash("sha256").update(data).digest("hex");
            updates.set(name, {
              record: { sha256: sha, size: data.length, mtime: racy ? "" : stat.mtime },
              changed: known?.sha256 !== sha,
            });
          } catch (err) {
            if (err instanceof ApprovedRootError) throw err;
            // A name with two spellings may have been renamed from one to the other since it
            // was listed: only the next scan can tell whether it is gone.
            const respelled = isGone(err) && name.normalize("NFD") !== name;
            if ((err instanceof OutsideFolder || isGone(err)) && !respelled) missing.add(name);
            else unreadable.push(rel);
          }
        }
        // Commit a scan as one unit. A changed root invalidates provisional file records
        // and absence decisions, including scans that have no files to open for hashing.
        await assertApprovedRoot(root);
      } catch (err) {
        this.reportRootError(err);
        return { upserts: 0, deletes: 0 };
      }
      this.skipped = scan.skipped.length;
      let upserts = 0;
      const onDisk = (name: string) => {
        const rel = present.get(name)?.rel ?? name;
        return rel === name ? undefined : rel;
      };
      for (const [name, { record, changed }] of updates) {
        this.state.files[name] = record;
        if (changed) {
          this.enqueue({ op: "upsert", path: name, disk: onDisk(name), sha256: record.sha256, size: record.size });
          upserts += 1;
        }
      }
      // An upload queued earlier is read by the spelling the file has now.
      for (const event of this.state.outbox) {
        if (event.op === "upsert" && present.has(event.path)) event.disk = onDisk(event.path);
      }
      // A file is deleted only when the scan confirmed it is gone (or is no longer inside the
      // folder). Anything under an unreadable directory keeps its record, and so does a file
      // that is there but was left out because the folder holds too many.
      const overCap = new Set(
        scan.skipped.filter((s) => s.reason === "too_many_files").map((s) => canonicalPath(s.path)),
      );
      const blocked = unreadable.map(canonicalPath);
      const kept = (name: string) =>
        (present.has(name) && !missing.has(name)) || overCap.has(name) || blocked.some((u) => under(name, u));
      const gone = Object.keys(this.state.files).filter((rel) => !kept(rel));
      this.state.files = Object.fromEntries(Object.entries(this.state.files).filter(([rel]) => kept(rel)));
      for (const rel of gone) {
        this.enqueue({ op: "delete", path: rel });
      }
      if (!this.state.outbox.length) this.staleRounds = 0; // the server already agrees
      this.unreadable = unreadable.length;
      if (unreadable.length) {
        this.phase = "error";
        this.detail = `unreadable: ${unreadable.slice(0, 5).join(", ")}${unreadable.length > 5 ? ", ..." : ""}`;
      } else if (this.detail?.startsWith("unreadable") || this.detail?.startsWith("folder_")) {
        this.phase = "idle";
        this.detail = null;
      }
      await this.persist();
      this.emit();
      return { upserts, deletes: gone.length };
    });
  }

  flush(): Promise<SendOutcome["kind"] | "nothing" | "waiting"> {
    return this.serial(async () => {
      const sourceId = this.state.sourceId;
      if (!sourceId) return "waiting";
      const root = await this.checkedRoot();
      if (!root) {
        this.emit();
        return "waiting";
      }
      // Until the inventory is read, queued sequences are unproven: hold them.
      if (this.state.recovery) return "waiting";
      let last: SendOutcome["kind"] | "nothing" | "waiting" = "nothing";
      for (;;) {
        const due = this.state.outbox.filter((e) => e.next_at <= this.now());
        if (!due.length) {
          if (this.state.outbox.length) last = "waiting";
          break;
        }
        let batch;
        try {
          batch = await this.batch(due, root);
          await assertApprovedRoot(root);
        } catch (err) {
          this.reportRootError(err);
          return "waiting";
        }
        if (this.stopped) return "waiting";
        const { wire, sent, dropped, deferred } = batch;
        for (const event of deferred) {
          event.attempts += 1; // unreadable right now (locked, denied): keep and retry
          event.next_at = this.now() + backoff(event.attempts);
        }
        for (const event of dropped) {
          this.state.outbox = this.state.outbox.filter((e) => e.event_id !== event.event_id);
          // The file changed after it was queued: forget its record so the next scan
          // re-hashes it and queues its current bytes (or a delete if it is gone).
          const record = this.state.files[event.path];
          if (record) this.state.files[event.path] = { ...record, mtime: "", sha256: "" };
        }
        if (!wire.length) {
          await this.persist();
          if (deferred.length) break;
          continue;
        }
        this.phase = "syncing";
        this.emit();
        const outcome = await this.opts.transport.send(sourceId, wire);
        last = outcome.kind;
        if (outcome.kind === "ok") {
          const acked = new Set(outcome.results.map((r) => r.event_id));
          for (const r of outcome.results) {
            if (r.result === "rejected") {
              this.state.rejected.push({ path: r.path, reason: r.reason ?? "rejected", at: this.now() });
              this.state.rejected = this.state.rejected.slice(-50);
            }
          }
          const before = this.state.outbox.length;
          this.state.outbox = this.state.outbox.filter((e) => !acked.has(e.event_id));
          if (this.state.outbox.length === before) {
            this.phase = "error"; // nothing acknowledged: do not spin
            this.detail = "no_events_acknowledged";
            await this.persist();
            break;
          }
          if (outcome.results.some(isStale)) {
            this.requireRecovery(); // the rest of the queue is rebuilt after the inventory
            await this.persist();
            break;
          }
          if (!this.state.outbox.length) this.staleRounds = 0;
          // An unreadable subtree stays reported (and retried) until a scan reads it.
          this.phase = this.unreadable ? "error" : "idle";
          if (!this.unreadable) this.detail = null;
          this.lastSyncAt = this.now();
          await this.persist();
          continue;
        }
        if (outcome.kind === "retry") {
          for (const event of sent) {
            event.attempts += 1;
            event.next_at = this.now() + backoff(event.attempts);
          }
          this.phase = "offline";
          this.detail = outcome.reason;
        } else if (outcome.kind === "auth") {
          this.phase = "signed_out";
          this.detail = "Sign in to resume syncing.";
        } else if (outcome.kind === "gone") {
          this.phase = "folder_gone";
          this.detail = "The folder was removed on the server.";
        } else {
          this.phase = "error";
          this.detail = outcome.code;
          for (const event of sent) {
            event.attempts += 1;
            event.next_at = this.now() + backoff(event.attempts);
          }
        }
        await this.persist();
        break;
      }
      this.emit();
      return last;
    });
  }

  /** Build one batch from due events. Content is read now and must still match the
   * queued SHA-256; otherwise the event is dropped (the file changed again or was
   * deleted, and the next reconcile enqueues its current state). */
  private async batch(
    due: OutboxEvent[],
    root: RootIdentity,
  ): Promise<{ wire: WireEvent[]; sent: OutboxEvent[]; dropped: OutboxEvent[]; deferred: OutboxEvent[] }> {
    const max = this.opts.batchEvents ?? 20;
    const budget = this.opts.batchBytes ?? 8 * 1024 * 1024;
    const wire: WireEvent[] = [];
    const sent: OutboxEvent[] = [];
    const dropped: OutboxEvent[] = [];
    const deferred: OutboxEvent[] = [];
    let bytes = 0;
    for (const event of due) {
      if (wire.length >= max) break;
      if (event.op === "delete") {
        wire.push({ event_id: event.event_id, seq: event.seq, op: "delete", path: event.path });
        sent.push(event);
        continue;
      }
      let data: Buffer;
      try {
        data = await readInside(root, event.disk ?? event.path, MAX_FILE_BYTES);
      } catch (err) {
        if (err instanceof ApprovedRootError) throw err;
        if (err instanceof OutsideFolder || isGone(err)) dropped.push(event);
        else deferred.push(event);
        continue;
      }
      if (createHash("sha256").update(data).digest("hex") !== event.sha256) {
        dropped.push(event);
        continue;
      }
      if (wire.length && bytes + data.length > budget) break;
      bytes += data.length;
      wire.push({
        event_id: event.event_id,
        seq: event.seq,
        op: "upsert",
        path: event.path,
        sha256: event.sha256,
        size: data.length,
        content_base64: data.toString("base64"),
      });
      sent.push(event);
    }
    return { wire, sent, dropped, deferred };
  }

  /** Make every queued event due now (the owner signed in again: retry at once instead
   * of waiting out a backoff that started while signed out or offline). */
  retryNow(): Promise<void> {
    return this.serial(async () => {
      for (const event of this.state.outbox) event.next_at = 0;
      if (this.state.recovery) this.state.recovery.next_at = 0;
      await this.persist();
    });
  }

  /** Reconcile then flush; once more if a stale result made a recovery due at once. Later
   * rounds wait for their backoff, so a server that keeps saying stale is never hammered. */
  async sync(): Promise<void> {
    for (let round = 0; round < 2 && !this.stopped; round += 1) {
      await this.reconcile();
      if (this.stopped) return;
      await this.flush();
      if (!this.state.recovery || this.staleRounds !== 1 || this.state.recovery.next_at > this.now()) return;
    }
  }

  start(options: { retryNow?: boolean } = {}): void {
    this.stopped = false;
    if (options.retryNow) void this.retryNow();
    const trigger = () => {
      if (this.debounce) clearTimeout(this.debounce);
      this.debounce = setTimeout(() => void this.sync().catch(() => undefined), this.opts.debounceMs ?? 400);
    };
    try {
      this.watcher = new TreeWatcher(this.opts.root, trigger);
      this.watcherMode.recursive = true;
    } catch {
      // The root cannot be watched: rely on periodic rescans.
      this.watcher = null;
    }
    const tick = () => void this.sync().catch(() => undefined);
    this.timer = setInterval(tick, this.opts.rescanMs ?? 60_000);
    tick();
  }

  async stop(): Promise<void> {
    this.stopped = true;
    this.watcher?.close();
    this.watcher = null;
    if (this.debounce) clearTimeout(this.debounce);
    if (this.timer) clearInterval(this.timer);
    await this.chain;
  }
}
