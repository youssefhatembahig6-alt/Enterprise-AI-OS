// Choosing several files for the Documents panel. Live 2026-12-06: the panel took one
// file at a time behind a bare browser file input, and the same test files were uploaded
// three times (14 copies). Files are now checked when chosen: unsupported types, files
// over the API's 10 MB limit, files already chosen and files already in Documents are
// set aside with a reason instead of being uploaded again.

/** Upload extensions the panel offers (the API's document types). */
export const UPLOAD_EXTENSIONS = [".pdf", ".md", ".markdown", ".txt", ".csv", ".xlsx"] as const;
/** The API's limit per file (backend MAX_UPLOAD_BYTES). */
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

export interface ChosenFile {
  name: string;
  size: number;
}

export interface Rejected<F extends ChosenFile> {
  file: F;
  reason: string;
}

/** The document title the API gives an upload: the file name without its extension. */
export function titleFromFilename(filename: string): string {
  return filename.replace(/\.[A-Za-z0-9]+$/, "").trim() || "Untitled";
}

function extensionOf(name: string): string {
  const match = /\.[^.]+$/.exec(name);
  return match ? match[0].toLowerCase() : "";
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * Add newly picked files to the ones already chosen. Returns the new chosen list and the
 * picked files that were set aside, each with the reason.
 */
export function addFiles<F extends ChosenFile>(
  chosen: readonly F[],
  picked: readonly F[],
  existingTitles: readonly string[],
): { chosen: F[]; rejected: Rejected<F>[] } {
  const titles = new Set(existingTitles.map((t) => t.trim().toLowerCase()));
  const next = [...chosen];
  const rejected: Rejected<F>[] = [];
  for (const file of picked) {
    const ext = extensionOf(file.name);
    if (!(UPLOAD_EXTENSIONS as readonly string[]).includes(ext)) {
      rejected.push({ file, reason: `${ext || "no extension"} files can't be uploaded here` });
    } else if (file.size > MAX_UPLOAD_BYTES) {
      rejected.push({ file, reason: `${formatSize(file.size)} is over the 10 MB limit` });
    } else if (file.size === 0) {
      rejected.push({ file, reason: "the file is empty" });
    } else if (next.some((c) => c.name === file.name && c.size === file.size)) {
      rejected.push({ file, reason: "already chosen" });
    } else if (titles.has(titleFromFilename(file.name).toLowerCase())) {
      rejected.push({ file, reason: "a document with this name is already in Documents" });
    } else {
      next.push(file);
    }
  }
  return { chosen: next, rejected };
}

export function chosenLabel(count: number): string {
  if (count === 0) return "No files chosen";
  return count === 1 ? "1 file chosen" : `${count} files chosen`;
}

export function uploadButtonLabel(count: number, busy: { done: number; total: number } | null): string {
  if (busy) return `Uploading ${Math.min(busy.done + 1, busy.total)} of ${busy.total}…`;
  if (count <= 1) return "Upload";
  return `Upload ${count} files`;
}
