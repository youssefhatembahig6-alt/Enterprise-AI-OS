/**
 * Local-folder sync engine on the real filesystem (and the real recursive watcher),
 * against an in-process HTTP double of the backend's event route that applies the
 * same idempotency rules (event ids once, stale sequences ignored) and serves the same
 * inventory, tombstones included. The backend's own
 * implementation is tested in backend/tests/integration/test_m5_local_folder.py.
 *
 * Runs on Debian and Windows in CI (``desktop`` job).
 */

import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { chmod, mkdir, mkdtemp, readFile, rename, rm, symlink, unlink, writeFile } from "node:fs/promises";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { after, before, beforeEach, describe, it } from "node:test";
import { FolderSync, backoff } from "../src/sync/engine";
import { excludedFile, validRelative } from "../src/sync/rules";
import { scanFolder, type ScanResult } from "../src/sync/scan";
import { rootIdentity, type RootIdentity } from "../src/sync/boundary";
import { emptyState, loadState, saveState, type FolderState } from "../src/sync/state";
import { HttpTransport, type WireEvent } from "../src/sync/transport";

interface Applied {
  path: string;
  op: string;
  sha256?: string;
  seq: number;
}

class FakeBackend {
  server!: Server;
  url = "";
  token = "test-session";
  down = false; // refuse with 503
  dropResponse = 0; // apply the batch, then fail the response (lost reply)
  inventoryReply: { status: number; body: string } | null = null; // replaces the real inventory
  inventoryReads = 0;
  alwaysStale = false;
  seen = new Map<string, string>(); // event id -> first result
  lastSeq = new Map<string, number>();
  files = new Map<string, string>(); // path -> sha256 currently on the server
  batches: WireEvent[][] = [];
  applied: Applied[] = [];

  async start(): Promise<void> {
    this.server = createServer((req, res) => void this.handle(req, res));
    await new Promise<void>((r) => this.server.listen(0, "127.0.0.1", () => r()));
    this.url = `http://127.0.0.1:${(this.server.address() as AddressInfo).port}`;
  }

  async stop(): Promise<void> {
    await new Promise<void>((r) => this.server.close(() => r()));
  }

  reset(): void {
    this.down = false;
    this.dropResponse = 0;
    this.inventoryReply = null;
    this.inventoryReads = 0;
    this.alwaysStale = false;
    this.seen.clear();
    this.lastSeq.clear();
    this.files.clear();
    this.batches = [];
    this.applied = [];
  }

  /** Server-held history from before the state was lost. */
  hold(rel: string, content: string | null, seq: number): void {
    this.lastSeq.set(rel, seq);
    if (content === null) this.files.delete(rel);
    else this.files.set(rel, sha(content));
  }

  private items() {
    return [...this.lastSeq].map(([p, last_seq]) => {
      const sha256 = this.files.get(p) ?? null;
      return { path: p, state: sha256 ? "active" : "removed", reason: null, sha256, last_seq, document_id: null };
    });
  }

  private async handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const chunks: Buffer[] = [];
    for await (const chunk of req) chunks.push(chunk as Buffer);
    if (req.headers.authorization !== `Bearer ${this.token}`) {
      res.writeHead(401).end("{}");
      return;
    }
    if (this.down) {
      res.writeHead(503).end("{}");
      return;
    }
    if (req.method === "GET" && req.url === "/api/v1/local-folders/source-1/items") {
      this.inventoryReads += 1;
      const reply = this.inventoryReply ?? { status: 200, body: JSON.stringify(this.items()) };
      res.writeHead(reply.status, { "Content-Type": "application/json" }).end(reply.body);
      return;
    }
    const body = JSON.parse(Buffer.concat(chunks).toString("utf8")) as { events: WireEvent[] };
    this.batches.push(body.events);
    const results = body.events.map((e) => {
      const first = this.seen.get(e.event_id);
      if (first) return { event_id: e.event_id, path: e.path, result: "duplicate", first_result: first };
      const out = this.apply({ ...e, path: e.path.normalize("NFC") });
      this.seen.set(e.event_id, out.result);
      return { ...out, path: e.path };
    });
    if (this.dropResponse > 0) {
      this.dropResponse -= 1;
      req.socket.destroy(); // the server applied the batch but the reply is lost
      return;
    }
    res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify({ results }));
  }

  private apply(e: WireEvent): { event_id: string; path: string; result: string } {
    const last = this.lastSeq.get(e.path);
    if (this.alwaysStale || (last !== undefined && e.seq <= last)) {
      return { event_id: e.event_id, path: e.path, result: "stale" };
    }
    this.lastSeq.set(e.path, e.seq);
    if (e.op === "delete") {
      const had = this.files.delete(e.path);
      this.applied.push({ path: e.path, op: e.op, seq: e.seq });
      return { event_id: e.event_id, path: e.path, result: had ? "removed" : "noop" };
    }
    const data = Buffer.from(e.content_base64 ?? "", "base64");
    const sha = createHash("sha256").update(data).digest("hex");
    assert.equal(sha, e.sha256, "content matches the declared hash");
    assert.equal(data.length, e.size);
    const result = this.files.get(e.path) === sha ? "unchanged" : this.files.has(e.path) ? "updated" : "created";
    this.files.set(e.path, sha);
    this.applied.push({ path: e.path, op: e.op, sha256: sha, seq: e.seq });
    return { event_id: e.event_id, path: e.path, result };
  }
}

const sha = (content: string) => createHash("sha256").update(content).digest("hex");

const backend = new FakeBackend();
let work: string;
let root: string;
let approved: RootIdentity;
let clock = 1_000_000;

function engine(extra: Partial<ConstructorParameters<typeof FolderSync>[0]> = {}): FolderSync {
  return new FolderSync({
    folderId: "f1",
    root,
    stateFile: path.join(work, "state", "f1.json"),
    transport: new HttpTransport(backend.url, () => backend.token, 2000),
    now: () => clock,
    debounceMs: 100,
    rescanMs: 60_000,
    ...extra,
  });
}

const stateFile = () => path.join(work, "state", "f1.json");

/** A folder registered by the app: ``FolderManager.add`` writes its first, empty state. */
async function ready(sync: FolderSync): Promise<FolderSync> {
  const existing = await readFile(stateFile()).catch(() => null);
  if (!existing) await saveState(stateFile(), emptyState("f1"));
  await sync.load({ registered: !existing });
  await sync.setSource("source-1");
  return sync;
}

/** An existing folder, approved earlier, whose state file is whatever is on disk now. */
async function reopened(extra: Partial<ConstructorParameters<typeof FolderSync>[0]> = {}): Promise<FolderSync> {
  const sync = engine({ approvedRoot: approved, ...extra });
  await sync.load();
  await sync.setSource("source-1");
  return sync;
}

before(async () => backend.start());
after(async () => backend.stop());

beforeEach(async () => {
  backend.reset();
  clock = 1_000_000;
  work = await mkdtemp(path.join(os.tmpdir(), "eaios-desktop-test-"));
  root = path.join(work, "folder");
  await mkdir(root, { recursive: true });
  approved = await rootIdentity(root);
});

describe("rules and scan", () => {
  it("recurses, skips excluded, oversized, deep and symlinked entries, and uses / paths", async () => {
    await mkdir(path.join(root, "a", "b"), { recursive: true });
    await mkdir(path.join(root, ".git"), { recursive: true });
    await mkdir(path.join(root, "node_modules", "x"), { recursive: true });
    await writeFile(path.join(root, "a", "b", "deep.md"), "# deep\n");
    await writeFile(path.join(root, "top.txt"), "top\n");
    await writeFile(path.join(root, ".git", "config"), "x");
    await writeFile(path.join(root, "node_modules", "x", "i.js"), "x");
    await writeFile(path.join(root, "~$lock.md"), "x");
    await writeFile(path.join(root, "photo.png"), "x");
    await writeFile(path.join(root, "big.csv"), Buffer.alloc(10 * 1024 * 1024 + 1));
    let linked = true;
    try {
      await symlink(path.join(root, "top.txt"), path.join(root, "alias.txt"));
    } catch {
      linked = false; // Windows without symlink privilege
    }
    let deep = root;
    for (let i = 0; i < 21; i += 1) deep = path.join(deep, `d${i}`);
    await mkdir(deep, { recursive: true });
    await writeFile(path.join(deep, "too-deep.md"), "x");

    const scan = await scanFolder(await rootIdentity(root));
    assert.deepEqual([...scan.files.keys()].sort(), ["a/b/deep.md", "top.txt"]);
    const reasons = Object.fromEntries(scan.skipped.map((s) => [s.path, s.reason]));
    assert.equal(reasons[".git"], "hidden_folder");
    assert.equal(reasons["node_modules"], "dependency_or_build_folder");
    assert.equal(reasons["~$lock.md"], "temporary_or_generated_file");
    assert.equal(reasons["photo.png"], "unsupported_type");
    assert.equal(reasons["big.csv"], "too_large");
    assert.ok(Object.values(reasons).includes("too_deep"));
    if (linked) assert.equal(reasons["alias.txt"], "symlink_not_followed");
  });

  it("validates relative paths like the backend", () => {
    assert.ok(validRelative("a/b.md"));
    for (const bad of ["../x.md", "/abs.md", "C:/x.md", "a\\b.md", "a//b.md", ""]) {
      assert.equal(validRelative(bad), false, bad);
    }
    assert.equal(excludedFile("notes/report.md"), null);
    assert.equal(excludedFile("src/.env"), "hidden_file");
  });
});

describe("reconcile and flush", () => {
  it("uploads once, survives a restart without re-sending, and sends deletes", async () => {
    await writeFile(path.join(root, "a.md"), "# A\n");
    await mkdir(path.join(root, "sub"));
    await writeFile(path.join(root, "sub", "b.md"), "# B\n");
    const first = await ready(engine());
    assert.deepEqual(await first.reconcile(), { upserts: 2, deletes: 0 });
    assert.equal(await first.flush(), "ok");
    assert.deepEqual([...backend.files.keys()].sort(), ["a.md", "sub/b.md"]);

    const restarted = await ready(engine()); // same state file
    assert.deepEqual(await restarted.reconcile(), { upserts: 0, deletes: 0 });
    assert.equal(await restarted.flush(), "nothing");

    await unlink(path.join(root, "sub", "b.md")); // deleted while the app was closed
    const third = await ready(engine());
    assert.deepEqual(await third.reconcile(), { upserts: 0, deletes: 1 });
    await third.flush();
    assert.deepEqual([...backend.files.keys()], ["a.md"]);
  });

  it("ignores duplicate and no-op changes and coalesces rapid edits", async () => {
    const sync = await ready(engine());
    await writeFile(path.join(root, "a.md"), "v1");
    await sync.reconcile();
    await writeFile(path.join(root, "a.md"), "v2"); // edited again before the flush
    await sync.reconcile();
    assert.equal(sync.snapshot.outbox.length, 1, "one pending event per path");
    await sync.flush();
    assert.equal(backend.applied.length, 1);
    assert.equal(backend.applied[0]?.sha256, createHash("sha256").update("v2").digest("hex"));

    // Same bytes rewritten (an editor saving twice) and a touch: nothing to send.
    await writeFile(path.join(root, "a.md"), "v2");
    const future = new Date(Date.now() + 5000);
    const { utimes } = await import("node:fs/promises");
    await utimes(path.join(root, "a.md"), future, future);
    assert.deepEqual(await sync.reconcile(), { upserts: 0, deletes: 0 });
    assert.equal(sync.snapshot.outbox.length, 0);
  });

  it("keeps events queued while offline and backs off, then delivers them", async () => {
    const sync = await ready(engine());
    await writeFile(path.join(root, "a.md"), "offline");
    await sync.reconcile();
    backend.down = true;
    assert.equal(await sync.flush(), "retry");
    const [queued] = sync.snapshot.outbox;
    assert.equal(queued?.attempts, 1);
    assert.equal(queued?.next_at, clock + backoff(1));
    assert.equal(await sync.flush(), "waiting"); // not due yet
    // Persisted: a restart keeps the queue.
    const saved = await loadState(path.join(work, "state", "f1.json"), "f1");
    assert.equal(saved.outbox[0]?.event_id, queued?.event_id);
    backend.down = false;
    clock += backoff(1);
    assert.equal(await sync.flush(), "ok");
    assert.equal(sync.snapshot.outbox.length, 0);
    assert.equal(backend.files.size, 1);
  });

  it("re-sends a batch whose reply was lost; the server applies it once", async () => {
    const sync = await ready(engine());
    await writeFile(path.join(root, "a.md"), "once");
    await sync.reconcile();
    backend.dropResponse = 1;
    assert.equal(await sync.flush(), "retry");
    clock += backoff(1);
    assert.equal(await sync.flush(), "ok");
    assert.equal(backend.batches.length, 2);
    assert.equal(backend.batches[0]?.[0]?.event_id, backend.batches[1]?.[0]?.event_id);
    assert.equal(backend.applied.length, 1, "applied once");
  });

  it("pauses without a session and resumes after sign-in", async () => {
    let token: string | null = null;
    const sync = await ready(
      engine({ transport: new HttpTransport(backend.url, () => token, 2000) }),
    );
    await writeFile(path.join(root, "a.md"), "x");
    await sync.reconcile();
    assert.equal(await sync.flush(), "auth");
    assert.equal(sync.snapshot.outbox.length, 1);
    token = backend.token;
    assert.equal(await sync.flush(), "ok");
  });

  it("drops a queued upsert whose file changed again; the next scan sends the new bytes", async () => {
    const sync = await ready(engine());
    await writeFile(path.join(root, "a.md"), "first");
    await sync.reconcile();
    await writeFile(path.join(root, "a.md"), "second, longer");
    await sync.flush(); // queued hash no longer matches: dropped, nothing sent
    assert.equal(backend.applied.length, 0);
    await sync.reconcile();
    await sync.flush();
    assert.equal(backend.applied[0]?.sha256, createHash("sha256").update("second, longer").digest("hex"));
  });

  it("sends a stale-proof sequence: a late upsert after a delete is ignored by the server", async () => {
    const sync = await ready(engine());
    await writeFile(path.join(root, "a.md"), "x");
    await sync.reconcile();
    await sync.flush();
    const upsertSeq = backend.applied[0]?.seq ?? 0;
    await unlink(path.join(root, "a.md"));
    await sync.reconcile();
    await sync.flush();
    assert.ok((backend.lastSeq.get("a.md") ?? 0) > upsertSeq);
    assert.equal(backend.files.has("a.md"), false);
  });
});

describe("recovery after state loss", () => {
  const posixNonRoot = process.platform !== "win32" && process.getuid?.() !== 0;

  /** The server holds three files and one tombstone at sequences far above a fresh state's. */
  async function history(): Promise<void> {
    backend.hold("changed.md", "old bytes", 900);
    backend.hold("same.md", "same", 901);
    backend.hold("sub/gone.md", "was here", 950);
    backend.hold("returned.md", null, 990);
    await writeFile(path.join(root, "changed.md"), "current bytes");
    await writeFile(path.join(root, "same.md"), "same");
  }

  const converged = () => {
    assert.deepEqual(Object.fromEntries(backend.files), { "changed.md": sha("current bytes"), "same.md": sha("same") });
  };

  it("converges changed, unchanged, deleted and re-created files above the server's sequence", async () => {
    await history();
    await writeFile(path.join(root, "returned.md"), "back again");
    const sync = await reopened();
    await sync.sync();
    assert.deepEqual(Object.fromEntries(backend.files), {
      "changed.md": sha("current bytes"),
      "same.md": sha("same"),
      "returned.md": sha("back again"),
    });
    assert.deepEqual(
      backend.applied.map((e) => `${e.op} ${e.path}`).sort(),
      ["delete sub/gone.md", "upsert changed.md", "upsert returned.md"],
      "the unchanged file is not sent again",
    );
    assert.ok(backend.applied.every((e) => e.seq > 990));
    assert.equal(sync.snapshot.recovery, undefined);
    assert.equal(sync.snapshot.outbox.length, 0);

    const again = await reopened(); // the rebuilt state is an ordinary one
    assert.deepEqual(await again.reconcile(), { upserts: 0, deletes: 0 });
    assert.equal(backend.inventoryReads, 1);
  });

  const valid = (): FolderState => ({
    ...emptyState("f1"),
    sourceId: "source-1",
    seq: 3,
    files: { "same.md": { sha256: sha("same"), size: 4, mtime: "" } },
  });
  const event = { event_id: randomUUID(), seq: 3, op: "upsert", path: "a.md", sha256: sha("a"), size: 1, attempts: 0, next_at: 0 };
  const malformed: Record<string, () => unknown> = {
    "not JSON": () => "{\"version\":1,",
    "null": () => null,
    "an array": () => [],
    "an empty object": () => ({}),
    "another folder's state": () => ({ ...valid(), folderId: "f2" }),
    "an unknown version": () => ({ ...valid(), version: 2 }),
    "a never-used sequence": () => emptyState("f1"),
    "a text sequence": () => ({ ...valid(), seq: "3" }),
    "a negative sequence": () => ({ ...valid(), seq: -1 }),
    "no files": () => ({ ...valid(), files: null }),
    "a file list": () => ({ ...valid(), files: [] }),
    "a null record": () => ({ ...valid(), files: { "same.md": null } }),
    "a record with a bad hash": () => ({ ...valid(), files: { "same.md": { sha256: "x", size: 4, mtime: "" } } }),
    "a path outside the folder": () => ({ ...valid(), files: { "../x.md": { sha256: sha("x"), size: 1, mtime: "" } } }),
    "no outbox": () => ({ ...valid(), outbox: undefined }),
    "an unknown operation": () => ({ ...valid(), outbox: [{ ...event, op: "move" }] }),
    "an upsert without a hash": () => ({ ...valid(), outbox: [{ ...event, sha256: undefined }] }),
    "an event id that is no UUID": () => ({ ...valid(), outbox: [{ ...event, event_id: "1" }] }),
    "an event beyond the sequence": () => ({ ...valid(), outbox: [{ ...event, seq: 4 }] }),
    "two events for one path": () => ({ ...valid(), outbox: [event, { ...event, event_id: randomUUID() }] }),
    "rejections that are no list": () => ({ ...valid(), rejected: {} }),
    "a malformed recovery marker": () => ({ ...valid(), recovery: true }),
    "a malformed root": () => ({ ...valid(), root: { real: 5 } }),
    "another source's state": () => ({ ...valid(), sourceId: "source-0" }),
  };
  for (const [name, make] of Object.entries(malformed)) {
    it(`recovers from ${name}`, async () => {
      await history();
      const value = make();
      await mkdir(path.dirname(stateFile()), { recursive: true });
      await writeFile(stateFile(), typeof value === "string" ? value : JSON.stringify(value));
      await (await reopened()).sync();
      converged();
    });
  }

  it("loads state files written before this version without reading the inventory", async () => {
    await writeFile(path.join(root, "same.md"), "same");
    const old: Partial<FolderState> = { ...valid(), outbox: [{ ...event, op: "delete", path: "b.md" }] };
    delete old.rejected; // the oldest files had neither of these
    delete old.root;
    await mkdir(path.dirname(stateFile()), { recursive: true });
    await writeFile(stateFile(), JSON.stringify(old));
    const sync = await reopened();
    assert.equal(sync.snapshot.outbox[0]?.event_id, event.event_id);
    assert.deepEqual(await sync.reconcile(), { upserts: 0, deletes: 0 });
    assert.equal(backend.inventoryReads, 0);
  });

  const item = { path: "changed.md", state: "active", reason: null, sha256: sha("old bytes"), last_seq: 900, document_id: null };
  const failures: Record<string, { status: number; body: string }> = {
    "unavailable": { status: 503, body: "{}" },
    "not JSON": { status: 200, body: "<html>" },
    "an object": { status: 200, body: "{}" },
    "cut short": { status: 200, body: JSON.stringify([item]).slice(0, -2) },
    "missing a hash": { status: 200, body: JSON.stringify([{ ...item, sha256: null }]) },
    "missing a sequence": { status: 200, body: JSON.stringify([{ ...item, last_seq: undefined }]) },
    "in an unknown state": { status: 200, body: JSON.stringify([{ ...item, state: "archived" }]) },
    "listing a path twice": { status: 200, body: JSON.stringify([item, item]) },
    "listing an outside path": { status: 200, body: JSON.stringify([item, { ...item, path: "../x.md" }]) },
    "not found": { status: 404, body: "{}" },
  };
  for (const [name, reply] of Object.entries(failures)) {
    it(`sends nothing while the inventory is ${name}, stays pending over a restart, then converges`, async () => {
      await history();
      backend.inventoryReply = reply;
      const sync = await reopened();
      await sync.sync();
      await sync.sync(); // within the backoff: no second request
      assert.equal(backend.inventoryReads, 1);
      assert.equal(backend.batches.length, 0);
      assert.equal(sync.snapshot.outbox.length, 0);

      const restarted = await reopened();
      assert.equal(restarted.snapshot.recovery?.attempts, 1, "pending on disk");
      clock += backoff(1);
      await restarted.sync();
      assert.equal(restarted.snapshot.recovery?.attempts, 2);
      assert.equal(backend.batches.length, 0);

      backend.inventoryReply = null;
      await restarted.sync();
      assert.equal(backend.batches.length, 0, "still backing off");
      clock += backoff(2);
      await restarted.sync();
      converged();
    });
  }

  it("waits for sign-in without backing off", async () => {
    await history();
    let token: string | null = null;
    const sync = await reopened({ transport: new HttpTransport(backend.url, () => token, 2000) });
    await sync.sync();
    assert.ok(sync.snapshot.recovery);
    token = backend.token;
    await sync.sync();
    converged();
  });

  it("deletes nothing under an unreadable subtree or root, then converges once it is readable", async () => {
    await history();
    await mkdir(path.join(root, "sub"));
    await writeFile(path.join(root, "sub", "gone.md"), "was here");
    let hidden: string | null = "";
    const scan = async (approved: RootIdentity): Promise<ScanResult> => {
      const real = await scanFolder(approved);
      if (hidden === null) return real;
      const prefix = hidden;
      const files = new Map([...real.files].filter(([rel]) => prefix !== "" && !rel.startsWith(`${prefix}/`)));
      return { ...real, files, unreadable: [prefix] };
    };
    const sync = await reopened({ scan });
    await sync.sync(); // the root itself cannot be listed
    assert.equal(backend.batches.length, 0);
    hidden = "sub";
    await sync.sync();
    assert.deepEqual(backend.applied.map((e) => `${e.op} ${e.path}`), ["upsert changed.md"]);
    const restarted = await reopened({ scan }); // the server-held path is remembered
    await restarted.sync();
    assert.ok(backend.files.has("sub/gone.md"));
    await rm(path.join(root, "sub"), { recursive: true });
    hidden = null;
    await restarted.sync();
    converged();
  });

  it("deletes nothing under a directory without read permission (POSIX)", { skip: !posixNonRoot }, async () => {
    await history();
    await mkdir(path.join(root, "sub"));
    await writeFile(path.join(root, "sub", "gone.md"), "was here");
    await chmod(path.join(root, "sub"), 0o000);
    try {
      await (await reopened()).sync();
    } finally {
      await chmod(path.join(root, "sub"), 0o755);
    }
    assert.deepEqual(backend.applied.map((e) => e.op), ["upsert"]);
    assert.ok(backend.files.has("sub/gone.md"));
  });

  it("deletes nothing while the approved folder is missing", async () => {
    await history();
    await rename(root, `${root}-unplugged`);
    const sync = await reopened();
    await sync.sync();
    assert.equal(backend.batches.length, 0);
    await rename(`${root}-unplugged`, root);
    await sync.sync();
    converged();
  });

  for (const [name, replace] of Object.entries({
    "an empty mount point": async (): Promise<void> => undefined,
    "a plain replacement directory": async (): Promise<void> => {
      await writeFile(path.join(root, "foreign.md"), "someone else's");
      await writeFile(path.join(root, "changed.md"), "unrelated bytes");
    },
  })) {
    for (const [state, prepare] of Object.entries({
      "no state file": async (): Promise<void> => undefined,
      "a malformed state file": async (): Promise<void> => saveState(stateFile(), { ...valid(), seq: -1, root: await rootIdentity(root) }),
      "the empty state an older version wrote after losing it": async (): Promise<void> =>
        saveState(stateFile(), { ...emptyState("f1"), sourceId: "source-1", root: await rootIdentity(root) }),
    })) {
      it(`stays paused on ${name} with ${state} and no recorded root identity`, async () => {
        await history();
        const held = new Map(backend.files);
        await rename(root, `${root}-unplugged`);
        await mkdir(root);
        await replace();
        await prepare();
        for (let start = 0; start < 2; start += 1) {
          let detail: string | null = null;
          const sync = await reopened({ approvedRoot: undefined, onStatus: (s) => (detail = s.detail) });
          await sync.sync();
          await sync.retryNow();
          await sync.sync();
          assert.equal(detail, "folder_unconfirmed");
          assert.equal(sync.snapshot.outbox.length, 0);
        }
        assert.equal(backend.batches.length, 0, "no uploads and no deletes");
        assert.deepEqual(backend.files, held);
      });
    }
  }

  it("keeps a server-held file that exists but is beyond the file cap, and deletes one that is gone", async () => {
    await history();
    backend.hold("z-last.md", "beyond the cap", 960);
    await writeFile(path.join(root, "z-last.md"), "beyond the cap");
    let cap = 2;
    const scan = async (r: RootIdentity): Promise<ScanResult> => {
      const real = await scanFolder(r); // the same outcome as MAX_FILES, without 5,000 files
      const all = [...real.files];
      const over = all.slice(cap).map(([p]) => ({ path: p, reason: "too_many_files" as const }));
      return { ...real, files: new Map(all.slice(0, cap)), skipped: [...real.skipped, ...over] };
    };
    const sync = await reopened({ scan });
    await sync.sync();
    await sync.sync(); // and in an ordinary scan afterwards
    assert.deepEqual(
      backend.applied.map((e) => `${e.op} ${e.path}`).sort(),
      ["delete sub/gone.md", "upsert changed.md"],
    );
    assert.equal(backend.files.get("z-last.md"), sha("beyond the cap"));
    await writeFile(path.join(root, "z-last.md"), "edited, and within the cap again");
    cap = 10;
    await sync.sync();
    assert.equal(backend.files.get("z-last.md"), sha("edited, and within the cap again"));
    await unlink(path.join(root, "z-last.md"));
    cap = 2;
    await sync.sync();
    assert.equal(backend.files.has("z-last.md"), false, "a confirmed deletion still converges");
  });

  const composed = "r\u00e9sum\u00e9.md";
  const decomposed = composed.normalize("NFD");
  for (const [direction, from, to] of [
    ["decomposed to composed", decomposed, composed],
    ["composed to decomposed", composed, decomposed],
  ] as const) {
    const current = () => assert.deepEqual(Object.fromEntries(backend.files), { [composed]: sha("cv, edited") });

    it(`keeps the current bytes when a name goes from ${direction} with its upload still queued`, async () => {
      backend.hold(composed, "cv", 900);
      await writeFile(path.join(root, from), "cv, edited");
      const sync = await reopened();
      await sync.reconcile(); // recovered; the upload is queued under the old spelling
      await rename(path.join(root, from), path.join(root, to));
      await sync.sync();
      await sync.sync();
      current();
      assert.deepEqual(backend.applied.map((e) => e.op), ["upsert"]);
    });

    it(`keeps the current bytes when a name goes from ${direction} and is edited between scans`, async () => {
      backend.hold(composed, "cv", 900);
      await writeFile(path.join(root, from), "cv");
      const sync = await reopened();
      await sync.sync();
      await rename(path.join(root, from), path.join(root, to));
      await writeFile(path.join(root, to), "cv, edited");
      await sync.sync();
      await sync.sync();
      current();
      assert.deepEqual(backend.applied.map((e) => e.op), ["upsert"], "one event for the one server path");
    });

    it(`deletes nothing when a name goes from ${direction} while it is being scanned`, async () => {
      backend.hold(composed, "cv", 900);
      await writeFile(path.join(root, from), "cv, edited");
      let renamed = false;
      const scan = async (r: RootIdentity) => {
        const result = await scanFolder(r);
        if (!renamed) await rename(path.join(root, from), path.join(root, to));
        renamed = true;
        return result;
      };
      const sync = await reopened({ scan });
      await sync.sync();
      await sync.sync();
      current();
      assert.ok(backend.applied.every((e) => e.op === "upsert"));
      await unlink(path.join(root, to));
      await sync.sync();
      assert.equal(backend.files.size, 0, "a real deletion still converges");
    });
  }

  it("repairs a state file whose records and queue hold both spellings of one name", async () => {
    backend.hold(composed, "cv", 2);
    await writeFile(path.join(root, decomposed), "cv");
    await mkdir(path.dirname(stateFile()), { recursive: true });
    await writeFile(
      stateFile(),
      JSON.stringify({
        ...valid(),
        files: { [decomposed]: { sha256: sha("cv"), size: 2, mtime: "" } },
        outbox: [{ event_id: randomUUID(), seq: 3, op: "delete", path: composed, attempts: 0, next_at: 0 }],
      }),
    );
    const sync = await reopened();
    await sync.sync();
    assert.deepEqual(Object.fromEntries(backend.files), { [composed]: sha("cv") });
    assert.ok(backend.applied.every((e) => e.op === "upsert"));
  });

  it("matches a decomposed file name on disk with the server's composed one", async () => {
    const onDisk = "résumé.md";
    backend.hold(onDisk.normalize("NFC"), "cv", 900);
    await writeFile(path.join(root, onDisk), "cv");
    const sync = await reopened();
    await sync.sync();
    assert.equal(backend.batches.length, 0, "neither deleted nor uploaded again");
    await writeFile(path.join(root, onDisk), "cv, edited");
    await sync.sync();
    assert.deepEqual(Object.fromEntries(backend.files), { [onDisk.normalize("NFC")]: sha("cv, edited") });
  });
});

describe("stale results", () => {
  /** A synced file, after which the server's sequence is ahead of the local one. */
  async function behind(): Promise<FolderSync> {
    const sync = await ready(engine());
    await writeFile(path.join(root, "a.md"), "v1");
    await writeFile(path.join(root, "b.md"), "b");
    await sync.sync();
    backend.hold("a.md", "v1", 70);
    backend.hold("b.md", "b", 71);
    return sync;
  }

  it("re-sends a needed update and delete with a fresh sequence and event id", async () => {
    const sync = await behind();
    await writeFile(path.join(root, "a.md"), "v2, edited");
    await unlink(path.join(root, "b.md"));
    await sync.sync();
    assert.deepEqual(Object.fromEntries(backend.files), { "a.md": sha("v2, edited") });
    const [stale, fresh] = backend.batches.slice(-2);
    assert.ok(stale?.every((e) => e.seq <= 71) && fresh?.every((e) => e.seq > 71));
    assert.ok(fresh?.every((e) => !stale?.some((s) => s.event_id === e.event_id)));
    assert.equal(sync.snapshot.outbox.length, 0);
    assert.equal(sync.snapshot.recovery, undefined);
  });

  it("recovers when a replayed event id was stale the first time", async () => {
    const sync = await behind();
    await writeFile(path.join(root, "a.md"), "v2, edited");
    await sync.reconcile();
    backend.dropResponse = 1; // judged stale, but the reply is lost
    assert.equal(await sync.flush(), "retry");
    clock += backoff(1);
    await sync.sync(); // the replay answers duplicate, first_result stale
    assert.equal(backend.files.get("a.md"), sha("v2, edited"));
    assert.equal(sync.snapshot.outbox.length, 0);
  });

  it("sends nothing more when the server already holds the current bytes", async () => {
    const sync = await behind();
    await writeFile(path.join(root, "a.md"), "v2, edited");
    backend.hold("a.md", "v2, edited", 80);
    const before = backend.batches.length;
    await sync.sync();
    assert.equal(backend.batches.length, before + 1, "only the stale attempt");
    assert.equal(sync.snapshot.recovery, undefined);
  });

  it("keeps a stale recovery pending across a restart", async () => {
    const sync = await behind();
    await writeFile(path.join(root, "a.md"), "v2, edited");
    await sync.reconcile();
    await sync.flush();
    const restarted = await reopened();
    assert.ok(restarted.snapshot.recovery);
    await restarted.sync();
    assert.equal(backend.files.get("a.md"), sha("v2, edited"));
  });

  it("backs off when the server keeps answering stale", async () => {
    const sync = await behind();
    await writeFile(path.join(root, "a.md"), "v2, edited");
    backend.alwaysStale = true;
    const before = backend.batches.length;
    for (let i = 0; i < 10; i += 1) await sync.sync();
    assert.equal(backend.batches.length - before, 2, "one immediate retry, then waiting");
    for (let round = 1; round <= 12; round += 1) {
      clock += backoff(round) - 1;
      await sync.sync();
      assert.equal(backend.batches.length - before, 1 + round, "not before the backoff");
      clock += 1;
      await sync.sync();
      assert.equal(backend.batches.length - before, 2 + round);
    }
    backend.alwaysStale = false;
    clock += backoff(99);
    await sync.sync();
    assert.equal(backend.files.get("a.md"), sha("v2, edited"));
    assert.equal(sync.snapshot.recovery, undefined);
  });
});

describe("watcher", () => {
  it("picks up changes through the recursive watcher (or the periodic rescan)", async () => {
    const sync = await ready(engine({ now: Date.now, rescanMs: 1500 }));
    sync.start();
    try {
      await mkdir(path.join(root, "nested", "deeper"), { recursive: true });
      await writeFile(path.join(root, "nested", "deeper", `${randomUUID()}.md`), "# watched\n");
      const deadline = Date.now() + 10_000;
      while (Date.now() < deadline && backend.files.size === 0) {
        await new Promise((r) => setTimeout(r, 100));
      }
      assert.equal(backend.files.size, 1, `watcher recursive=${sync.watcherMode.recursive}`);
    } finally {
      await sync.stop();
      await rm(work, { recursive: true, force: true });
    }
  });

  // No rescan within the test: only the watcher can report these changes.
  const watched = async (body: (sync: FolderSync, until: (done: () => boolean) => Promise<void>) => Promise<void>) => {
    const uncaught: unknown[] = [];
    const onUncaught = (err: unknown) => uncaught.push(err);
    process.on("uncaughtException", onUncaught);
    const sync = await ready(engine({ now: Date.now, rescanMs: 600_000, debounceMs: 50 }));
    const until = async (done: () => boolean) => {
      const deadline = Date.now() + 10_000;
      while (!done()) {
        assert.ok(Date.now() < deadline, `not reported by the watcher; server has ${[...backend.files.keys()].join(", ")}`);
        await new Promise((r) => setTimeout(r, 50));
      }
    };
    try {
      sync.start();
      await body(sync, until);
      assert.deepEqual(uncaught, []);
    } finally {
      process.off("uncaughtException", onUncaught);
      await sync.stop();
      await rm(work, { recursive: true, force: true });
    }
  };

  it("reports changes in new, renamed and recreated directories", async () => {
    await watched(async (_sync, until) => {
      await mkdir(path.join(root, "a", "b"), { recursive: true });
      await writeFile(path.join(root, "a", "b", "one.md"), "# One\n");
      await until(() => backend.files.has("a/b/one.md"));
      await writeFile(path.join(root, "a", "b", "two.md"), "# Two\n");
      await until(() => backend.files.has("a/b/two.md"));

      await rename(path.join(root, "a"), path.join(root, "c"));
      await until(() => backend.files.has("c/b/two.md") && !backend.files.has("a/b/two.md"));
      await writeFile(path.join(root, "c", "b", "three.md"), "# Three\n");
      await until(() => backend.files.has("c/b/three.md"));

      await rm(path.join(root, "c", "b"), { recursive: true });
      await mkdir(path.join(root, "c", "b"));
      await until(() => !backend.files.has("c/b/three.md"));
      await writeFile(path.join(root, "c", "b", "four.md"), "# Four\n");
      await until(() => backend.files.has("c/b/four.md"));
    });
  });

  const denied = process.platform === "win32" || process.getuid?.() === 0;
  it("survives a watched directory that becomes unreadable", { skip: denied && "needs POSIX permissions and a normal user" }, async () => {
    await mkdir(path.join(root, "projects", "deep"), { recursive: true });
    await writeFile(path.join(root, "projects", "notes.md"), "# Notes\n");
    await writeFile(path.join(root, "projects", "deep", "plan.md"), "# Plan\n");
    await watched(async (sync, until) => {
      await until(() => backend.files.size === 2);
      await chmod(path.join(root, "projects"), 0o000);
      try {
        await new Promise((r) => setTimeout(r, 400));
        await sync.sync();
        assert.equal(backend.files.size, 2);
      } finally {
        await chmod(path.join(root, "projects"), 0o755);
      }
      await new Promise((r) => setTimeout(r, 400));
      await writeFile(path.join(root, "projects", "deep", "plan.md"), "# Plan, changed\n");
      await until(() => backend.files.get("projects/deep/plan.md") === sha("# Plan, changed\n"));
    });
  });
});
