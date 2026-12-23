/**
 * The Files list of one signed-in account (BUG-005). "Nothing has arrived yet" and "there
 * are no files" are different states: the page may say that there are none only after the
 * server said so.
 *
 * Only the newest request can change the list. A refresh replaces the request before it, so
 * a reply from before a deletion or a permission change never overwrites a later one, and
 * nothing that arrives after ``open``'s cleanup is used.
 */
import { ApiError } from "./api.js";
import type { DocumentSummary } from "./reports.js";

export interface FilesListState {
  /** Null until the server's first answer: nothing is known about this account's files. */
  files: DocumentSummary[] | null;
  /** The request in progress: the user waits for a "load"; a "poll" only follows processing. */
  pending: "load" | "poll" | null;
  /** The last request failed. Files that are still shown may be out of date. */
  failed: boolean;
}

export interface FilesList {
  getState: () => FilesListState;
  subscribe: (listener: () => void) => () => void;
  /** Start with a first load. The returned function stops the list and forgets its files. */
  open: () => () => void;
  /** Read the list again now, also when an older request is still running. */
  refresh: () => Promise<void>;
  /** Follow files in processing: does nothing while another request is running. */
  poll: () => Promise<void>;
}

const START: FilesListState = { files: null, pending: "load", failed: false };

/** The server refused this account, so nothing it sent earlier may stay on screen. */
const refused = (err: unknown) => err instanceof ApiError && (err.status === 401 || err.status === 403);

export function createFilesList(fetchFiles: (signal: AbortSignal) => Promise<DocumentSummary[]>): FilesList {
  let state = START;
  let opened = false;
  let request: AbortController | null = null;
  const listeners = new Set<() => void>();
  const update = (next: FilesListState) => {
    state = next;
    for (const listener of listeners) listener();
  };
  const load = async (pending: "load" | "poll") => {
    if (!opened) return;
    request?.abort();
    const mine = new AbortController();
    request = mine;
    update({ ...state, pending });
    let next: FilesListState;
    try {
      next = { files: await fetchFiles(mine.signal), pending: null, failed: false };
    } catch (err) {
      next = { files: refused(err) ? null : state.files, pending: null, failed: true };
    }
    if (request !== mine) return; // replaced by a newer request, or closed
    request = null;
    update(next);
  };
  return {
    getState: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    open: () => {
      opened = true;
      void load("load");
      return () => {
        opened = false;
        request?.abort();
        request = null;
        state = START;
      };
    },
    refresh: () => load("load"),
    poll: () => (request ? Promise.resolve() : load("poll")),
  };
}

export type FilesView = "loading" | "failed" | "empty" | "files";

export function filesView({ files, pending }: FilesListState): FilesView {
  if (files) return files.length > 0 ? "files" : "empty";
  return pending ? "loading" : "failed";
}

const IN_PROGRESS = new Set(["queued", "parsing", "indexing"]);

export const inProgress = (file: Pick<DocumentSummary, "status">) => IN_PROGRESS.has(file.status);
