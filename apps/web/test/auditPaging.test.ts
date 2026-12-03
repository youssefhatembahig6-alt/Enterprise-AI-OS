// The audit tab pages with the server's opaque `next_cursor`, not with a timestamp, so
// events that share a timestamp are not lost between pages.

import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { admin } from "../src/admin.js";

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
