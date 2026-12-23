// BUG-005: for the 11 seconds the list took, the Files page said "No documents you can see
// yet", which was false. These tests hold every answer of the server until they release it,
// so each state is seen, over the real client (listDocuments).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, test } from "node:test";
import { createFilesList, filesView, type FilesList } from "../src/filesList.js";
import { listDocuments, type DocumentSummary } from "../src/reports.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

const file = (id: string, extra: Partial<DocumentSummary> = {}) =>
  ({ document_id: id, title: id, status: "ready", ...extra }) as DocumentSummary;

const settle = () => new Promise((done) => setImmediate(done));

interface Held {
  token: string;
  signal: AbortSignal;
  answer: (files: DocumentSummary[]) => Promise<unknown>;
  refuse: (status: number) => Promise<unknown>;
  disconnect: () => Promise<unknown>;
}

/** A server that answers only when told to. It ignores aborts, as an answer that is already
 * on its way does, so a list that kept a late answer would show it. */
function heldServer(): Held[] {
  const requests: Held[] = [];
  globalThis.fetch = ((url: RequestInfo | URL, init?: RequestInit) =>
    new Promise<Response>((resolve, reject) => {
      assert.equal(new URL(String(url)).pathname, "/api/v1/documents");
      const respond = (body: unknown, status: number) => {
        resolve(new Response(JSON.stringify(body), { status }));
        return settle();
      };
      requests.push({
        token: new Headers(init?.headers).get("Authorization") ?? "",
        signal: init?.signal as AbortSignal,
        answer: (files) => respond(files, 200),
        refuse: (status) => respond({ error: { code: "x", message: "No.", request_id: null } }, status),
        disconnect: () => {
          reject(new TypeError("Failed to fetch"));
          return settle();
        },
      });
    })) as typeof fetch;
  return requests;
}

const filesOf = (token: string) => createFilesList((signal) => listDocuments(token, signal));
const shown = (list: FilesList) => list.getState().files?.map((f) => f.document_id);
const view = (list: FilesList) => filesView(list.getState());

function at<T>(items: T[], index: number): T {
  const item = items[index];
  assert.ok(item, `request ${index} was sent`);
  return item;
}

test("1. a long list says it is loading until it arrives, never that there are no files", async () => {
  const server = heldServer();
  const list = filesOf("t");
  const seen = new Set([view(list)]);
  list.subscribe(() => seen.add(view(list)));
  list.open();
  assert.equal(view(list), "loading");
  assert.equal(list.getState().files, null, "nothing is known yet, which is not an empty list");
  await at(server, 0).answer(Array.from({ length: 440 }, (_, i) => file(`d${i}`)));
  assert.equal(view(list), "files");
  assert.equal(shown(list)?.length, 440);
  assert.deepEqual([...seen], ["loading", "files"], "no false empty state on the way");
});

test("2 and 9. an account that may see nothing gets the empty state, after the answer", async () => {
  const server = heldServer();
  const list = filesOf("t");
  list.open();
  assert.equal(view(list), "loading");
  await at(server, 0).answer([]);
  assert.equal(view(list), "empty");
  void list.refresh();
  assert.equal(view(list), "empty", "it stays the true answer while it is read again");
});

test("3. records an administrator manages without reading them are listed as they came", async () => {
  const server = heldServer();
  const list = filesOf("t");
  list.open();
  const managed = file("payroll", { can_administer: true, can_read: false });
  await at(server, 0).answer([managed]);
  assert.deepEqual(list.getState().files, [managed]);
});

test("4. a refresh during processing keeps the list on screen and replaces the poll", async () => {
  const server = heldServer();
  const list = filesOf("t");
  list.open();
  await at(server, 0).answer([file("a", { status: "indexing" })]);
  void list.poll();
  assert.equal(list.getState().pending, "poll");
  void list.poll();
  assert.equal(server.length, 2, "polls never pile up behind a slow answer");
  void list.refresh();
  assert.equal(server.length, 3);
  assert.equal(at(server, 1).signal.aborted, true);
  assert.deepEqual([view(list), list.getState().pending], ["files", "load"]);
  await at(server, 2).answer([file("a")]);
  await at(server, 1).answer([file("a", { status: "indexing" })]);
  assert.equal(list.getState().files?.[0]?.status, "ready", "the older answer is not used");
  assert.equal(list.getState().pending, null);
});

test("5. a file whose access was revoked leaves with the next refresh", async () => {
  const server = heldServer();
  const list = filesOf("t");
  list.open();
  await at(server, 0).answer([file("a"), file("secret")]);
  void list.refresh();
  await at(server, 1).answer([file("a")]);
  assert.deepEqual(shown(list), ["a"]);
});

test("5. an account the server refuses keeps nothing on screen", async () => {
  for (const status of [401, 403]) {
    const server = heldServer();
    const list = filesOf("t");
    list.open();
    await at(server, 0).answer([file("secret")]);
    void list.refresh();
    await at(server, 1).refuse(status);
    assert.equal(list.getState().files, null);
    assert.equal(view(list), "failed");
  }
});

test("6. leaving mid-request cancels it, and the late answer changes nothing", async () => {
  const server = heldServer();
  const list = filesOf("t");
  let notified = 0;
  const close = list.open();
  list.subscribe(() => notified++);
  close();
  assert.equal(at(server, 0).signal.aborted, true);
  await at(server, 0).answer([file("a")]);
  assert.equal(notified, 0);
  assert.equal(list.getState().files, null);
  await list.refresh(); // for example after an upload that ends later
  await list.poll();
  assert.equal(server.length, 1, "a closed list sends nothing");
});

test("6. opening again after leaving (React's double mount) loads once more, from nothing", async () => {
  const server = heldServer();
  const list = filesOf("t");
  list.open()();
  list.open();
  await at(server, 0).answer([file("old")]);
  assert.equal(view(list), "loading");
  await at(server, 1).answer([file("new")]);
  assert.deepEqual(shown(list), ["new"]);
});

test("7. an administrator's answer never reaches the employee who signs in while it loads", async () => {
  const server = heldServer();
  const administrator = filesOf("admin-token");
  const leave = administrator.open();
  leave();
  const employee = filesOf("employee-token");
  employee.open();
  assert.deepEqual(server.map((r) => r.token), ["Bearer admin-token", "Bearer employee-token"]);
  await at(server, 0).answer([file("board-minutes")]);
  assert.equal(view(employee), "loading");
  await at(server, 1).answer([file("handbook")]);
  assert.deepEqual(shown(employee), ["handbook"]);
  assert.equal(administrator.getState().files, null, "the closed list forgot its files");
});

test("8. Arabic titles arrive unchanged", async () => {
  const server = heldServer();
  const list = filesOf("t");
  list.open();
  await at(server, 0).answer([file("a", { title: "سياسة الإجازات السنوية ٢٠٢٦" })]);
  assert.equal(list.getState().files?.[0]?.title, "سياسة الإجازات السنوية ٢٠٢٦");
});

test("10. after a deletion, the answer from before it is not used", async () => {
  const server = heldServer();
  const list = filesOf("t");
  list.open();
  await at(server, 0).answer([file("a"), file("deleted")]);
  void list.refresh(); // sent before the deletion
  void list.refresh(); // sent after it
  await at(server, 2).answer([file("a")]);
  await at(server, 1).answer([file("a"), file("deleted")]);
  assert.deepEqual(shown(list), ["a"]);
});

test("a first load that fails is a failure, not an empty list, and can be tried again", async () => {
  const server = heldServer();
  const list = filesOf("t");
  list.open();
  await at(server, 0).disconnect();
  assert.equal(view(list), "failed");
  void list.refresh();
  assert.equal(view(list), "loading");
  await at(server, 1).refuse(503);
  assert.equal(view(list), "failed");
  void list.refresh();
  await at(server, 2).answer([file("a")]);
  assert.deepEqual([view(list), list.getState().failed], ["files", false]);
});

test("a refresh that fails keeps the files and says so until one succeeds", async () => {
  const server = heldServer();
  const list = filesOf("t");
  list.open();
  await at(server, 0).answer([file("a", { status: "parsing" })]);
  void list.refresh();
  await at(server, 1).refuse(503);
  assert.deepEqual([shown(list), list.getState().failed], [["a"], true]);
  void list.poll();
  assert.equal(list.getState().failed, true, "the notice does not blink while polling");
  await at(server, 2).answer([file("a")]);
  assert.equal(list.getState().failed, false);
});

test("the page shows these states, and starts anew for another account or session", () => {
  // This suite has no DOM; the built page itself is exercised by the desktop renderer smoke.
  const panel = readFileSync(new URL("../../src/DocumentsPanel.tsx", import.meta.url), "utf8");
  assert.match(panel, /key=\{`\$\{identity\.tenant\.id\} \$\{identity\.user_id\} \$\{token\}`\}/);
  assert.match(panel, /view === "empty" \? \(\s*<p className="muted">No documents you can see yet\./);
  assert.doesNotMatch(panel, /docs\.length === 0/, "an unknown list is not an empty one");
});
