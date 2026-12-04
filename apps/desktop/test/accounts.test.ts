/** Remembered accounts: encrypted at rest, never returned, used only with their own server. */
import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, stat, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, it } from "node:test";
import { AccountStore, type Vault } from "../src/accounts";

const API = "http://localhost:8000";
const ONE = { tenant: "NileTech", email: "One@example.test", name: "One" };
const flip = (data: Buffer) => Buffer.from(data.map((b) => b ^ 0x5a));

describe("remembered accounts", () => {
  let dir: string;
  let file: string;
  let available: boolean;
  let sent: { url: string; body: unknown; redirect: unknown }[];
  let reply: () => Response;
  const vault: Vault = {
    available: () => available,
    encrypt: (text) => flip(Buffer.from(text)),
    decrypt: (data) => flip(data).toString(),
  };
  const store = (apiBase = API, over: Partial<Vault> = {}) =>
    new AccountStore({
      file, apiBase, vault: { ...vault, ...over },
      fetch: ((url: string, init: RequestInit) => {
        sent.push({ url, body: JSON.parse(init.body as string), redirect: init.redirect });
        return Promise.resolve(reply());
      }) as typeof fetch,
    });

  beforeEach(async () => {
    dir = await mkdtemp(path.join(os.tmpdir(), "eaios-accounts-"));
    file = path.join(dir, "accounts.json");
    available = true;
    sent = [];
    reply = () => Response.json({ access_token: "session-token" });
  });
  afterEach(() => rm(dir, { recursive: true, force: true }));

  it("keeps several accounts without exposing a password, and signs in with one", async () => {
    await store().save(ONE, "first-test-pw");
    await store().save({ tenant: "niletech", email: "two@example.test", name: "Two" }, "second-test-pw");
    const listed = await store().list();
    assert.deepEqual(listed.accounts.map((a) => a.email), ["one@example.test", "two@example.test"]);
    assert.deepEqual(Object.keys(listed.accounts[0] ?? {}).sort(), ["email", "id", "name", "tenant"]);
    assert.doesNotMatch(await readFile(file, "utf8"), /test-pw/);
    if (process.platform !== "win32") assert.equal((await stat(file)).mode & 0o777, 0o600);
    assert.deepEqual(await store().signIn(listed.accounts[1]?.id), { ok: true, token: "session-token" });
    assert.deepEqual(sent, [{
      url: `${API}/api/v1/auth/login`, redirect: "error",
      body: { tenant: "niletech", email: "two@example.test", password: "second-test-pw" },
    }]);
  });

  it("replaces the password of a known account and forgets one", async () => {
    await store().save(ONE, "old");
    await store().save(ONE, "new");
    const [account, ...rest] = (await store().list()).accounts;
    assert.equal(rest.length, 0);
    await store().signIn(account?.id);
    assert.equal((sent[0]?.body as { password: string }).password, "new");
    assert.deepEqual((await store().forget(account?.id)).accounts, []);
    assert.deepEqual(JSON.parse(await readFile(file, "utf8")), []);
  });

  it("saves nothing without protected storage", async () => {
    available = false;
    await assert.rejects(store().save(ONE, "pw"), /storage_unavailable/);
    await assert.rejects(stat(file));
    assert.deepEqual(await store().list(), { available: false, accounts: [] });
  });

  it("never sends a password to another server", async () => {
    await store().save(ONE, "pw");
    const id = (await store().list()).accounts[0]?.id;
    const other = store("https://other.example.test");
    assert.deepEqual((await other.list()).accounts, []);
    assert.deepEqual(await other.signIn(id), { ok: false, code: "unreadable" });
    assert.equal(sent.length, 0);
  });

  it("says why a saved sign-in failed", async () => {
    await store().save(ONE, "pw");
    const id = (await store().list()).accounts[0]?.id;
    for (const [status, code] of [[401, "invalid_credentials"], [429, "rate_limited"], [503, "unreachable"]] as const) {
      reply = () => new Response("{}", { status });
      assert.deepEqual(await store().signIn(id), { ok: false, code });
    }
    reply = () => { throw new TypeError("offline"); };
    assert.deepEqual(await store().signIn(id), { ok: false, code: "unreachable" });
    const lost = store(API, { decrypt: () => { throw new Error("other key"); } });
    assert.deepEqual(await lost.signIn(id), { ok: false, code: "unreadable" });
  });

  it("survives a damaged file and refuses malformed input", async () => {
    await writeFile(file, '[{"id":1},"x"]');
    assert.deepEqual((await store().list()).accounts, []);
    await writeFile(file, "{broken");
    assert.deepEqual((await store().list()).accounts, []);
    await assert.rejects(store().save({ ...ONE, email: 5 }, "pw"), /invalid_account/);
    await assert.rejects(store().save(ONE, ""), /invalid_account/);
  });
});
