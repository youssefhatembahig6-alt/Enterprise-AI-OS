/** The window menu bar. The app navigates with its own dock and controls, so Linux and Windows
 * get no menu bar at all: Electron's default one (File, Edit, View, Window) only duplicated a
 * few commands and added Reload (Ctrl+R), which signs the person out because the session lives
 * in memory. Copy, paste, undo and select-all still work in text boxes there without a menu, and
 * the right-click menu (editMenu.ts) stays. macOS always shows a menu bar and needs the Edit
 * roles for Cmd+C/V, so it keeps a minimal app and Edit menu. */

import type { MenuItemConstructorOptions } from "electron";

export function applicationMenu(platform: NodeJS.Platform): MenuItemConstructorOptions[] | null {
  if (platform !== "darwin") return null;
  return [
    { role: "appMenu" },
    {
      role: "editMenu",
      submenu: [
        { role: "undo" },
        { role: "redo" },
        { type: "separator" },
        { role: "cut" },
        { role: "copy" },
        { role: "paste" },
        { role: "selectAll" },
      ],
    },
    { role: "windowMenu" },
  ];
}
