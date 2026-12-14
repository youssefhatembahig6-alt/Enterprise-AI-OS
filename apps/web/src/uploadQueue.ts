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

/**
 * The files to offer again after an upload round: exactly those whose own upload failed.
 * ``results`` is in queue order. Review Dec 10 (F7): matching by file name re-offered a
 * successful file that shared its name (but not its size) with a failed one, so a retry
 * stored it twice.
 */
export function failedFiles<F>(queue: readonly F[], results: readonly { ok: boolean }[]): F[] {
  return queue.filter((_, i) => results[i] !== undefined && !results[i].ok);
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

export interface HeldCapability {
  capability: string;
  scope_department: string | null;
}

/**
 * Departments the signed-in user may upload for: the departments of their
 * ``resource.admin`` grants, or, for a tenant-wide grant, every department the app
 * knows of (from documents, users and the user's own department). Sorted, lower case.
 */
export function uploadDepartments(
  capabilities: readonly HeldCapability[],
  known: readonly (string | null | undefined)[],
): string[] {
  const grants = capabilities.filter((c) => c.capability === "resource.admin");
  const tenantWide = grants.some((g) => g.scope_department === null);
  const source = tenantWide ? known : grants.map((g) => g.scope_department);
  const clean = source.map((d) => (d ?? "").trim().toLowerCase()).filter(Boolean);
  return [...new Set(clean)].sort();
}

export interface GroupOption {
  key: string;
  name: string;
}

/** Group choices: the tenant's groups when listed, else the user's own group keys. */
export function groupOptions(listed: readonly GroupOption[] | null, own: readonly string[]): GroupOption[] {
  const base = listed && listed.length ? listed : own.map((key) => ({ key, name: key }));
  const seen = new Set<string>();
  return base.filter((g) => !seen.has(g.key) && seen.add(g.key)).sort((a, b) => a.key.localeCompare(b.key));
}

/** The summary shown on the closed group dropdown. */
export function groupsSummary(selected: readonly string[], options: readonly GroupOption[]): string {
  if (selected.length === 0) return "No groups selected";
  const names = selected.map((k) => options.find((o) => o.key === k)?.name ?? k);
  return names.length <= 2 ? names.join(", ") : `${names.slice(0, 2).join(", ")} +${names.length - 2} more`;
}

export function departmentLabel(key: string): string {
  if (key.length <= 3) return key.toUpperCase();
  const words = key.replace(/[-_]+/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export interface SalesImportView {
  status: "imported" | "conflict" | "invalid";
  orders: number;
  period_start: string | null;
  period_end: string | null;
  message: string | null;
}

function shortDay(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  const month = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][(m ?? 1) - 1];
  return `${d} ${month} ${y}`;
}

/** One line saying what a file did to the sales data, and how it should look. */
export function salesImportNote(s: SalesImportView | null | undefined): { text: string; tone: "ok" | "warn" } | null {
  if (!s) return null;
  if (s.status === "imported") {
    const period = s.period_start && s.period_end ? ` (${shortDay(s.period_start)} – ${shortDay(s.period_end)})` : "";
    return { text: `Sales data: ${s.orders.toLocaleString("en-US")} orders added${period}`, tone: "ok" };
  }
  const why = s.message ? ` ${s.message}` : "";
  return s.status === "conflict"
    ? { text: `Sales data: not added.${why}`, tone: "warn" }
    : { text: `Sales data: not added, the order table is not valid.${why}`, tone: "warn" };
}

/** The confirmation shown before deleting a file. */
export function deleteQuestion(title: string, s: SalesImportView | null | undefined): string {
  const orders =
    s?.status === "imported" ? ` Its ${s.orders.toLocaleString("en-US")} orders will be removed from the sales data.` : "";
  return `Delete "${title}"? The assistant will no longer find it.${orders}`;
}

/** A file can be indexed for other readers while its administrator cannot read it. */
export function readyFileLabel(doc: { searchable: boolean; can_read: boolean }): string {
  if (!doc.searchable) return "Not searchable";
  return doc.can_read ? "Searchable" : "Manage only";
}
