// ADR 0604: the New Chat Google cards, the Sources picker gate, the consent-URL check, the
// Drive-only request parameter and the Gmail recipient allowlist, against mocked fetch.
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { statusText } from "../src/actions.js";
import { gmailRecipientBlocked } from "../src/emailDraft.js";
import { calendarErrorState, cardView, connectedCount, consentUrlAllowed, disconnectMessage, driveScopeReady, type GoogleStatus, pollDelay } from "../src/google.js";
import { startReport } from "../src/reports.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

function status(over: Partial<GoogleStatus> = {}, drive: Partial<GoogleStatus["drive"]> = {}, gmail: Partial<GoogleStatus["gmail"]> = {}): GoogleStatus {
  return {
    available: true,
    unavailable_reason: null,
    fake_google: false,
    can_manage: true,
    account: "owner@example.test",
    connection_status: "active",
    last_error_code: null,
    revocation_status: null,
    connected_at: null,
    drive: { state: "disconnected", connector_enabled: true, scope_granted: false, source: null, ...drive },
    gmail: {
      state: "disconnected",
      connector_enabled: true,
      scope_granted: false,
      live_send_enabled: false,
      sender: null,
      can_send: false,
      allowed_recipients: [],
      ...gmail,
    },
    ...over,
  };
}

const ready = { source_id: "s", name: "Google Drive · company PDFs", state: "ready" as const, indexed: 2, skipped: 1, last_verified_sync_at: null, last_error_code: null };

test("unavailable server: both cards say so and offer nothing", () => {
  const s = status({ available: false, unavailable_reason: "google_not_configured" });
  for (const svc of ["drive", "gmail"] as const) {
    const v = cardView(s, svc);
    assert.equal(v.line, "Not set up on this server");
    assert.deepEqual(v.action, { label: "Unavailable", kind: "info", disabled: true });
  }
  assert.equal(driveScopeReady(s), false);
});

test("each state has its own card: connect, connecting, ready, sync pending, limited, reconnect, error, off", () => {
  assert.equal(cardView(null, "drive").line, "Checking…");
  assert.equal(cardView(status(), "drive").action?.kind, "connect");
  assert.equal(cardView(status({ can_manage: false }), "drive").action?.kind, "info");
  assert.deepEqual(cardView(status({}, { state: "connecting" }), "drive").action, { label: "Try again", kind: "connect" });
  assert.equal(cardView(status({ can_manage: false }, { state: "connecting" }), "drive").action?.kind, "info");
  assert.deepEqual(cardView(status({}, { state: "connected" }), "drive").action, { label: "Set up folder", kind: "setup" });
  assert.equal(cardView(status({ can_manage: false }, { state: "connected" }), "drive").action?.kind, "manage");
  assert.equal(cardView(status({}, { state: "connected", source: ready }), "drive").line, "Ready · 2 PDFs · 1 skipped");
  assert.equal(cardView(status({}, { state: "connected", source: { ...ready, state: "sync_pending" } }), "drive").line, "Sync pending…");
  assert.equal(cardView(status({}, { state: "connected", source: { ...ready, state: "resync_required" } }), "drive").line, "Limited access · sync needed");
  assert.equal(cardView(status({}, { state: "connected", source: { ...ready, state: "error" } }), "drive").tone, "crit");
  const rec = cardView(status({ last_error_code: "invalid_grant", connection_status: "reconnect_required" }, { state: "reconnect" }), "drive");
  assert.equal(rec.line, "Google access was revoked");
  assert.equal(rec.action?.kind, "reconnect");
  assert.equal(cardView(status({}, { connector_enabled: false }), "drive").line, "Turned off for this workspace");
  assert.equal(cardView(status({ last_error_code: "access_denied" }), "gmail").line, "Access was not granted");
  assert.equal(cardView(status({}, {}, { state: "connected" }), "gmail").line, "Connected · live sending is off");
  assert.equal(cardView(status({}, {}, { state: "connected", live_send_enabled: true, sender: "owner@example.test" }), "gmail").line, "Sends as owner@example.test");
});

test("Drive-only questions only once the folder is ready; polling speeds up while changing", () => {
  assert.equal(driveScopeReady(status({}, { state: "connected", source: ready })), true);
  assert.equal(driveScopeReady(status({}, { state: "connected", source: { ...ready, state: "sync_pending" } })), false);
  assert.equal(driveScopeReady(status({}, { state: "reconnect", source: ready })), false);
  assert.equal(connectedCount(status({}, { state: "connected" }, { state: "connected" })), 2);
  assert.equal(pollDelay(status({}, { state: "connecting" })), 2000);
  assert.equal(pollDelay(status()), 30000);
});

test("only Google's consent page (or the local fake in development) may open", () => {
  assert.equal(consentUrlAllowed("https://accounts.google.com/o/oauth2/v2/auth?client_id=x", false), true);
  assert.equal(consentUrlAllowed("https://accounts.google.com.evil.test/o/oauth2/v2/auth", false), false);
  assert.equal(consentUrlAllowed("https://auth.atlassian.com/authorize?client_id=x", false), true);
  assert.equal(consentUrlAllowed("https://auth.atlassian.com.evil.test/authorize", false), false);
  assert.equal(consentUrlAllowed("https://auth.atlassian.com/oauth/token", false), false);
  assert.equal(consentUrlAllowed("https://u:p@accounts.google.com/o/oauth2/v2/auth", false), false);
  assert.equal(consentUrlAllowed("http://localhost:8090/o/oauth2/v2/auth?x=1", false), false);
  assert.equal(consentUrlAllowed("http://localhost:8090/o/oauth2/v2/auth?x=1", true), true);
  assert.equal(consentUrlAllowed("javascript:alert(1)", true), false);
});

test("a Drive-only question sends sources=drive; a company question sends nothing new", async () => {
  const bodies: Record<string, unknown>[] = [];
  globalThis.fetch = (async (_url: string, init: RequestInit) => {
    bodies.push(JSON.parse(String(init.body)) as Record<string, unknown>);
    return new Response(JSON.stringify({ run_id: "r1", conversation_id: null, events_url: "/x" }), { status: 202, headers: { "Content-Type": "application/json" } });
  }) as typeof fetch;
  const ctl = new AbortController();
  const ask = (id: string, sources?: "drive") =>
    startReport("t", "What is the claim deadline?", id, () => {}, ctl.signal, "auto", null, undefined, null, sources).catch(() => undefined);
  await ask("req-1", "drive");
  await ask("req-2");
  assert.equal(bodies[0]?.sources, "drive");
  assert.equal("sources" in (bodies[1] ?? {}), false);
});

test("Gmail recipients must be on the allowlist; Gmail delivery states read as Gmail", () => {
  assert.equal(gmailRecipientBlocked("a@x.test", ["A@x.test"]), false);
  assert.equal(gmailRecipientBlocked("b@x.test", ["a@x.test"]), true);
  assert.match(statusText({ status: "uncertain", provider: "gmail" }), /will not be re-sent/);
  assert.equal(statusText({ status: "delivered", provider: "gmail" }), "Accepted by Gmail");
});

test("personal Gmail consent does not grant Drive management", () => {
  const s = status({ can_manage: false, account: null }, {}, { personal: true, can_manage: true });
  assert.equal(cardView(s, "gmail").action?.kind, "connect");
  assert.equal(cardView(s, "drive").action?.kind, "info");
  s.gmail.state = "reconnect";
  assert.equal(cardView(s, "gmail").action?.kind, "reconnect");
});

test("full disconnect only confirms revocation when Google confirmed it", () => {
  assert.match(disconnectMessage(status({ revocation_status: "revoked" })), /access revoked/);
  assert.match(disconnectMessage(status({ revocation_status: "failed" })), /revocation failed/);
  assert.match(disconnectMessage(status({ revocation_status: "not_attempted" })), /not attempted/);
  assert.doesNotMatch(disconnectMessage(status()), /access revoked/);
});

test("personal Sheets and Calendar work independently from Drive management", () => {
  const grant = { state: "connected" as const, can_manage: true, connector_enabled: true, scope_granted: true };
  const s = status({ can_manage: false, sheets: grant, calendar: { ...grant, state: "connecting" } });
  assert.equal(connectedCount(s), 1);
  assert.equal(pollDelay(s), 2000);
  assert.equal(cardView(s, "sheets").action?.label, "Analyze");
  assert.equal(cardView(s, "calendar").action?.kind, "connect");
  assert.equal(cardView({ ...s, calendar: grant }, "calendar").action?.label, "Schedule");
  assert.equal(cardView({ ...s, sheets: { ...grant, connector_enabled: false } }, "sheets").action?.disabled, true);
});

test("Calendar keeps an unconfirmed send checkable until it is confirmed or started over", () => {
  for (const checking of [false, true]) {
    assert.equal(calendarErrorState(checking), "uncertain");
    assert.equal(calendarErrorState(checking, 502), "uncertain");
  }
  // During a check, "not created" may be Google catching up, and other refusals may hide a
  // sent invitation: keep Check delivery (Start over is always offered).
  assert.equal(calendarErrorState(true, 409), "uncertain");
  assert.equal(calendarErrorState(true, 403), "uncertain");
  assert.equal(calendarErrorState(false, 409), "review");
  assert.equal(calendarErrorState(false, 403), "review");
});
