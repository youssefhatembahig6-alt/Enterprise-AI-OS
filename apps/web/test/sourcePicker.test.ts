// The composer's connector popover: its rows, search, choices and placement.
import assert from "node:assert/strict";
import { test } from "node:test";
import { usableSources } from "../src/consultant.js";
import type { GoogleStatus } from "../src/google.js";
import { liveAvailability, type Provider, type ProviderStatus } from "../src/integrations.js";
import { place } from "../src/popoverPlace.js";
import { chooseOne, type PickerInput, pickerRows, searchRows, toggleMany } from "../src/sourcePicker.js";

function live(provider: Provider, state: ProviderStatus["state"], over: Partial<ProviderStatus> = {}): ProviderStatus {
  return {
    provider, state, tenant_enabled: state !== "disabled", scope: "tenant", configured: true,
    operations: {}, sources: 1, connection: null, can_connect: true, can_manage: false, ...over,
  } as ProviderStatus;
}

const google: GoogleStatus = {
  available: true, unavailable_reason: null, fake_google: false, can_manage: false, account: "a@example.test",
  connection_status: "active", last_error_code: null, revocation_status: null, connected_at: null,
  drive: {
    state: "connected", connector_enabled: true, scope_granted: true,
    source: { source_id: "s", name: "PDFs", state: "ready", indexed: 2, skipped: 0, last_verified_sync_at: null, last_error_code: null },
  },
  gmail: { state: "disconnected", connector_enabled: false, scope_granted: false, live_send_enabled: false, sender: null, can_send: false, allowed_recipients: [] },
};

const input = (over: Partial<PickerInput> = {}): PickerInput => ({
  mode: "normal", sources: "company", consultSources: ["documents"], consultantOn: true, google,
  integrations: { fake: false, providers: { slack: live("slack", "disabled") } },
  enabled: ["github"], canAdmin: false, desktop: false, ...over,
});
const row = (p: PickerInput, key: string) => pickerRows(p).find((r) => r.key === key);

test("only real, enabled sources are listed", () => {
  const keys = pickerRows(input()).map((r) => r.key);
  assert.deepEqual(keys, ["company", "drive", "github"]);
  assert.equal(pickerRows(input({ google: null, integrations: null, enabled: undefined })).length, 1);
});

test("normal chat has one source, and it is never left without one", () => {
  assert.deepEqual([row(input(), "company")?.checked, row(input(), "drive")?.checked], [true, false]);
  assert.equal(chooseOne("company", "drive"), "drive");
  assert.equal(chooseOne("drive", "drive"), "company");
  assert.equal(chooseOne("company", "company"), "company");
  const drive = pickerRows(input({ sources: "drive" })).filter((r) => r.checked);
  assert.deepEqual(drive.map((r) => r.key), ["drive"]);
});

test("the consultant takes several sources, and none is added back in silence", () => {
  const rows = pickerRows(input({ mode: "consultant" }));
  assert.deepEqual(rows.filter((r) => r.checked).map((r) => r.key), ["documents"]);
  assert.equal(rows.find((r) => r.key === "drive")?.choice, "none");
  assert.deepEqual(toggleMany(["documents"], "policies"), ["documents", "policies"]);
  assert.deepEqual(toggleMany(["documents"], "documents"), []);
  assert.deepEqual(usableSources([], { odoo: true }), []);
  assert.deepEqual(usableSources(["odoo"], { odoo: false }), []); // lost access: not replaced
});

test("a dashboard question is tied to the sales data", () => {
  const rows = pickerRows(input({ mode: "view" }));
  assert.deepEqual(rows.filter((r) => r.choice !== "none").map((r) => [r.key, r.checked, r.disabled]), [["company", true, true]]);
  assert.equal(rows.find((r) => r.key === "drive")?.status, "Not used here");
});

test("an expired or missing connection offers the way back, not a switch", () => {
  const at = (state: ProviderStatus["state"]) => row(input({ integrations: { fake: false, providers: { jira: live("jira", state) } } }), "jira");
  for (const state of ["expired", "disconnected"] as const) {
    const shown = at(state);
    assert.equal(shown?.choice, "none", state);
    assert.equal(shown?.checked, false, state);
    assert.ok(shown?.action ?? shown?.status, state);
  }
});

test("a connected source that cannot be read yet is neither offered nor sent", () => {
  const read = { "jira.search_issues": true, "slack.read_channel_history": true };
  const site = { selected: null, available: [] } as unknown as ProviderStatus["sites"];
  const cases: [Provider, Partial<ProviderStatus>, string][] = [
    ["jira", { scope: "user", identity_mapped: false }, "Waiting for approval"],
    ["jira", { scope: "user", identity_mapped: true, sites: site }, "Choose a site"],
    ["slack", { identity_mapped: false }, "Not linked"],
    ["slack", { identity_mapped: false, can_manage: true }, "Not linked"],
    ["slack", { identity_mapped: true, sources: 0 }, "No sources"],
  ];
  for (const [provider, over, label] of cases) {
    const integrations = { fake: false, providers: { [provider]: live(provider, "connected", { operations: read, ...over }) } };
    const shown = row(input({ mode: "consultant", consultSources: [provider], integrations }), provider);
    assert.deepEqual([shown?.choice, shown?.checked, shown?.status], ["none", false, label]);
    assert.deepEqual(usableSources([provider], liveAvailability(integrations)), [], label);
  }
  const ready = { fake: false, providers: { slack: live("slack", "connected", { operations: read, identity_mapped: true }) } };
  assert.deepEqual(usableSources(["slack"], liveAvailability(ready)), ["slack"]);
});

test("search matches any part of a name in any case", () => {
  const rows = pickerRows(input());
  assert.deepEqual(searchRows(rows, " GOOG ").map((r) => r.key), ["drive"]);
  assert.equal(searchRows(rows, "").length, rows.length);
  assert.deepEqual(searchRows(rows, "zzz"), []);
});

test("the popover opens above, flips when there is no room, and stays in the window", () => {
  const at = (left: number, top: number) => ({ left, right: left + 36, top, bottom: top + 36 });
  const size = { width: 278, height: 400 };
  const screen = { width: 390, height: 844 };
  assert.equal(place(at(40, 700), size, screen, "above").side, "above");
  assert.deepEqual(place(at(40, 60), size, screen, "above"), { left: 40, top: 104, maxHeight: 732, side: "below" });
  assert.equal(place(at(350, 700), size, screen, "above").left, 390 - 278 - 8);
  assert.equal(place(at(40, 700), size, screen, "above", "right").left, 8);
  const tight = place(at(40, 200), size, { width: 390, height: 400 }, "above");
  assert.ok(tight.maxHeight < size.height);
});
