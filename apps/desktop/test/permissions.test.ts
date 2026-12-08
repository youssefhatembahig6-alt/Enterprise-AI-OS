// Dec 8 2026: voice questions need the microphone; every other permission stays refused.
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { allowPermission } from "../src/permissions.js";

const APP = "app://eaios/";

describe("window permissions", () => {
  it("allows the microphone for the app's own page", () => {
    assert.equal(allowPermission("media", { mediaTypes: ["audio"], requestingUrl: `${APP}index.html` }, APP), true);
  });
  it("refuses the camera, screen capture and unspecified media", () => {
    for (const mediaTypes of [["video"], ["audio", "video"], []]) {
      assert.equal(allowPermission("media", { mediaTypes, requestingUrl: `${APP}index.html` }, APP), false);
    }
    assert.equal(allowPermission("media", { requestingUrl: `${APP}index.html` }, APP), false);
  });
  it("refuses any other page and any other permission", () => {
    assert.equal(allowPermission("media", { mediaTypes: ["audio"], requestingUrl: "https://example.com/" }, APP), false);
    assert.equal(allowPermission("media", { mediaTypes: ["audio"], requestingUrl: "app://eaios.evil/" }, APP), false);
    for (const p of ["notifications", "geolocation", "clipboard-read", "openExternal"]) {
      assert.equal(allowPermission(p, { mediaTypes: ["audio"], requestingUrl: `${APP}index.html` }, APP), false);
    }
  });
});
