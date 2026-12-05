/** The right-click menu: editing entries in text boxes, Copy on selected text, else none. */
import assert from "node:assert/strict";
import { it } from "node:test";
import type { EditFlags } from "electron";
import { editMenu } from "../src/editMenu";

const flags = (over: Partial<EditFlags> = {}): EditFlags => ({
  canUndo: false, canRedo: false, canCut: false, canCopy: false, canPaste: true,
  canDelete: false, canSelectAll: true, canEditRichly: false, ...over,
});

it("offers paste in an empty text box and disables what cannot be done", () => {
  const items = editMenu({ isEditable: true, selectionText: "", editFlags: flags() });
  const enabled = items.filter((i) => i.role && i.enabled).map((i) => i.role);
  assert.deepEqual(enabled, ["paste", "selectAll"]);
  assert.deepEqual(
    items.flatMap((i) => (i.role ? [i.role] : [])),
    ["undo", "redo", "cut", "copy", "paste", "delete", "selectAll"],
  );
});

it("offers only copy on selected text, and nothing elsewhere", () => {
  const editFlags = flags({ canCopy: true });
  assert.deepEqual(editMenu({ isEditable: false, selectionText: "Q1 2026", editFlags }), [{ role: "copy", enabled: true }]);
  assert.deepEqual(editMenu({ isEditable: false, selectionText: " ", editFlags }), []);
});
