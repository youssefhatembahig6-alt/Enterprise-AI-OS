/**
 * Notices changes anywhere below a folder. It only says "something changed"; the scan
 * finds out what.
 *
 * Windows and macOS watch a whole tree natively. On Linux, Node emulates that in
 * JavaScript, and since Node 24.23 (Electron 43.9, 44.12 and 45.6) the emulation throws
 * inside its own event callback when a watched directory becomes unreadable. Neither
 * ``try`` nor the watcher's ``error`` event can catch that, and Electron answers it with a
 * modal dialog that stops the main process. So on Linux each directory gets its own plain
 * watcher, which reads nothing itself. The scan adds a directory before listing it: a
 * change is then either in that listing or reported here.
 */

import { watch, type FSWatcher } from "node:fs";
import path from "node:path";

const nativeTree = process.platform === "win32" || process.platform === "darwin";

export class TreeWatcher {
  private readonly watchers = new Map<string, FSWatcher>();
  private closed = false;

  /** Throws if the root cannot be watched. */
  constructor(
    private readonly root: string,
    private readonly onChange: () => void,
  ) {
    this.open(root);
  }

  private open(dir: string): void {
    const watcher = watch(dir, { recursive: nativeTree }, (event, name) => {
      // An entry was created, deleted or replaced: a watcher under that name may belong
      // to a directory that is no longer there. The next scan adds the current one.
      if (!nativeTree && event === "rename" && name) this.drop(path.join(dir, name));
      this.onChange();
    });
    watcher.on("error", () => undefined); // the periodic rescan still finds changes
    this.watchers.set(dir, watcher);
  }

  private drop(dir: string): void {
    for (const [known, watcher] of this.watchers) {
      if (known !== this.root && (known === dir || known.startsWith(dir + path.sep))) {
        watcher.close();
        this.watchers.delete(known);
      }
    }
  }

  /** The scan is about to list ``dir``. */
  add(dir: string): void {
    if (nativeTree || this.closed || this.watchers.has(dir)) return;
    try {
      this.open(dir);
    } catch {
      // Unreadable, gone, or the system's watch limit: rely on the periodic rescan, and
      // try again in the next scan.
    }
  }

  /** A scan finished: stop watching directories it no longer visits. */
  keep(visited: ReadonlySet<string>): void {
    if (nativeTree) return;
    for (const [dir, watcher] of this.watchers) {
      if (dir !== this.root && !visited.has(dir)) {
        watcher.close();
        this.watchers.delete(dir);
      }
    }
  }

  close(): void {
    this.closed = true;
    for (const watcher of this.watchers.values()) watcher.close();
    this.watchers.clear();
  }
}
