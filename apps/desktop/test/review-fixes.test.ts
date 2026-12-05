/**
 * Regression tests for the PR #8 desktop review findings:
 *   P1 folder boundary (links, junctions, swaps, a replaced root),
 *   P1 account isolation of folders, watchers and queues,
 *   P2 unreadable folders keep their records,
 *   P2 removal from the organization is durable and retried.
 * Real filesystem; the server is an in-memory double that enforces folder ownership.
 * Directory links use the "junction" type, which Windows creates without privileges
 * (on Linux and macOS it is an ordinary directory symlink), so CI exercises junctions.
 */

import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { chmod, mkdir, mkdtemp, readFile, rename, rm, symlink, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, it } from "node:test";
import { FolderManager, FolderNotFound, type FolderToConfirm } from "../src/folders";
import { ApprovedRootError, OutsideFolder, readInside, rootIdentity, type RootIdentity } from "../src/sync/boundary";
import { FolderSync } from "../src/sync/engine";
import { scanFolder, type ScanResult } from "../src/sync/scan";
import { emptyState, saveState } from "../src/sync/state";
import type { DeleteOutcome, InventoryOutcome, Owner, SendOutcome, Transport, WireEvent } from "../src/sync/transport";

const posixNonRoot = process.platform !== "win32" && process.getuid?.() !== 0;

// -- in-memory server -------------------------------------------------------------------

class Server {
  accounts = new Map<string, Owner>(); // token -> owner
  folders = new Map<string, { owner: string; files: Map<string, string>; seqs: Map<string, number> }>();
  calls: ("inventory" | "send")[] = [];
  inventories: { token: string | null; sourceId: string }[] = [];
  sends: { token: string | null; sourceId: string; events: WireEvent[] }[] = [];
  down = false;
  deleteFails = 0;
  identityGate = new Map<string, () => Promise<void>>();

  account(name: string): string {
    const token = `token-${name}-${randomUUID()}`;
    this.accounts.set(token, { tenantId: "tenant-1", userId: `user-${name}` });
    return token;
  }

  private ownerOf(token: string | null): Owner | null {
    return token ? (this.accounts.get(token) ?? null) : null;
  }

  transport(token: () => string | null): Transport {
    const owner = () => this.ownerOf(token());
    return {
      send: async (sourceId: string, events: WireEvent[]): Promise<SendOutcome> => {
        this.calls.push("send");
        this.sends.push({ token: token(), sourceId, events });
        const who = owner();
        if (!who) return { kind: "auth" };
        if (this.down) return { kind: "retry", reason: "down" };
        const folder = this.folders.get(sourceId);
        if (!folder || folder.owner !== who.userId) return { kind: "gone" };
        const results = events.map((e) => {
          if (e.seq <= (folder.seqs.get(e.path) ?? -1)) return { event_id: e.event_id, path: e.path, result: "stale" };
          folder.seqs.set(e.path, e.seq);
          if (e.op === "delete") folder.files.delete(e.path);
          else folder.files.set(e.path, e.sha256 ?? "");
          return { event_id: e.event_id, path: e.path, result: "applied" };
        });
        return { kind: "ok", results };
      },
      inventory: async (sourceId: string): Promise<InventoryOutcome> => {
        this.calls.push("inventory");
        this.inventories.push({ token: token(), sourceId });
        const who = owner();
        if (!who) return { kind: "auth" };
        if (this.down) return { kind: "retry", reason: "down" };
        const folder = this.folders.get(sourceId);
        if (!folder || folder.owner !== who.userId) return { kind: "gone" };
        const items = [...folder.seqs].map(([p, last_seq]) => {
          const sha256 = folder.files.get(p) ?? null;
          return { path: p, state: sha256 ? "active" : "removed", sha256, last_seq };
        });
        return { kind: "ok", items };
      },
      register: async (folderId: string, name: string) => {
        const who = owner();
        if (!who) throw new Error("auth");
        const source_id = randomUUID();
        this.folders.set(source_id, { owner: who.userId, files: new Map(), seqs: new Map() });
        return { source_id, folder_id: folderId, name, shared_groups: [] };
      },
      identity: async () => {
        const pending = this.identityGate.get(token() ?? "");
        if (pending) await pending();
        const who = owner();
        if (!who) throw new Error("auth");
        return who;
      },
      ownedSources: async () => {
        const who = owner();
        return [...this.folders].filter(([, f]) => f.owner === who?.userId).map(([id]) => id);
      },
      deleteFolder: async (sourceId: string): Promise<DeleteOutcome> => {
        const who = owner();
        if (!who) return "auth";
        if (this.deleteFails > 0) {
          this.deleteFails -= 1;
          return "retry";
        }
        const folder = this.folders.get(sourceId);
        if (folder && folder.owner === who.userId) this.folders.delete(sourceId);
        return "deleted";
      },
    };
  }
}

let work: string;
let root: string;
let server: Server;

beforeEach(async () => {
  work = await mkdtemp(path.join(os.tmpdir(), "eaios-review-"));
  root = path.join(work, "approved");
  await mkdir(root, { recursive: true });
  server = new Server();
});

afterEach(async () => {
  // Stop every watcher even when an assertion failed, so the test process can exit.
  await Promise.all(managers.splice(0).map((m) => m.stopAll()));
  await chmod(path.join(root, "sub"), 0o755).catch(() => undefined);
  await rm(work, { recursive: true, force: true });
});

function engineFor(token: string, extra: Partial<ConstructorParameters<typeof FolderSync>[0]> = {}) {
  return new FolderSync({
    folderId: "f1",
    root,
    stateFile: path.join(work, "state", "f1.json"),
    transport: server.transport(() => token),
    debounceMs: 50,
    rescanMs: 60_000,
    ...extra,
  });
}

async function readyEngine(extra: Partial<ConstructorParameters<typeof FolderSync>[0]> = {}) {
  const token = server.account("a");
  const transport = server.transport(() => token);
  const { source_id } = await transport.register("f1", "approved", "test");
  const engine = engineFor(token, extra);
  await saveState(path.join(work, "state", "f1.json"), emptyState("f1")); // as FolderManager.add does
  await engine.load({ registered: true });
  await engine.setSource(source_id);
  return { engine, token, sourceId: source_id };
}

async function waitFor(check: () => boolean | Promise<boolean>, ms = 8000): Promise<boolean> {
  const deadline = Date.now() + ms;
  while (Date.now() < deadline) {
    if (await check()) return true;
    await new Promise((r) => setTimeout(r, 50));
  }
  return false;
}

// -- P1: folder boundary ------------------------------------------------------------------

describe("P1 folder boundary", () => {
  it("never syncs through a directory link or junction to an outside folder", async () => {
    const outside = path.join(work, "outside");
    await mkdir(outside);
    await writeFile(path.join(outside, "secret.md"), "OUTSIDE");
    await writeFile(path.join(root, "inside.md"), "INSIDE");
    await symlink(outside, path.join(root, "linked"), "junction");
    const { engine, sourceId } = await readyEngine();
    await engine.sync();
    const files = [...(server.folders.get(sourceId)?.files.keys() ?? [])];
    assert.deepEqual(files, ["inside.md"]);
    const scan = await scanFolder(await rootIdentity(root));
    assert.ok(scan.skipped.some((s) => s.path === "linked" && s.reason === "symlink_not_followed"));
  });

  it("does not upload when a directory is swapped for a junction after the scan", async () => {
    await mkdir(path.join(root, "sub"));
    await writeFile(path.join(root, "sub", "a.md"), "SAME BYTES");
    const { engine, sourceId } = await readyEngine();
    await engine.reconcile(); // upsert of sub/a.md queued
    // Swap: the folder becomes a link to an outside folder holding identical bytes, so a
    // content-hash check alone would pass.
    const outside = path.join(work, "outside");
    await mkdir(outside);
    await writeFile(path.join(outside, "a.md"), "SAME BYTES");
    await rename(path.join(root, "sub"), path.join(work, "sub-moved"));
    await symlink(outside, path.join(root, "sub"), "junction");
    await engine.flush();
    assert.equal(server.folders.get(sourceId)?.files.size, 0, "nothing uploaded through the junction");
    assert.equal(server.sends.length, 0);
  });

  it("stops syncing, without deleting, when the approved root is replaced by a link", async () => {
    const statuses: { detail: string | null }[] = [];
    await writeFile(path.join(root, "a.md"), "A");
    const { engine, sourceId } = await readyEngine({ onStatus: (s) => statuses.push(s) });
    await engine.sync();
    assert.ok(server.folders.get(sourceId)?.files.has("a.md"));
    const other = path.join(work, "elsewhere");
    await mkdir(other);
    await writeFile(path.join(other, "b.md"), "B");
    await rename(root, path.join(work, "approved-moved"));
    await symlink(other, root, "junction");
    const result = await engine.reconcile();
    assert.deepEqual(result, { upserts: 0, deletes: 0 });
    assert.equal(engine.snapshot.outbox.length, 0);
    await engine.flush();
    assert.deepEqual([...(server.folders.get(sourceId)?.files.keys() ?? [])], ["a.md"], "no delete, no b.md");
    assert.equal(statuses.at(-1)?.detail, "folder_changed");
  });

  it("refuses to read through any link component or a file link", async () => {
    const outside = path.join(work, "outside");
    await mkdir(outside);
    await writeFile(path.join(outside, "x.md"), "X");
    await symlink(outside, path.join(root, "dir"), "junction");
    const approved = await rootIdentity(root);
    await assert.rejects(readInside(approved, "dir/x.md", 1024), OutsideFolder);
    if (process.platform !== "win32") {
      await symlink(path.join(outside, "x.md"), path.join(root, "file-link.md"));
      await assert.rejects(readInside(approved, "file-link.md", 1024), OutsideFolder);
    }
  });

  it("requires the pinned directory identity for both listing and reading", async () => {
    await writeFile(path.join(root, "a.md"), "A");
    const approved = await rootIdentity(root);
    const unrelated = path.join(work, "unrelated");
    await mkdir(unrelated);
    const otherIdentity = await rootIdentity(unrelated);
    const stale = { ...otherIdentity, real: approved.real };
    assert.equal((await scanFolder(approved)).files.size, 1);
    assert.equal((await readInside(approved, "a.md", 1024)).toString(), "A");
    await assert.rejects(scanFolder(stale), ApprovedRootError);
    await assert.rejects(readInside(stale, "a.md", 1024), ApprovedRootError);
  });

  it("keeps the last snapshot if a scan loses its approved directory", async () => {
    await writeFile(path.join(root, "a.md"), "A");
    let abortScan = false;
    const { engine, sourceId } = await readyEngine({
      scan: async (approved) => {
        if (abortScan) throw new ApprovedRootError("folder_changed");
        return scanFolder(approved);
      },
    });
    await engine.sync();
    const previous = structuredClone(engine.snapshot);
    abortScan = true;
    assert.deepEqual(await engine.reconcile(), { upserts: 0, deletes: 0 });
    assert.deepEqual(engine.snapshot, previous);
    assert.ok(server.folders.get(sourceId)?.files.has("a.md"));
  });
});

// -- P2: scan failures ------------------------------------------------------------------------

describe("P2 unreadable folders keep their records", () => {
  it("keeps files under an unreadable subtree and queues deletes only once confirmed gone", async () => {
    await mkdir(path.join(root, "sub"));
    await writeFile(path.join(root, "sub", "a.md"), "A");
    await writeFile(path.join(root, "top.md"), "T");
    let fail = false;
    const scan = async (r: RootIdentity): Promise<ScanResult> => {
      const real = await scanFolder(r);
      if (!fail) return real;
      // The subtree could not be listed this time (EACCES/EBUSY on any platform).
      for (const k of [...real.files.keys()]) if (k.startsWith("sub/")) real.files.delete(k);
      return { ...real, unreadable: ["sub"] };
    };
    const statuses: { unreadable: number }[] = [];
    const { engine, sourceId } = await readyEngine({ scan, onStatus: (s) => statuses.push(s) });
    await engine.sync();
    fail = true;
    assert.deepEqual(await engine.reconcile(), { upserts: 0, deletes: 0 });
    assert.ok(engine.snapshot.files["sub/a.md"], "record kept");
    assert.equal(statuses.at(-1)?.unreadable, 1);
    fail = false;
    assert.deepEqual(await engine.reconcile(), { upserts: 0, deletes: 0 }, "readable again: no churn");
    await rm(path.join(root, "sub"), { recursive: true });
    assert.deepEqual(await engine.reconcile(), { upserts: 0, deletes: 1 }, "now confirmed gone");
    await engine.flush();
    assert.deepEqual([...(server.folders.get(sourceId)?.files.keys() ?? [])], ["top.md"]);
  });

  it("keeps everything when the approved root is temporarily missing", async () => {
    await writeFile(path.join(root, "a.md"), "A");
    const { engine } = await readyEngine();
    await engine.sync();
    await rename(root, path.join(work, "unplugged"));
    assert.deepEqual(await engine.reconcile(), { upserts: 0, deletes: 0 });
    await rename(path.join(work, "unplugged"), root);
    assert.deepEqual(await engine.reconcile(), { upserts: 0, deletes: 0 });
    assert.ok(engine.snapshot.files["a.md"]);
  });

  it("keeps records under a directory without read permission (POSIX)", { skip: !posixNonRoot }, async () => {
    await mkdir(path.join(root, "sub"));
    await writeFile(path.join(root, "sub", "a.md"), "A");
    const { engine } = await readyEngine();
    await engine.sync();
    await chmod(path.join(root, "sub"), 0o000);
    assert.deepEqual(await engine.reconcile(), { upserts: 0, deletes: 0 });
    await chmod(path.join(root, "sub"), 0o755);
    assert.deepEqual(await engine.reconcile(), { upserts: 0, deletes: 0 });
  });

  it("retries an upload whose file is temporarily unreadable instead of dropping it (POSIX)", { skip: !posixNonRoot }, async () => {
    await writeFile(path.join(root, "a.md"), "A");
    const { engine, sourceId } = await readyEngine();
    await engine.reconcile();
    await chmod(path.join(root, "a.md"), 0o000);
    await engine.flush();
    assert.equal(engine.snapshot.outbox.length, 1);
    assert.equal(engine.snapshot.outbox[0]?.attempts, 1);
    await chmod(path.join(root, "a.md"), 0o644);
    const queued = engine.snapshot.outbox[0];
    if (queued) queued.next_at = 0;
    await engine.flush();
    assert.ok(server.folders.get(sourceId)?.files.has("a.md"));
  });
});

// -- P1: accounts and P2: removal ----------------------------------------------------------

const managers: FolderManager[] = [];

function manager(statuses: unknown[] = []) {
  const m = new FolderManager({
    dataDir: path.join(work, "app-data"),
    makeTransport: (token) => server.transport(token),
    onStatus: (s) => statuses.push(s),
    engineOptions: { debounceMs: 50, rescanMs: 60_000 },
  });
  managers.push(m);
  return m;
}

describe("P1 account isolation", () => {
  it("ignores earlier identity responses after a new sign-in or sign-out", async () => {
    const tA = server.account("a");
    const tB = server.account("b");
    const m = manager();
    await m.signIn(tA);
    const firstFolder = await m.add(root);
    const delayA = async () => {
      let release!: () => void;
      const pending = new Promise<void>((resolve) => { release = resolve; });
      const started = new Promise<void>((resolve) => {
        server.identityGate.set(tA, () => {
          resolve();
          return pending;
        });
      });
      const earlier = m.signIn(tA);
      await started;
      assert.deepEqual(m.list(), [], "the old view is cleared while identity is pending");
      return { earlier, release };
    };

    const switching = await delayA();
    await m.signIn(tB);
    const secondFolder = await m.add(root);
    switching.release();
    await switching.earlier;
    assert.deepEqual(m.list().map((f) => f.folderId), [secondFolder.folderId]);
    assert.notEqual(secondFolder.folderId, firstFolder.folderId);

    const signingOut = await delayA();
    await m.signOut();
    signingOut.release();
    await signingOut.earlier;
    assert.deepEqual(m.list(), []);
    await assert.rejects(m.add(root), /signed_out/);
  });

  it("takes a newer token of the same session only, and keeps the watchers running", async () => {
    const jwt = (jti: string, n: number) =>
      `h.${Buffer.from(JSON.stringify({ jti, n })).toString("base64url")}.s`;
    const [first, renewed, other] = [jwt("s1", 1), jwt("s1", 2), jwt("s2", 1)];
    for (const token of [first, renewed, other]) server.accounts.set(token, { tenantId: "tenant-1", userId: "user-a" });
    const m = manager();
    m.renew(renewed);
    await assert.rejects(m.add(root), /signed_out/, "a renewal signs nobody in");
    await m.signIn(first);
    const folder = await m.add(root);
    const lastToken = async () => {
      await writeFile(path.join(root, `${randomUUID()}.md`), "text");
      const before = server.sends.length;
      await m.syncNow(folder.folderId);
      for (let i = 0; i < 100 && server.sends.length === before; i++) await new Promise((r) => setTimeout(r, 20));
      return server.sends.at(-1)?.token;
    };
    assert.equal(await lastToken(), first);
    m.renew(other);
    assert.equal(await lastToken(), first);
    m.renew(renewed);
    assert.equal(await lastToken(), renewed);
    await m.signOut();
    m.renew(renewed);
    assert.deepEqual(m.list(), []);
  });

  it("shows and manages folders only for the owning account, and resumes its queue", async () => {
    const tA = server.account("a");
    const tB = server.account("b");
    await writeFile(path.join(root, "one.md"), "1");
    const m = manager();
    await m.load();
    await m.signIn(tA);
    const folder = await m.add(root);
    const sourceId = folder.sourceId as string;
    assert.ok(await waitFor(() => server.folders.get(sourceId)?.files.has("one.md") ?? false));

    await m.signIn(tB);
    assert.deepEqual(m.list(), [], "B sees none of A's folders");
    await assert.rejects(m.syncNow(folder.folderId), FolderNotFound);
    await assert.rejects(m.remove(folder.folderId, true), FolderNotFound);
    assert.throws(() => m.engine(folder.folderId), FolderNotFound);
    await writeFile(path.join(root, "two.md"), "2");
    await new Promise((r) => setTimeout(r, 400));
    assert.ok(!server.folders.get(sourceId)?.files.has("two.md"), "not uploaded while B is signed in");
    assert.ok(server.sends.every((s) => s.token !== tB), "A's queue never used B's session");

    await m.signIn(tA);
    assert.equal(m.list().length, 1);
    assert.ok(await waitFor(() => server.folders.get(sourceId)?.files.has("two.md") ?? false), "resumed");
    await m.stopAll();
  });

  it("keeps the previous owner's queued events on disk and sends them only for that owner", async () => {
    const tA = server.account("a");
    const tB = server.account("b");
    const m = manager();
    await m.load();
    await m.signIn(tA);
    server.down = true;
    const folder = await m.add(root);
    await writeFile(path.join(root, "queued.md"), "Q");
    await m.syncNow(folder.folderId);
    await m.signIn(tB); // switch while A has queued work
    const state = JSON.parse(await readFile(path.join(work, "app-data", "sync", `${folder.folderId}.json`), "utf8"));
    assert.ok(state.outbox.some((e: { path: string }) => e.path === "queued.md"), "queue preserved on disk");
    server.down = false;
    await new Promise((r) => setTimeout(r, 300));
    assert.ok(!server.folders.get(folder.sourceId as string)?.files.has("queued.md"));
    await m.signIn(tA);
    assert.ok(await waitFor(() => server.folders.get(folder.sourceId as string)?.files.has("queued.md") ?? false));
    assert.ok(server.sends.filter((s) => s.sourceId === folder.sourceId).every((s) => s.token === tA));
    await m.stopAll();
  });

  it("assigns folders saved before owners were recorded only to the account owning their source", async () => {
    const tA = server.account("a");
    const tB = server.account("b");
    const { source_id } = await server.transport(() => tA).register("legacy", "approved", "test");
    await mkdir(path.join(work, "app-data"), { recursive: true });
    await writeFile(
      path.join(work, "app-data", "folders.json"),
      JSON.stringify([{ folderId: "legacy", sourceId: source_id, name: "approved", root }]),
    );
    const m = manager();
    await m.load();
    await m.signIn(tB);
    assert.deepEqual(m.list(), []);
    await m.signIn(tA);
    assert.equal(m.list()[0]?.folderId, "legacy");
    const saved = JSON.parse(await readFile(path.join(work, "app-data", "folders.json"), "utf8"));
    assert.equal(saved[0].owner.userId, "user-a");
    await m.stopAll();
  });
});

describe("state loss keeps the account and folder boundary", () => {
  const stateFile = (folderId: string) => path.join(work, "app-data", "sync", `${folderId}.json`);

  /** One synced folder of account A, then signed out with its state file deleted. */
  async function lose(): Promise<{ tA: string; folderId: string; sourceId: string }> {
    const tA = server.account("a");
    await writeFile(path.join(root, "keep.md"), "K");
    await writeFile(path.join(root, "old.md"), "O");
    const m = manager();
    await m.signIn(tA);
    const folder = await m.add(root);
    const sourceId = folder.sourceId as string;
    assert.ok(await waitFor(() => server.folders.get(sourceId)?.files.size === 2));
    const held = server.folders.get(sourceId);
    for (const p of ["keep.md", "old.md"]) held?.seqs.set(p, 500); // a long history
    await m.signOut();
    await rm(stateFile(folder.folderId));
    return { tA, folderId: folder.folderId, sourceId };
  }

  it("recovers only with the owner's session, after an app restart", async () => {
    const { tA, sourceId } = await lose();
    const tB = server.account("b");
    await rm(path.join(root, "old.md"));
    const m = manager();
    await m.signIn(tB);
    assert.deepEqual(m.list(), []);
    await new Promise((r) => setTimeout(r, 200));
    assert.equal(server.inventories.filter((i) => i.sourceId === sourceId).length, 0, "nothing read for B");
    await m.signIn(tA);
    assert.ok(await waitFor(() => !server.folders.get(sourceId)?.files.has("old.md")));
    assert.deepEqual([...(server.folders.get(sourceId)?.files.keys() ?? [])], ["keep.md"]);
    assert.ok(server.inventories.every((i) => i.token === tA));
    assert.ok(server.sends.every((s) => s.token === tA));
  });

  it("does not approve a different folder put at the same path while the state was lost", async () => {
    const { tA, folderId, sourceId } = await lose();
    await rename(root, path.join(work, "approved-moved"));
    await mkdir(root); // an ordinary directory, not a link: only the recorded identity differs
    await writeFile(path.join(root, "foreign.md"), "F");
    const before = server.sends.length;
    const m = manager();
    await m.signIn(tA);
    await m.syncNow(folderId);
    assert.equal(m.list()[0]?.status?.detail, "folder_changed");
    assert.equal(server.sends.length, before);
    assert.deepEqual([...(server.folders.get(sourceId)?.files.keys() ?? [])].sort(), ["keep.md", "old.md"]);
  });

  /** As ``lose``, for a folder list saved by a version that recorded no identity. */
  async function loseLegacy() {
    const lost = await lose();
    const listFile = path.join(work, "app-data", "folders.json");
    const saved = JSON.parse(await readFile(listFile, "utf8")) as { approvedRoot?: unknown }[];
    for (const entry of saved) delete entry.approvedRoot;
    await writeFile(listFile, JSON.stringify(saved));
    return lost;
  }

  it("pauses a legacy folder without any identity until its owner approves it again", async () => {
    const { tA, folderId, sourceId } = await loseLegacy();
    const tB = server.account("b");
    await rename(root, path.join(work, "unplugged"));
    await mkdir(root); // the empty mount point
    const before = server.sends.length;
    const held = () => [...(server.folders.get(sourceId)?.files.keys() ?? [])].sort();
    let m = manager();
    await m.signIn(tA);
    await m.syncNow(folderId);
    assert.equal(m.list()[0]?.status?.detail, "folder_unconfirmed");

    const asked: FolderToConfirm[] = [];
    const answer = (value: boolean) => async (f: FolderToConfirm) => {
      asked.push(f);
      return value;
    };
    assert.equal(await m.reapprove(folderId, answer(false)), false);
    assert.equal(asked[0]?.empty, true, "the owner is told it is empty");
    await m.syncNow(folderId);
    await m.signIn(tB);
    await assert.rejects(m.reapprove(folderId, answer(true)), FolderNotFound);
    assert.equal(asked.length, 1, "another account is not even asked");

    m = manager(); // still paused after a restart
    await m.signIn(tA);
    await m.syncNow(folderId);
    // The directory is exchanged while the question is open: the answer was about another one.
    await assert.rejects(
      m.reapprove(folderId, async () => {
        await rename(root, path.join(work, "mount-point"));
        await rename(path.join(work, "unplugged"), root);
        return true;
      }),
      /folder_changed/,
    );
    await m.syncNow(folderId);
    assert.equal(server.sends.length, before, "nothing was uploaded or deleted so far");
    assert.deepEqual(held(), ["keep.md", "old.md"]);

    await rm(path.join(root, "old.md"));
    assert.equal(await m.reapprove(folderId, answer(true)), true);
    assert.equal(asked.at(-1)?.empty, false);
    assert.ok(await waitFor(() => held().length === 1));
    assert.deepEqual(held(), ["keep.md"]);
    await assert.rejects(m.reapprove(folderId, answer(true)), /folder_not_awaiting_approval/);
    const list = JSON.parse(await readFile(path.join(work, "app-data", "folders.json"), "utf8"));
    assert.deepEqual(list[0].approvedRoot, await rootIdentity(root));
  });

  for (const queued of [false, true]) {
    it(`pauses a synced folder whose valid state has no root identity${queued ? " and has queued events" : ""}`, async () => {
      const hash = (text: string) => createHash("sha256").update(text).digest("hex");
      const tA = server.account("a");
      const { source_id } = await server.transport(() => tA).register("legacy", "approved", "test");
      const held = server.folders.get(source_id);
      assert.ok(held);
      // The server is ahead of the saved state: another hash, and a path the state lacks.
      for (const [p, text, seq] of [["keep.md", "newer", 700], ["later.md", "later", 701]] as const) {
        held.files.set(p, hash(text));
        held.seqs.set(p, seq);
      }
      const before = new Map(held.files);
      await mkdir(path.dirname(stateFile("legacy")), { recursive: true });
      await writeFile(
        path.join(work, "app-data", "folders.json"),
        JSON.stringify([
          { folderId: "legacy", sourceId: source_id, name: "approved", root, owner: { tenantId: "tenant-1", userId: "user-a" } },
        ]),
      );
      const foreign = { sha256: hash("F"), size: 1 };
      const event = (seq: number, rest: object) => ({ event_id: randomUUID(), seq, attempts: 0, next_at: 0, ...rest });
      await writeFile(
        stateFile("legacy"),
        JSON.stringify({
          version: 1,
          folderId: "legacy",
          sourceId: source_id,
          seq: 500,
          files: { "keep.md": { sha256: hash("K"), size: 1, mtime: "1" } },
          outbox: queued
            ? [event(499, { op: "upsert", path: "foreign.md", ...foreign }), event(500, { op: "delete", path: "gone.md" })]
            : [],
          rejected: [],
        }),
      );
      await writeFile(path.join(root, "keep.md"), "K");
      await rename(root, path.join(work, "original"));
      await mkdir(root);
      await writeFile(path.join(root, "foreign.md"), "F");

      let m = manager();
      for (let start = 0; start < 2; start += 1) {
        m = manager(); // the second round is an app restart
        await m.signIn(tA);
        await m.syncNow("legacy");
        await m.syncNow("legacy");
        assert.equal(m.list()[0]?.status?.detail, "folder_unconfirmed");
        if (start === 0) await m.stopAll();
      }
      assert.equal(await m.reapprove("legacy", async () => false), false);
      const paused = JSON.parse(await readFile(stateFile("legacy"), "utf8"));
      assert.ok(paused.recovery, "the inventory is already required on disk");
      assert.equal(paused.root, undefined);
      await m.syncNow("legacy");
      assert.equal(server.sends.length, 0, "no uploads and no deletes before approval");
      assert.deepEqual(held.files, before);
      const list = JSON.parse(await readFile(path.join(work, "app-data", "folders.json"), "utf8"));
      assert.equal(list[0].approvedRoot, undefined, "the replacement was not recorded as approved");

      // Approved while the server is unreachable, then restarted: the inventory still comes first.
      server.calls = [];
      server.down = true;
      assert.equal(await m.reapprove("legacy", async () => true), true);
      await m.syncNow("legacy");
      await m.stopAll();
      assert.equal(server.sends.length, 0, "nothing is sent while the inventory is unavailable");
      server.down = false;
      server.calls = [];
      m = manager();
      await m.signIn(tA);
      assert.ok(await waitFor(() => held.files.size === 1 && held.files.has("foreign.md")));
      assert.deepEqual(server.calls.slice(0, 2), ["inventory", "send"]);
      assert.ok(server.sends.every((x) => x.sourceId === source_id && x.events.every((e) => e.seq > 701)));
      const sent = server.sends.flatMap((x) => x.events.map((e) => `${e.op} ${e.path}`)).sort();
      assert.deepEqual(sent, ["delete keep.md", "delete later.md", "upsert foreign.md"]);
    });
  }

  it("does not hold up a sign-out, or approve after it, while the question is open", async () => {
    const { tA, folderId } = await loseLegacy();
    const m = manager();
    await m.signIn(tA);
    await assert.rejects(
      m.reapprove(folderId, async () => {
        await m.signOut();
        return true;
      }),
      FolderNotFound,
    );
    const list = JSON.parse(await readFile(path.join(work, "app-data", "folders.json"), "utf8"));
    assert.equal(list[0].approvedRoot, undefined);
  });

  it("refuses a link at the approved path when no identity was ever recorded", async () => {
    const { tA, folderId, sourceId } = await loseLegacy();
    const outside = path.join(work, "outside");
    await mkdir(outside);
    await writeFile(path.join(outside, "secret.md"), "S");
    await rename(root, path.join(work, "approved-moved"));
    await symlink(outside, root, "junction");
    const before = server.sends.length;
    const m = manager();
    await m.signIn(tA);
    await m.syncNow(folderId);
    assert.equal(m.list()[0]?.status?.detail, "folder_unconfirmed");
    assert.equal(server.sends.length, before);
    assert.equal(server.folders.get(sourceId)?.files.size, 2);
  });

  it("records the identity of folders saved by an older version from their valid state", async () => {
    const tA = server.account("a");
    const m = manager();
    await m.signIn(tA);
    const { folderId } = await m.add(root);
    await m.signOut();
    const listFile = path.join(work, "app-data", "folders.json");
    const saved = JSON.parse(await readFile(listFile, "utf8")) as { approvedRoot?: unknown }[];
    const original = saved[0]?.approvedRoot;
    assert.ok(original);
    // The first sync may not have queued anything (empty folder): give it a sequence.
    const file = stateFile(folderId);
    const state = JSON.parse(await readFile(file, "utf8")) as Record<string, unknown>;
    await writeFile(file, JSON.stringify({ ...state, seq: 1, recovery: undefined }));
    for (const entry of saved) delete entry.approvedRoot;
    await writeFile(listFile, JSON.stringify(saved));
    const upgraded = manager();
    await upgraded.signIn(tA);
    const after = JSON.parse(await readFile(listFile, "utf8")) as { approvedRoot?: unknown }[];
    assert.deepEqual(after[0]?.approvedRoot, original);
  });
});

describe("P2 durable removal from the organization", () => {
  it("keeps a failed removal visible and completes it after an app restart", async () => {
    const tA = server.account("a");
    let m = manager();
    await m.load();
    await m.signIn(tA);
    const folder = await m.add(root);
    server.deleteFails = 1;
    const pending = await m.remove(folder.folderId, true);
    assert.equal(pending?.pendingRemoval, true);
    assert.equal(pending?.removalError, "server_unreachable");
    assert.equal(m.list().length, 1, "still listed and retryable");
    assert.ok(server.folders.has(folder.sourceId as string));
    await m.stopAll();

    m = manager(); // restart
    await m.load();
    await m.signIn(tA);
    assert.deepEqual(m.list(), [], "retried at sign-in and confirmed");
    assert.ok(!server.folders.has(folder.sourceId as string));
    await m.stopAll();
  });

  it("retries on demand and keeps the entry while signed out of the owner", async () => {
    const tA = server.account("a");
    const m = manager();
    await m.load();
    await m.signIn(tA);
    const folder = await m.add(root);
    server.deleteFails = 2;
    assert.equal((await m.remove(folder.folderId, true))?.pendingRemoval, true);
    assert.equal((await m.remove(folder.folderId, true))?.pendingRemoval, true, "second failure");
    assert.equal(await m.remove(folder.folderId, true), null, "third attempt confirmed");
    assert.deepEqual(m.list(), []);
    await m.stopAll();
  });
});
