// The audit tab pages with the server's opaque `next_cursor`, not with a timestamp, so
// events that share a timestamp are not lost between pages.

import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { admin, type AuditEvent } from "../src/admin.js";
import { createAuditPager } from "../src/auditPager.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

test("audit pages follow next_cursor and never send the legacy before parameter", async () => {
  const urls: URL[] = [];
  const pages = [
    { events: [], next_cursor: "abc_-9", next_before: "2026-01-05T10:00:00+00:00" },
    { events: [], next_cursor: null, next_before: null },
  ];
  globalThis.fetch = (async (url: RequestInfo | URL) => {
    urls.push(new URL(String(url)));
    return new Response(JSON.stringify(pages[urls.length - 1]), { status: 200 });
  }) as typeof fetch;

  const first = await admin.audit("t");
  assert.equal(first.next_cursor, "abc_-9");
  const last = await admin.audit("t", first.next_cursor ?? undefined);
  assert.equal(last.next_cursor, null);

  assert.deepEqual(
    urls.map((u) => [u.pathname, u.searchParams.get("cursor"), u.searchParams.get("before")]),
    [
      ["/api/v1/admin/audit", null, null],
      ["/api/v1/admin/audit", "abc_-9", null],
    ],
  );
});

const event = (id: string) => ({ event_id: id }) as AuditEvent;

/** The tab's pager over the real client, with every response held until released. */
function heldPager() {
  const requests: { cursor: string | null; respond: (r: Response) => void }[] = [];
  globalThis.fetch = ((url: RequestInfo | URL) =>
    new Promise<Response>((respond) => {
      requests.push({ cursor: new URL(String(url)).searchParams.get("cursor"), respond });
    })) as typeof fetch;
  const pager = createAuditPager(
    (cursor) => admin.audit("t", cursor),
    (err) => (err as Error).message,
  );
  const respond = (index: number, body: unknown, status = 200) => {
    const request = requests[index];
    assert.ok(request, `request ${index} was sent`);
    request.respond(new Response(JSON.stringify(body), { status }));
  };
  return {
    pager,
    respond,
    cursors: () => requests.map((r) => r.cursor),
    ids: () => pager.getState().events.map((e) => e.event_id),
  };
}

test("a second click while the older page is pending sends nothing and repeats no event", async () => {
  const { pager, respond, cursors, ids } = heldPager();
  const first = pager.load();
  respond(0, { events: [event("a"), event("b")], next_cursor: "c1" });
  await first;

  const click = pager.load();
  const secondClick = pager.load();
  assert.equal(pager.getState().loading, true);
  assert.deepEqual(cursors(), [null, "c1"]);

  respond(1, { events: [event("c"), event("d")], next_cursor: null });
  await Promise.all([click, secondClick]);
  assert.deepEqual(cursors(), [null, "c1"]);
  assert.deepEqual(ids(), ["a", "b", "c", "d"]);
  assert.equal(pager.getState().loading, false);

  await pager.load(); // the last page has arrived: nothing left to ask for
  assert.deepEqual(cursors(), [null, "c1"]);
});

test("a failed older page keeps the list and is retried with the same cursor", async () => {
  const { pager, respond, cursors, ids } = heldPager();
  const first = pager.load();
  respond(0, { events: [event("a")], next_cursor: "c1" });
  await first;

  const failing = pager.load();
  respond(1, { error: { code: "internal_error", message: "Internal error.", request_id: null } }, 500);
  await failing;
  assert.deepEqual(ids(), ["a"]);
  assert.deepEqual(pager.getState(), {
    events: [event("a")],
    loading: false,
    error: "Internal error.",
    more: true,
  });

  const retry = pager.load();
  assert.equal(pager.getState().error, null);
  respond(2, { events: [event("b")], next_cursor: null });
  await retry;
  assert.deepEqual(cursors(), [null, "c1", "c1"]);
  assert.deepEqual(ids(), ["a", "b"]);
});
