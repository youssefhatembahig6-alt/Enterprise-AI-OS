import { Icon } from "./shell/ui";
import { Alert, Button, Card, Field, StatusPill, type StatusTone } from "@eaios/ui";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type FormEvent,
  type ReactNode,
} from "react";
import { ApiError, type Identity } from "./api";
import {
  canAssign,
  formatAssignment,
  parseAssignments,
  sameAssignment,
  type Assignment,
  type CapabilityGrant,
} from "./roleAuthority";
import {
  admin,
  type AdminDocument,
  type AdminRole,
  type AdminSource,
  type AdminUser,
  type SourceAccess,
  type TenantSettings,
} from "./admin";
import { createAuditPager } from "./auditPager";

type Tab = "sources" | "documents" | "users" | "roles" | "audit" | "organization";

const ACCESS: Record<SourceAccess, { tone: StatusTone; label: string }> = {
  current: { tone: "ok", label: "Permissions current" },
  stale: { tone: "warn", label: "Stale — content denied until next sync" },
  last_sync_failed: { tone: "error", label: "Last sync failed — content denied" },
  resync_required: { tone: "warn", label: "Policy changed — content denied until next sync" },
  never_verified: { tone: "unknown", label: "Not synced yet" },
  paused: { tone: "unknown", label: "Paused — content denied" },
  connector_disabled: { tone: "error", label: "Connector disabled for organization" },
};

function holds(identity: Identity, capability: string, tenantWide = false): boolean {
  return identity.capabilities.some(
    (c) => c.capability === capability && (!tenantWide || c.scope_department === null),
  );
}

function when(value: string | null): string {
  return value ? new Date(value).toLocaleString() : "never";
}

function message(err: unknown): string {
  return err instanceof ApiError ? err.message : "The request failed.";
}

function useLoad<T>(load: () => Promise<T>): [T | null, string | null, () => Promise<void>] {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    try {
      setData(await load());
      setError(null);
    } catch (err) {
      setError(message(err));
    }
  }, [load]);
  useEffect(() => {
    void refresh();
  }, [refresh]);
  return [data, error, refresh];
}

function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[36rem] text-left text-sm">
        <thead className="text-xs text-muted-fg">
          <tr>
            {head.map((h) => (
              <th key={h} className="py-2 pr-3 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border align-top">{children}</tbody>
      </table>
    </div>
  );
}

// -- sources -------------------------------------------------------------------------

const KIND_LABEL: Record<string, string> = {
  google_drive: "Google Drive",
  github: "GitHub",
  local_folder: "Local folder",
};

function SourcesTab({ token }: { token: string }) {
  const load = useCallback(() => admin.sources(token), [token]);
  const [sources, error, refresh] = useLoad(load);
  const [open, setOpen] = useState<AdminSource | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [form, setForm] = useState({
    kind: "google_drive",
    name: "",
    root: "",
    ref: "",
    department: "finance",
    classification: "internal",
  });

  const sync = async (id: string) => {
    setNotice("Syncing…");
    try {
      const result = await admin.syncSource(token, id);
      setNotice(
        result.status === "queued"
          ? "Sync queued."
          : `Sync ${result.status}${result.error_code ? ` (${result.error_code})` : ""}.`,
      );
      await refresh();
      if (open?.source_id === id) setOpen(await admin.source(token, id));
    } catch (err) {
      setNotice(message(err));
    }
  };

  const create = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await admin.createSource(token, {
        kind: form.kind,
        name: form.name,
        external_root: form.root.trim(),
        ...(form.kind === "github" && form.ref.trim() ? { external_ref: form.ref.trim() } : {}),
        department: form.department,
        classification: form.classification,
        allowed_countries: ["*"],
      });
      setForm({ ...form, name: "", root: "", ref: "" });
      setNotice("Source added. Run a sync to import it.");
      await refresh();
    } catch (err) {
      setNotice(message(err));
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-fg">
        Drive and GitHub content is served only while the last verified sync read every
        permission and is recent enough; removals take effect after the next sync. Local folders
        are pushed by the desktop app and shared only as their owner chose.
      </p>
      {error ? <Alert>{error}</Alert> : null}
      {notice ? <p className="text-sm">{notice}</p> : null}
      {(sources ?? []).length === 0 ? (
        <p className="text-sm text-muted-fg">No sources in your scope.</p>
      ) : (
        <ul className="divide-y divide-border text-sm">
          {(sources ?? []).map((s) => (
            <li key={s.source_id} className="flex flex-col gap-2 py-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{s.name}</span>
                <StatusPill tone={ACCESS[s.access].tone}>{ACCESS[s.access].label}</StatusPill>
                <span className="text-xs text-muted-fg">
                  {KIND_LABEL[s.kind] ?? s.kind} · {s.department} · {s.classification} · {s.item_count} files
                  {s.kind === "github" && s.visibility ? ` · ${s.visibility}` : ""}
                  {s.kind === "github" && s.external_revision ? ` · ${s.external_revision.slice(0, 12)}` : ""}
                  {s.owner ? ` · owner ${s.owner}` : ""}
                </span>
              </div>
              <div className="text-xs text-muted-fg">
                Last verified sync: <strong>{when(s.last_verified_sync_at)}</strong> · schedule:{" "}
                {s.sync_mode === "demo" ? "every 15 minutes (demo)" : "nightly"}
                {s.last_error_code ? ` · last error: ${s.last_error_code}` : ""}
              </div>
              {s.unresolved_principals?.length ? (
                <div className="text-xs text-muted-fg">
                  Not linked to a user: {s.unresolved_principals.map((p) => p.login ?? p.type).join(", ")}
                </div>
              ) : null}
              <div className="flex flex-wrap gap-2">
                {s.kind !== "local_folder" ? (
                  <Button variant="secondary" onClick={() => void sync(s.source_id)}>
                    Sync now
                  </Button>
                ) : null}
                <Button
                  variant="secondary"
                  onClick={async () => {
                    await admin.updateSource(token, s.source_id, {
                      status: s.status === "active" ? "paused" : "active",
                    });
                    await refresh();
                  }}
                >
                  {s.status === "active" ? "Pause" : "Resume"}
                </Button>
                <Button
                  variant="secondary"
                  onClick={async () =>
                    setOpen(open?.source_id === s.source_id ? null : await admin.source(token, s.source_id))
                  }
                >
                  {open?.source_id === s.source_id ? "Hide files" : "Files"}
                </Button>
              </div>
              {open?.source_id === s.source_id ? (
                <Table head={["Path", "State", "Not mapped"]}>
                  {(open.items ?? []).map((i) => (
                    <tr key={i.external_id}>
                      <td className="py-2 pr-3 break-all">{i.path}</td>
                      <td className="py-2 pr-3">{i.state.replace("_", " ")}</td>
                      <td className="py-2 pr-3 text-xs text-muted-fg">
                        {i.unresolved_principals
                          .map((p) => `${p.type}${p.email ? ` ${p.email}` : ""} (${p.reason})`)
                          .join("; ") || "—"}
                      </td>
                    </tr>
                  ))}
                </Table>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      <form className="grid grid-cols-1 gap-3 sm:grid-cols-2" onSubmit={(e) => void create(e)}>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="src-kind" className="text-sm font-medium">Connector</label>
          <select
            id="src-kind"
            className="h-10 rounded-md border border-border bg-bg px-2 text-sm"
            value={form.kind}
            onChange={(e) => setForm({ ...form, kind: e.target.value })}
          >
            <option value="google_drive">Google Drive folder</option>
            <option value="github">GitHub repository</option>
          </select>
        </div>
        <Field id="src-name" label="Source name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <Field
          id="src-root"
          label={form.kind === "github" ? "Repository (owner/name)" : "Drive folder id"}
          value={form.root}
          onChange={(e) => setForm({ ...form, root: e.target.value })}
        />
        {form.kind === "github" ? (
          <Field id="src-ref" label="Branch (optional)" value={form.ref} onChange={(e) => setForm({ ...form, ref: e.target.value })} />
        ) : null}
        <Field id="src-dept" label="Department" value={form.department} onChange={(e) => setForm({ ...form, department: e.target.value })} />
        <div className="flex flex-col gap-1.5">
          <label htmlFor="src-class" className="text-sm font-medium">Classification</label>
          <select
            id="src-class"
            className="h-10 rounded-md border border-border bg-bg px-2 text-sm"
            value={form.classification}
            onChange={(e) => setForm({ ...form, classification: e.target.value })}
          >
            {["public", "internal", "confidential", "restricted"].map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </div>
        <div className="sm:col-span-2">
          <Button type="submit" disabled={!form.name || !form.root}>
            {form.kind === "github" ? "Add GitHub repository" : "Add Google Drive folder"}
          </Button>
        </div>
      </form>
    </div>
  );
}

// -- documents ----------------------------------------------------------------------------

function DocumentsTab({ token }: { token: string }) {
  const load = useCallback(() => admin.documents(token), [token]);
  const [docs, error] = useLoad<AdminDocument[]>(load);
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-muted-fg">Metadata and sharing only. Managing a document never lets you read it.</p>
      {error ? <Alert>{error}</Alert> : null}
      <Table head={["Title", "Source", "Department", "Sharing", "Access"]}>
        {(docs ?? []).map((d) => (
          <tr key={d.document_id}>
            <td className="py-2 pr-3">
              {d.title} <span className="text-xs text-muted-fg">v{d.current_version}</span>
            </td>
            <td className="py-2 pr-3">{d.source_name ?? d.source}</td>
            <td className="py-2 pr-3">
              {d.department} · {d.classification}
            </td>
            <td className="py-2 pr-3 text-xs break-all">{d.grants.join(", ") || "nobody"}</td>
            <td className="py-2 pr-3">
              <StatusPill tone={d.permissions_current ? "ok" : "warn"}>
                {d.permissions_current ? "current" : "denied"}
              </StatusPill>
            </td>
          </tr>
        ))}
      </Table>
    </div>
  );
}

// -- users and roles ---------------------------------------------------------------------

interface RowAuthority {
  isSelf: boolean;
  grants: CapabilityGrant[];
  roleCapabilities: Map<string, string[]> | null; // null while roles are loading or unavailable
}

function Chips({ items, label }: { items: string[]; label: string }) {
  if (items.length === 0) return null;
  return (
    <ul aria-label={label} className="flex flex-wrap gap-1">
      {items.map((item) => (
        <li key={item} className="rounded border border-border bg-muted px-1.5 py-0.5 text-xs">
          {item}
        </li>
      ))}
    </ul>
  );
}

function UserRow({ token, user, people, onChange, canGroups, authority }: { token: string; user: AdminUser; people: AdminUser[]; onChange: () => Promise<void>; canGroups: boolean; authority: RowAuthority }) {
  const { isSelf, grants, roleCapabilities } = authority;
  const editable = (a: Assignment) =>
    !isSelf && roleCapabilities !== null && canAssign(grants, roleCapabilities, a);
  const locked = user.roles.filter((a) => !editable(a));
  const [groups, setGroups] = useState(user.groups.join(", "));
  const [roles, setRoles] = useState(user.roles.filter(editable).map(formatAssignment).join(", "));
  const [error, setError] = useState<string | null>(null);
  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      setError(null);
      await onChange();
    } catch (err) {
      setError(message(err));
    }
  };
  const saveRoles = () => {
    const wanted = parseAssignments(roles);
    const refused = wanted.filter((a) => !editable(a));
    if (refused.length > 0) {
      setError(`Outside your authority: ${refused.map(formatAssignment).join(", ")}`);
      return;
    }
    // Assignments outside the admin's authority are sent back unchanged.
    const keep = locked.filter((a) => !wanted.some((w) => sameAssignment(w, a)));
    void act(() => admin.setRoles(token, user.user_id, [...keep, ...wanted]));
  };
  const canEditRoles = !isSelf && roleCapabilities !== null;
  return (
    <tr>
      <td className="py-2 pr-3">
        <div className="font-medium">
          {user.display_name}
          {isSelf ? <span className="ml-1 text-xs text-muted-fg">(you)</span> : null}
        </div>
        <div className="text-xs text-muted-fg break-all">{user.email}</div>
        <div className="text-xs text-muted-fg">
          {user.department ?? "—"} · {user.country ?? "—"} · {user.clearance ?? "—"}
        </div>
        <label className="mt-1 flex items-center gap-1.5 text-xs text-muted-fg">
          Manager
          <select
            aria-label={`Manager of ${user.email}`}
            className="h-7 max-w-44 rounded-md border border-border bg-transparent px-1 text-xs"
            value={user.manager_user_id ?? ""}
            onChange={(e) =>
              void act(() => admin.updateUser(token, user.user_id, { manager_user_id: e.target.value || null }))
            }
          >
            <option value="">None</option>
            {people
              .filter((p) => p.user_id !== user.user_id && (p.status === "active" || p.user_id === user.manager_user_id))
              .map((p) => (
                <option key={p.user_id} value={p.user_id}>
                  {p.display_name}
                </option>
              ))}
          </select>
        </label>
        {error ? <div className="text-xs text-error-fg">{error}</div> : null}
      </td>
      <td className="py-2 pr-3">
        <div className="flex flex-col gap-1.5">
          <Chips
            items={locked.map(formatAssignment)}
            label={isSelf ? `Your roles (read-only)` : `Roles of ${user.email} outside your authority (read-only)`}
          />
          {isSelf ? (
            <span className="text-xs text-muted-fg">You cannot change your own roles.</span>
          ) : canEditRoles ? (
            <div className="flex gap-2">
              <input aria-label={`Editable roles of ${user.email}`} placeholder="role@department"
                     className="h-9 w-full min-w-40 rounded-md border border-border bg-bg px-2 text-xs"
                     value={roles} onChange={(e) => setRoles(e.target.value)} />
              <Button variant="secondary" aria-label={`Save roles of ${user.email}`} onClick={saveRoles}>Save</Button>
            </div>
          ) : null}
        </div>
      </td>
      <td className="py-2 pr-3">
        <div className="flex gap-2">
          <input aria-label={`Groups of ${user.email}`} disabled={!canGroups}
                 className="h-9 w-full min-w-32 rounded-md border border-border bg-bg px-2 text-xs disabled:opacity-60"
                 value={groups} onChange={(e) => setGroups(e.target.value)} />
          {canGroups ? (
            <Button variant="secondary" aria-label={`Save groups of ${user.email}`} onClick={() => void act(() => admin.setGroups(token, user.user_id, groups.split(",").map((g) => g.trim()).filter(Boolean)))}>
              Save
            </Button>
          ) : null}
        </div>
      </td>
      <td className="py-2 pr-3">
        {isSelf ? (
          <span className="text-xs text-muted-fg">{user.status}</span>
        ) : (
          <Button
            variant="secondary"
            aria-label={`${user.status === "active" ? "Deactivate" : "Activate"} ${user.email}`}
            onClick={() => void act(() => admin.updateUser(token, user.user_id, { status: user.status === "active" ? "inactive" : "active" }))}
          >
            {user.status === "active" ? "Deactivate" : "Activate"}
          </Button>
        )}
      </td>
    </tr>
  );
}

function UsersTab({ token, canGroups, identity }: { token: string; canGroups: boolean; identity: Identity }) {
  const load = useCallback(() => admin.users(token), [token]);
  const loadRoles = useCallback(() => admin.roles(token), [token]);
  const [users, error, refresh] = useLoad(load);
  const [roles, rolesError] = useLoad<AdminRole[]>(loadRoles);
  const roleCapabilities = roles ? new Map(roles.map((r) => [r.key, r.capabilities])) : null;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-muted-fg">
        Changes apply to the next request and to answers still being prepared. Roles are written
        as <code>role</code> or <code>role@department</code>. Roles shown as tags are outside your
        authority and are kept as they are when you save.
      </p>
      {error ? <Alert>{error}</Alert> : null}
      {rolesError ? <Alert>Role definitions could not be loaded, so roles are read-only.</Alert> : null}
      <Table head={["User", "Roles", "Groups", "Status"]}>
        {(users ?? []).map((u) => (
          <UserRow
            key={`${u.user_id}:${u.roles.map(formatAssignment).join(",")}:${u.groups.length}:${u.status}:${roles ? 1 : 0}`}
            token={token}
            user={u}
            people={users ?? []}
            onChange={refresh}
            canGroups={canGroups}
            authority={{ isSelf: u.user_id === identity.user_id, grants: identity.capabilities, roleCapabilities }}
          />
        ))}
      </Table>
    </div>
  );
}

function GithubLogins({ token }: { token: string }) {
  const load = useCallback(() => admin.users(token), [token]);
  const [users, error, refresh] = useLoad(load);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<string | null>(null);
  const save = async (id: string, value: string) => {
    try {
      await admin.setGithubLogin(token, id, value.trim() || null);
      setNotice(value.trim() ? "GitHub login linked." : "GitHub login removed.");
      await refresh();
    } catch (err) {
      setNotice(message(err));
    }
  };
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm text-muted-fg">
        A repository collaborator reads synced code only through a linked GitHub login. Removing a
        link applies at once (tenant-wide identity administrators only).
      </p>
      {error ? <Alert>{error}</Alert> : null}
      {notice ? <p className="text-sm">{notice}</p> : null}
      <Table head={["User", "GitHub login", ""]}>
        {(users ?? []).map((u) => {
          const value = drafts[u.user_id] ?? u.external_accounts?.github ?? "";
          return (
            <tr key={u.user_id}>
              <td className="py-2 pr-3">{u.email}</td>
              <td className="py-2 pr-3">
                <input
                  aria-label={`GitHub login for ${u.email}`}
                  className="h-9 w-full rounded-md border border-border bg-bg px-2 text-sm"
                  value={value}
                  onChange={(e) => setDrafts({ ...drafts, [u.user_id]: e.target.value })}
                />
              </td>
              <td className="py-2 pr-3">
                <Button variant="secondary" aria-label={`Save GitHub login of ${u.email}`} onClick={() => void save(u.user_id, value)}>
                  Save
                </Button>
              </td>
            </tr>
          );
        })}
      </Table>
    </div>
  );
}

function RolesTab({ token }: { token: string }) {
  const loadRoles = useCallback(() => admin.roles(token), [token]);
  const loadGroups = useCallback(() => admin.groups(token), [token]);
  const [roles, error] = useLoad<AdminRole[]>(loadRoles);
  const [groups] = useLoad(loadGroups);
  return (
    <div className="flex flex-col gap-4">
      <GithubLogins token={token} />
      {error ? <Alert>{error}</Alert> : null}
      <Table head={["Role", "Capabilities"]}>
        {(roles ?? []).map((r) => (
          <tr key={r.key}>
            <td className="py-2 pr-3">{r.name} <span className="text-xs text-muted-fg">({r.key})</span></td>
            <td className="py-2 pr-3 text-xs">{r.capabilities.join(", ") || "none"}</td>
          </tr>
        ))}
      </Table>
      <Table head={["Group", "Linked Google groups"]}>
        {(groups ?? []).map((g) => (
          <tr key={g.key}>
            <td className="py-2 pr-3">{g.name} <span className="text-xs text-muted-fg">({g.key})</span></td>
            <td className="py-2 pr-3 text-xs break-all">{g.google_groups.join(", ") || "—"}</td>
          </tr>
        ))}
      </Table>
    </div>
  );
}

// -- audit and organization ----------------------------------------------------------------

function AuditTab({ token }: { token: string }) {
  const pager = useMemo(
    () => createAuditPager((cursor) => admin.audit(token, cursor), message),
    [token],
  );
  const { events, loading, error, more } = useSyncExternalStore(pager.subscribe, pager.getState);
  useEffect(() => {
    // Only the first page: a remount of the same pager must not load an older one.
    if (pager.getState().events.length === 0) void pager.load();
  }, [pager]);
  return (
    <div className="flex flex-col gap-3">
      {error ? <Alert>{error}</Alert> : null}
      <Table head={["When", "Event", "Actor", "Resource", "Decision"]}>
        {events.map((e) => (
          <tr key={e.event_id}>
            <td className="py-2 pr-3 text-xs whitespace-nowrap">{when(e.occurred_at)}</td>
            <td className="py-2 pr-3 text-xs">{e.event_type}<div className="text-muted-fg">{e.reason}</div></td>
            <td className="py-2 pr-3 text-xs break-all">{e.actor ?? "system"}</td>
            <td className="py-2 pr-3 text-xs">{e.resource_title ?? "—"}</td>
            <td className="py-2 pr-3 text-xs">{e.decision}</td>
          </tr>
        ))}
      </Table>
      {more && (events.length > 0 || error) ? (
        <div>
          <Button variant="secondary" disabled={loading} onClick={() => void pager.load()}>
            {loading ? "Loading…" : error ? "Try again" : "Older events"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function OrganizationTab({ token, canEdit, onSaved }: { token: string; canEdit: boolean; onSaved: (s: TenantSettings) => void }) {
  const load = useCallback(() => admin.tenantSettings(token), [token]);
  const [settings, error, refresh] = useLoad(load);
  const [notice, setNotice] = useState<string | null>(null);
  if (!settings) return error ? <Alert>{error}</Alert> : null;
  const toggle = async (field: "enabled_packs" | "enabled_connectors", key: string) => {
    const current = new Set(settings[field]);
    if (current.has(key)) current.delete(key);
    else current.add(key);
    try {
      onSaved(await admin.saveTenantSettings(token, { [field]: [...current], expected_version: settings.version }));
      setNotice("Saved. The change applies to the next request.");
      await refresh();
    } catch (err) {
      setNotice(message(err));
      await refresh(); // another operator changed it: show the current state
    }
  };
  const section = (title: string, field: "enabled_packs" | "enabled_connectors", options: Record<string, string>) => (
    <fieldset className="flex flex-col gap-2">
      <legend className="text-sm font-medium">{title}</legend>
      {Object.entries(options).map(([key, label]) => (
        <label key={key} className="flex items-center gap-2 text-sm">
          <input type="checkbox" disabled={!canEdit} checked={settings[field].includes(key)} onChange={() => void toggle(field, key)} />
          {label} <span className="text-xs text-muted-fg">({key})</span>
        </label>
      ))}
    </fieldset>
  );
  return (
    <div className="flex flex-col gap-4">
      {section("Packs", "enabled_packs", settings.available_packs)}
      {section("Connectors", "enabled_connectors", settings.available_connectors)}
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <label htmlFor="sync-mode" className="font-medium">Drive sync</label>
        <select
          id="sync-mode"
          disabled={!canEdit}
          className="h-9 rounded-md border border-border bg-bg px-2"
          value={settings.sync_mode}
          onChange={async (e) => {
            try {
              onSaved(await admin.saveTenantSettings(token, { sync_mode: e.target.value as "demo" | "nightly", expected_version: settings.version }));
            } catch (err) {
              setNotice(message(err));
            }
            await refresh();
          }}
        >
          <option value="demo">Every 15 minutes (demo)</option>
          <option value="nightly">Nightly</option>
        </select>
        <span className="text-xs text-muted-fg">Content is denied once the last verified sync is older than {Math.round(settings.max_staleness_seconds / 60)} minutes.</span>
      </div>
      {!canEdit ? <p className="text-xs text-muted-fg">Only a tenant-wide configuration administrator can change these.</p> : null}
      {notice ? <p className="text-sm">{notice}</p> : null}
    </div>
  );
}

export function AdminPanel({ token, identity, settings, onSettings }: { token: string; identity: Identity; settings: TenantSettings | null; onSettings: (s: TenantSettings) => void }) {
  const tabs: { key: Tab; label: string; show: boolean }[] = [
    { key: "sources", label: "Sources", show: holds(identity, "resource.admin") && Boolean(settings?.enabled_connectors.some(k => ["google_drive", "github", "local_folder"].includes(k))) },
    { key: "documents", label: "Documents", show: holds(identity, "resource.admin") },
    { key: "users", label: "Users", show: holds(identity, "identity.admin") },
    { key: "roles", label: "Roles & groups", show: holds(identity, "identity.admin") },
    { key: "audit", label: "Audit", show: holds(identity, "audit.read") },
    { key: "organization", label: "Organization", show: holds(identity, "tenant.config", true) },
  ];
  const visible = tabs.filter((t) => t.show);
  // The Activity page opens on the audit log when the role may read it.
  const [tab, setTab] = useState<Tab | null>(
    (visible.find((t) => t.key === "audit") ?? visible[0])?.key ?? null,
  );
  if (visible.length === 0 || tab === null) return null;
  return (
    <Card title={<><Icon k="lock" /> Administration</>}>
      <div className="seg admin-tabs" role="tablist" aria-label="Administration">
        {visible.map((t) => (
          <button
            key={t.key}
            role="tab"
            aria-selected={tab === t.key}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === "sources" ? <SourcesTab token={token} /> : null}
      {tab === "documents" ? <DocumentsTab token={token} /> : null}
      {tab === "users" ? <UsersTab token={token} canGroups={holds(identity, "identity.admin", true)} identity={identity} /> : null}
      {tab === "roles" ? <RolesTab token={token} /> : null}
      {tab === "audit" ? <AuditTab token={token} /> : null}
      {tab === "organization" ? <OrganizationTab token={token} canEdit={holds(identity, "tenant.config", true)} onSaved={onSettings} /> : null}
    </Card>
  );
}
