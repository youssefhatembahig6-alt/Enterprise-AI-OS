import { Alert, Button, StatusPill, type StatusTone } from "@eaios/ui";
import { useEffect, useRef, useState, useSyncExternalStore, type FormEvent } from "react";
import { admin } from "./admin";
import { ApiError, type Identity } from "./api";
import { createFilesList, filesView, inProgress } from "./filesList";
import { deleteDocument, listDocuments, uploadDocument, type DocumentSummary } from "./reports";
import {
  failedFiles,
  addFiles,
  chosenLabel,
  deleteQuestion,
  departmentLabel,
  formatSize,
  groupOptions,
  groupsSummary,
  salesImportNote,
  readyFileLabel,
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

const NO_FILES: DocumentSummary[] = [];
const POLL_MS = 1500;

function statusTone(doc: DocumentSummary): StatusTone {
  if (doc.status === "ready") return doc.searchable && doc.can_read ? "ok" : "warn";
  if (inProgress(doc)) return "unknown";
  return "error";
}

function statusLabel(doc: DocumentSummary): string {
  if (doc.status === "ready" && doc.permission_state === "unknown") return "Indexed · sharing not set";
  if (doc.status === "ready") return readyFileLabel(doc);
  if (doc.status === "needs_ocr") return "Needs OCR";
  if (inProgress(doc)) return `Ingesting (${doc.status})`;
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

interface Props {
  token: string;
  canUpload: boolean;
  identity: Identity;
}

/** Another account or session starts from nothing: no file, choice or result of the one
 * before it stays, not even for the first frame. */
export function DocumentsPanel(props: Props) {
  const { identity, token } = props;
  return <AccountFiles key={`${identity.tenant.id} ${identity.user_id} ${token}`} {...props} />;
}

function AccountFiles({ token, canUpload, identity }: Props) {
  const [list] = useState(() => createFilesList((signal) => listDocuments(token, signal)));
  const state = useSyncExternalStore(list.subscribe, list.getState);
  const docs = state.files ?? NO_FILES;
  const view = filesView(state);
  const refreshing = state.files !== null && state.pending === "load";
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
  const [filter, setFilter] = useState("");

  useEffect(() => list.open(), [list]);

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
    if (state.pending || !state.files?.some(inProgress)) return;
    const timer = setTimeout(() => void list.poll(), POLL_MS);
    return () => clearTimeout(timer);
  }, [state, list]);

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
      await list.refresh();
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
    setFiles(failedFiles(queue, done));
    setProgress(null);
    await list.refresh();
  };

  const shown = docs.filter((d) => {
    const f = filter.trim().toLowerCase();
    return !f || [d.title, d.department, d.classification].some((v) => v.toLowerCase().includes(f));
  });
  const clsTone = (c: string) => (c === "restricted" ? "crit" : c === "confidential" ? "warn" : c === "public" ? "ok" : "");

  return (
    <>
      {canUpload ? (
        <form className="card upload" onSubmit={(e) => void submit(e)}>
          <h3>
            Upload documents
          </h3>
          <p className="muted small">PDF with a text layer, Markdown, text, CSV or XLSX; up to 10 MB each.</p>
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
          <div className="row-btns">
            <Button type="button" disabled={progress !== null} onClick={() => fileInput.current?.click()}>
              {files.length ? "Add more files" : "Choose files"}
            </Button>
            <span className="muted small">{chosenLabel(files.length)}</span>
            {files.length > 1 && !progress ? (
              <button type="button" className="btn sm" onClick={() => setFiles([])}>
                Clear
              </button>
            ) : null}
          </div>
          {files.length ? (
            <ul className="chosen">
              {files.map((f, i) => (
                <li key={`${f.name}-${f.size}`} className="qitem">
                  <span>{f.name}</span>
                  <span className="muted small">{formatSize(f.size)}</span>
                  {!progress ? (
                    <button type="button" aria-label={`Remove ${f.name}`} className="ib xs" onClick={() => remove(i)}>
                      ×
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          {skipped.length ? (
            <ul className="small warn-text">
              {skipped.map((r) => (
                <li key={`${r.file.name}-${r.file.size}`}>
                  Skipped {r.file.name}: {r.reason}.
                </li>
              ))}
            </ul>
          ) : null}
          <div className="grid3">
            <div>
              <label htmlFor="doc-dept" className="l">Department</label>
              <select id="doc-dept" className="f" value={chosenDepartment} disabled={departments.length <= 1}
                      onChange={(e) => setDepartment(e.target.value)}>
                {departments.length === 0 ? <option value="">No department</option> : null}
                {departments.map((d) => (
                  <option key={d} value={d}>{departmentLabel(d)}</option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="doc-class" className="l">Classification</label>
              <select id="doc-class" className="f" value={classification} onChange={(e) => setClassification(e.target.value)}>
                <option value="public">Public</option>
                <option value="internal">Internal</option>
                <option value="confidential">Confidential</option>
                <option value="restricted">Restricted</option>
                <option value="unknown">Decide later (not searchable)</option>
              </select>
            </div>
            <div>
              <span id="doc-groups-label" className="l">Share with groups</span>
              <details className="dropdown">
                <summary aria-labelledby="doc-groups-label" className="f">
                  <span className="truncate">{groupsSummary(groups, groupChoices)}</span>
                  <span aria-hidden className="muted">▾</span>
                </summary>
                <ul>
                  {groupChoices.length === 0 ? <li className="muted">No groups</li> : null}
                  {groupChoices.map((g) => (
                    <li key={g.key}>
                      <label title={g.key}>
                        <input type="checkbox" checked={groups.includes(g.key)} onChange={() => toggleGroup(g.key)} />
                        <span>{g.name}</span>
                      </label>
                    </li>
                  ))}
                </ul>
              </details>
            </div>
          </div>
          <div className="mfoot start">
            <Button type="submit" disabled={progress !== null || files.length === 0}>
              {uploadButtonLabel(files.length, progress)}
            </Button>
          </div>
          {results.length ? (
            <ul className="small">
              {results.map((r, i) => (
                <li key={`${r.name}-${i}`} className={r.ok ? "ok-text" : "crit-text"}>
                  {r.ok ? `Uploaded ${r.name}` : `${r.name} failed: ${r.message}`}
                </li>
              ))}
            </ul>
          ) : null}
        </form>
      ) : null}
      <div className="card" aria-busy={state.pending === "load"}>
        <div className="files-bar">
          <input
            className="f"
            placeholder="Filter files…"
            aria-label="Filter files"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <button type="button" className="btn" disabled={state.pending === "load"} onClick={() => void list.refresh()}>
            {refreshing ? <span className="spin" aria-hidden /> : null}
            {refreshing ? "Refreshing…" : "Refresh"}
          </button>
        </div>
        {error ? <Alert>{error}</Alert> : null}
        {state.failed && state.pending !== "load" ? (
          <Alert>
            {state.files ? "Could not refresh the list. It may be out of date." : "Could not load your files."}{" "}
            <button type="button" className="btn sm" onClick={() => void list.refresh()}>
              Try again
            </button>
          </Alert>
        ) : null}
        {view === "loading" ? (
          <p className="muted files-loading" role="status">
            <span className="spin" aria-hidden /> Loading files…
          </p>
        ) : view === "failed" ? null : view === "empty" ? (
          <p className="muted">No documents you can see yet.</p>
        ) : shown.length === 0 ? (
          <p className="muted">No files match “{filter.trim()}”.</p>
        ) : (
          <div className="tw">
            <table className="docs">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Classification</th>
                  <th>Department</th>
                  <th>Status</th>
                  <th className="n">Version</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((doc) => {
                  const note = salesImportNote(doc.sales_orders);
                  return (
                    <tr key={doc.document_id}>
                      <td className="name">
                        <span className="nm">
                          <svg className="i" viewBox="0 0 24 24" aria-hidden>
                            <path d="M4 4h7a3 3 0 0 1 3 3v13a2 2 0 0 0-2-2H4zM20 4h-6" />
                          </svg>
                          <span title={doc.title}>{doc.title}</span>
                        </span>
                        {doc.error ? <span className="small crit-text">{doc.error.message}</span> : null}
                        {note ? <span className={`small ${note.tone === "ok" ? "ok-text" : "warn-text"}`}>{note.text}</span> : null}
                      </td>
                      <td>
                        <span className={`chip ${clsTone(doc.classification)}`}>{doc.classification}</span>
                      </td>
                      <td>{doc.department}</td>
                      <td>
                        <StatusPill tone={statusTone(doc)}>{statusLabel(doc)}</StatusPill>
                      </td>
                      <td className="n">v{doc.current_version}</td>
                      <td className="n">
                        {doc.can_administer ? (
                          <button
                            type="button"
                            className="btn sm danger"
                            disabled={deleting !== null}
                            aria-label={`Delete ${doc.title}`}
                            title="Delete"
                            onClick={() => void removeDocument(doc)}
                          >
                            {deleting === doc.document_id ? "Deleting…" : "Delete"}
                          </button>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  );
}
