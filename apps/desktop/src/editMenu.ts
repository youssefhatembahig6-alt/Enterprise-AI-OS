/** The right-click menu: Electron shows none by itself. Text boxes get the usual editing
 * entries, selected text elsewhere gets Copy, and anything else gets no menu. */

import type { ContextMenuParams, MenuItemConstructorOptions } from "electron";

export function editMenu(
  params: Pick<ContextMenuParams, "isEditable" | "selectionText" | "editFlags">,
): MenuItemConstructorOptions[] {
  const can = params.editFlags;
  if (!params.isEditable) {
    return params.selectionText.trim() ? [{ role: "copy", enabled: can.canCopy }] : [];
  }
  return [
    { role: "undo", enabled: can.canUndo },
    { role: "redo", enabled: can.canRedo },
    { type: "separator" },
    { role: "cut", enabled: can.canCut },
    { role: "copy", enabled: can.canCopy },
    { role: "paste", enabled: can.canPaste },
    { role: "delete", enabled: can.canDelete },
    { type: "separator" },
    { role: "selectAll", enabled: can.canSelectAll },
  ];
}
