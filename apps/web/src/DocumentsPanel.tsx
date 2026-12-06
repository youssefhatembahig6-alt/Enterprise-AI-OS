import { Alert, Button, Card, Field, StatusPill, type StatusTone } from "@eaios/ui";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError } from "./api";
import { listDocuments, uploadDocument, type DocumentSummary } from "./reports";
import {
  addFiles,
  chosenLabel,
  formatSize,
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

export function DocumentsPanel({ token, canUpload }: { token: string; canUpload: boolean }) {
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [skipped, setSkipped] = useState<Rejected<File>[]>([]);
  const [results, setResults] = useState<UploadResult[]>([]);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [department, setDepartment] = useState("finance");
  const [classification, setClassification] = useState("internal");
  const [groups, setGroups] = useState("all-staff");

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
          department: department.trim(),
          classification: classification === "unknown" ? null : classification,
          groups: groups.split(",").map((g) => g.trim()).filter(Boolean),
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
              <Field id="doc-dept" label="Department" value={department}
                     onChange={(e) => setDepartment(e.target.value)} />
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
              <Field id="doc-groups" label="Share with groups" value={groups}
                     onChange={(e) => setGroups(e.target.value)} placeholder="all-staff, finance-team" />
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
                </div>
                {doc.error ? <span className="text-xs text-error-fg">{doc.error.message}</span> : null}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}
