import { Alert, Button, Card, StatusPill, type StatusTone } from "@eaios/ui";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { admin } from "./admin";
import { ApiError, type Identity } from "./api";
import { deleteDocument, listDocuments, uploadDocument, type DocumentSummary } from "./reports";
import {
  addFiles,
  chosenLabel,
  deleteQuestion,
  departmentLabel,
  formatSize,
  groupOptions,
  groupsSummary,
  salesImportNote,
  uploadDepartments,
  type GroupOption,
  UPLOAD_EXTENSIONS,
  uploadButtonLabel,
  type Rejected,
} from "./uploadQueue";

interface UploadResult {
  name: string;
  ok: boolean;
  message?: string;
}

const IN_PROGRESS = new Set(["queued", "parsing", "indexing"]);

function statusTone(doc: DocumentSummary): StatusTone {
  if (doc.status === "ready") return doc.searchable ? "ok" : "warn";
  if (IN_PROGRESS.has(doc.status)) return "unknown";
  return "error";
}

function statusLabel(doc: DocumentSummary): string {
  if (doc.status === "ready" && doc.permission_state === "unknown") return "Indexed · sharing not set";
  if (doc.status === "ready") return doc.searchable ? "Searchable" : "Not searchable";
  if (doc.status === "needs_ocr") return "Needs OCR";
  if (IN_PROGRESS.has(doc.status)) return `Ingesting (${doc.status})`;
  return doc.status === "failed" ? "Failed" : doc.status;
}

async function toBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}

export function DocumentsPanel({
  token,
  canUpload,
  identity,
}: {
  token: string;
  canUpload: boolean;
  identity: Identity;
}) {
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [skipped, setSkipped] = useState<Rejected<File>[]>([]);
  const [results, setResults] = useState<UploadResult[]>([]);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [department, setDepartment] = useState("");
  const [classification, setClassification] = useState("internal");
  const [groups, setGroups] = useState<string[]>(["all-staff"]);
  const [listedGroups, setListedGroups] = useState<GroupOption[] | null>(null);
  const [knownDepartments, setKnownDepartments] = useState<string[]>([]);

  const refresh = useCallback(async () => {
    try {
      setDocs(await listDocuments(token));
    } catch {
      setError("Could not load documents.");
    }
  }, [token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!canUpload) return;
    let live = true;
    admin
      .groups(token)
      .then((g) => live && setListedGroups(g.map(({ key, name }) => ({ key, name }))))
      .catch(() => live && setListedGroups(null));
    admin
      .users(token)
      .then((u) => live && setKnownDepartments(u.map((x) => x.department ?? "")))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [token, canUpload]);

  const departments = uploadDepartments(identity.capabilities, [
    ...knownDepartments,
    ...docs.map((d) => d.department),
    identity.attributes.department,
  ]);
  const chosenDepartment = departments.includes(department) ? department : (departments[0] ?? "");
  const groupChoices = groupOptions(listedGroups, identity.groups);
  const toggleGroup = (key: string) =>
    setGroups((current) => (current.includes(key) ? current.filter((g) => g !== key) : [...current, key]));

  useEffect(() => {
    if (!docs.some((d) => IN_PROGRESS.has(d.status))) return;
    const timer = setInterval(() => void refresh(), 1500);
    return () => clearInterval(timer);
  }, [docs, refresh]);

  const pick = (picked: FileList | null) => {
    if (!picked || picked.length === 0) return;
    const { chosen, rejected } = addFiles(files, Array.from(picked), docs.map((d) => d.title));
    setFiles(chosen);
    setSkipped(rejected);
    setResults([]);
    if (fileInput.current) fileInput.current.value = "";
  };

  const removeDocument = async (doc: DocumentSummary) => {
    if (!window.confirm(deleteQuestion(doc.title, doc.sales_orders))) return;
    setDeleting(doc.document_id);
    setError(null);
    try {
      await deleteDocument(token, doc.document_id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : `Could not delete ${doc.title}.`);
    } finally {
      setDeleting(null);
      await refresh();
    }
  };

  const remove = (index: number) => setFiles((current) => current.filter((_, i) => i !== index));

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (files.length === 0 || progress) return;
    setError(null);
    setSkipped([]);
    const queue = files;
    const done: UploadResult[] = [];
    for (const [i, file] of queue.entries()) {
      setProgress({ done: i, total: queue.length });
      try {
        await uploadDocument(token, {
          filename: file.name,
          contentBase64: await toBase64(file),
          department: chosenDepartment,
          classification: classification === "unknown" ? null : classification,
          groups,
          departmentRestricted: false,
          countries: [],
        });
        done.push({ name: file.name, ok: true });
      } catch (err) {
        done.push({
          name: file.name,
          ok: false,
          message: err instanceof ApiError ? err.message : "Upload failed.",
        });
      }
      setResults([...done]);
    }
    setFiles(queue.filter((f) => done.some((r) => r.name === f.name && !r.ok)));
    setProgress(null);
    await refresh();
  };

  return (
    <Card title="Documents">
      <div className="flex flex-col gap-4">
        {canUpload ? (
          <form className="flex flex-col gap-3" onSubmit={(e) => void submit(e)}>
            <div className="flex flex-col gap-2">
              <span className="text-sm font-medium">
                Upload (PDF with a text layer, Markdown, text, CSV or XLSX; up to 10 MB each)
              </span>
              <input
                ref={fileInput}
                id="doc-file"
                type="file"
                multiple
                accept={UPLOAD_EXTENSIONS.join(",")}
                className="sr-only"
                tabIndex={-1}
                onChange={(e) => pick(e.target.files)}
              />
              <div className="flex flex-wrap items-center gap-3">
                <Button
                  type="button"
                  variant="secondary"
                  disabled={progress !== null}
                  onClick={() => fileInput.current?.click()}
                >
                  {files.length ? "Add more files" : "Choose files"}
                </Button>
                <span className="text-sm text-muted-fg">{chosenLabel(files.length)}</span>
                {files.length > 1 && !progress ? (
                  <button type="button" className="text-sm text-muted-fg underline" onClick={() => setFiles([])}>
                    Clear
                  </button>
                ) : null}
              </div>
              {files.length ? (
                <ul className="flex flex-col divide-y divide-border rounded-md border border-border text-sm">
                  {files.map((f, i) => (
                    <li key={`${f.name}-${f.size}`} className="flex items-center justify-between gap-3 px-3 py-1.5">
                      <span className="truncate">{f.name}</span>
                      <span className="flex shrink-0 items-center gap-3 text-xs text-muted-fg">
                        {formatSize(f.size)}
                        {!progress ? (
                          <button
                            type="button"
                            aria-label={`Remove ${f.name}`}
                            className="rounded px-1 text-base leading-none hover:text-fg"
                            onClick={() => remove(i)}
                          >
                            ×
                          </button>
                        ) : null}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : null}
              {skipped.length ? (
                <ul className="flex flex-col gap-0.5 text-xs text-warn-fg">
                  {skipped.map((r) => (
                    <li key={`${r.file.name}-${r.file.size}`}>
                      Skipped {r.file.name}: {r.reason}.
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="flex flex-col gap-1.5">
                <label htmlFor="doc-dept" className="text-sm font-medium">Department</label>
                <select id="doc-dept" className="h-10 rounded-md border border-border bg-bg px-2 text-sm"
                        value={chosenDepartment} disabled={departments.length <= 1}
                        onChange={(e) => setDepartment(e.target.value)}>
                  {departments.length === 0 ? <option value="">No department</option> : null}
                  {departments.map((d) => (
                    <option key={d} value={d}>{departmentLabel(d)}</option>
                  ))}
                </select>
              </div>
              <div className="flex flex-col gap-1.5">
                <label htmlFor="doc-class" className="text-sm font-medium">Classification</label>
                <select id="doc-class" className="h-10 rounded-md border border-border bg-bg px-2 text-sm"
                        value={classification} onChange={(e) => setClassification(e.target.value)}>
                  <option value="public">Public</option>
                  <option value="internal">Internal</option>
                  <option value="confidential">Confidential</option>
                  <option value="restricted">Restricted</option>
                  <option value="unknown">Decide later (not searchable)</option>
                </select>
              </div>
              <div className="flex flex-col gap-1.5">
                <span id="doc-groups-label" className="text-sm font-medium">Share with groups</span>
                <details className="group relative">
                  <summary
                    aria-labelledby="doc-groups-label"
                    className="flex h-10 cursor-pointer list-none items-center justify-between gap-2 rounded-md border border-border bg-bg px-3 text-sm"
                  >
                    <span className="truncate">{groupsSummary(groups, groupChoices)}</span>
                    <span aria-hidden className="text-xs text-muted-fg group-open:rotate-180">▾</span>
                  </summary>
                  <ul className="absolute z-10 mt-1 max-h-60 w-full overflow-auto rounded-md border border-border bg-card py-1 text-sm shadow-lg">
                    {groupChoices.length === 0 ? (
                      <li className="px-3 py-1.5 text-muted-fg">No groups</li>
                    ) : null}
                    {groupChoices.map((g) => (
                      <li key={g.key}>
                        <label
                          title={g.key}
                          className="flex cursor-pointer items-center gap-2 px-3 py-1.5 hover:bg-muted"
                        >
                          <input type="checkbox" checked={groups.includes(g.key)} onChange={() => toggleGroup(g.key)} />
                          <span>{g.name}</span>
                        </label>
                      </li>
                    ))}
                  </ul>
                </details>
              </div>
            </div>
            <div>
              <Button type="submit" disabled={progress !== null || files.length === 0}>
                {uploadButtonLabel(files.length, progress)}
              </Button>
            </div>
            {results.length ? (
              <ul className="flex flex-col gap-0.5 text-xs">
                {results.map((r, i) => (
                  <li key={`${r.name}-${i}`} className={r.ok ? "text-ok-fg" : "text-error-fg"}>
                    {r.ok ? `Uploaded ${r.name}` : `${r.name} failed: ${r.message}`}
                  </li>
                ))}
              </ul>
            ) : null}
          </form>
        ) : null}
        {error ? <Alert>{error}</Alert> : null}
        {docs.length === 0 ? (
          <p className="text-sm text-muted-fg">No documents you can see yet.</p>
        ) : (
          <ul className="divide-y divide-border text-sm">
            {docs.map((doc) => (
              <li key={doc.document_id} className="flex flex-col gap-1 py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{doc.title}</span>
                  <StatusPill tone={statusTone(doc)}>{statusLabel(doc)}</StatusPill>
                  <span className="text-xs text-muted-fg">
                    {doc.classification} · {doc.department} · v{doc.current_version}
                  </span>
                  {doc.can_administer ? (
                    <button
                      type="button"
                      className="ml-auto rounded px-2 py-0.5 text-xs text-error-fg hover:bg-muted disabled:opacity-50"
                      disabled={deleting !== null}
                      aria-label={`Delete ${doc.title}`}
                      onClick={() => void removeDocument(doc)}
                    >
                      {deleting === doc.document_id ? "Deleting…" : "Delete"}
                    </button>
                  ) : null}
                </div>
                {doc.error ? <span className="text-xs text-error-fg">{doc.error.message}</span> : null}
                {(() => {
                  const note = salesImportNote(doc.sales_orders);
                  return note ? (
                    <span className={`text-xs ${note.tone === "ok" ? "text-ok-fg" : "text-warn-fg"}`}>{note.text}</span>
                  ) : null;
                })()}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}
