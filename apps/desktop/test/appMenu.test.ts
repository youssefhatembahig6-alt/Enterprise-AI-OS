/** The window menu bar: none on Linux and Windows; a minimal app and Edit menu on macOS. */
import assert from "node:assert/strict";
import { it } from "node:test";
import { applicationMenu } from "../src/appMenu";

it("shows no File / Edit / View / Window bar on Linux and Windows", () => {
  assert.equal(applicationMenu("linux"), null);
  assert.equal(applicationMenu("win32"), null);
});

it("keeps only the app, Edit and Window menus on macOS, without Reload or developer tools", () => {
  const menu = applicationMenu("darwin");
  assert.ok(menu);
  assert.deepEqual(menu.map((m) => m.role), ["appMenu", "editMenu", "windowMenu"]);
  const roles = JSON.stringify(menu);
  assert.doesNotMatch(roles, /reload|toggleDevTools|viewMenu|fileMenu/i);
  assert.match(roles, /"copy"/);
  assert.match(roles, /"paste"/);
});
