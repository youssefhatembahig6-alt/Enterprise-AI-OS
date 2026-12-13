import { Alert, Card, StatusPill, type StatusTone } from "@eaios/ui";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { admin, type TenantSettings } from "./admin";
import { ActionsPanel } from "./ActionsPanel";
import type { TaskFields } from "./actions";
import { ScheduledTasksPanel } from "./ScheduledTasksPanel";
import { AdminPanel } from "./AdminPanel";
import { AppearanceSettings } from "./AppearanceSettings";
import { useAppearance } from "./useAppearance";
import { ChatPage, type ShellView } from "./ChatPage";
import { api, ApiError, TEST_ALLOW_FAKE_MODEL } from "./api";
import { desktop } from "./desktop";
import { DocumentsPanel } from "./DocumentsPanel";
import { LocalFoldersPanel } from "./LocalFoldersPanel";
import { forgetToken, keepSession, setRenewed } from "./sessionToken";
import { SignInForm, type Session } from "./SignInForm";
import { Icon, ToastHost } from "./shell/ui";
import { useApiStatus, type ApiStatus } from "./useApiStatus";

function statusView(status: ApiStatus): { tone: StatusTone; label: string; detail?: string } {
  switch (status.kind) {
    case "checking":
      return { tone: "unknown", label: "Checking API…" };
    case "unreachable":
      return { tone: "error", label: "API unreachable", detail: "The backend is not responding." };
    case "degraded": {
      const failing = Object.entries(status.readiness.checks)
        .filter(([, v]) => v !== "ok")
        .map(([k]) => k);
      return {
        tone: "warn",
        label: "API degraded",
        detail: `Unavailable: ${failing.join(", ") || "unknown"}`,
      };
    }
    case "ready":
      return { tone: "ok", label: "API ready" };
  }
}

function ApiStatusBar({ status }: { status: ApiStatus }) {
  const view = statusView(status);
  const model =
    status.kind === "ready" || status.kind === "degraded" ? status.readiness.model_inference : null;
  return (
    <div className="apistatus">
      <StatusPill tone={view.tone}>{view.label}</StatusPill>
      {view.detail ? <span className="muted">{view.detail}</span> : null}
      {model ? (
        <span className="muted">
          Model inference:{" "}
          {model === "not_configured"
            ? "not configured"
            : model === "fake"
              ? TEST_ALLOW_FAKE_MODEL
                ? "FAKE (test build: development double, not a model)"
                : "real model not connected"
              : "external (unchecked)"}
        </span>
      ) : null}
    </div>
  );
}

/** Page heading as in the prototype (.page-h + .lead). */
function Page({ title, lead, actions, children }: { title: string; lead?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="page">
      <div className="page-h">
        <h1>{title}</h1>
        <span className="grow" />
        {actions}
      </div>
      {lead ? <p className="lead">{lead}</p> : null}
      {children}
    </div>
  );
}

/** Settings › Account (prototype kv card), with the full identity the server reported. */
function AccountCard({ session, status, onSignOut }: { session: Session; status: ApiStatus; onSignOut: () => void }) {
  const { identity } = session;
  const caps = identity.capabilities
    .map((c) => (c.scope_department ? `${c.capability} (${c.scope_department})` : c.capability))
    .join(", ");
  const rows: [string, string][] = [
    ["Organization", `${identity.tenant.name} (${identity.tenant.slug})`],
    ["Roles", identity.roles.join(", ") || "none"],
    ["Capabilities", caps || "none"],
    ["Groups", identity.groups.join(", ") || "none"],
    ["Department", identity.attributes.department ?? "not set"],
    ["Country", identity.attributes.country ?? "not set"],
    ["Clearance", identity.attributes.clearance ?? "not set"],
    ["Policy version", String(identity.policy_epoch)],
    ["Session", "Renewed while this app is open"],
  ];
  return (
    <div className="card">
      <h3>Account</h3>
      <div className="kv">
        <div>Signed in as</div>
        <div>
          <b>{identity.display_name}</b> · {identity.email}
          <br />
          <span className="muted">
            {identity.roles.join(", ") || "member"} · {identity.tenant.name}
          </span>
        </div>
        <div>Server</div>
        <ApiStatusBar status={status} />
        <div>Account</div>
        <div className="row-btns">
          <button type="button" className="btn" onClick={onSignOut}>
            Sign out
          </button>
          <span className="muted small">Sign in as someone else after signing out; saved desktop accounts are listed there.</span>
        </div>
      </div>
      <details className="identity">
        <summary>Your identity as the server sees it</summary>
        <p className="muted small">These details come from the server for your current session. They cannot be changed from the browser.</p>
        <dl className="kv">
          {rows.map(([k, v]) => (
            <div key={k} style={{ display: "contents" }}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      </details>
    </div>
  );
}

export function App() {
  const status = useApiStatus();
  const [appearance, setAppearance] = useAppearance();
  const bridge = desktop();
  const [session, setSession] = useState<Session | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [settings, setSettings] = useState<TenantSettings | null>(null);
  const [desktopSession, setDesktopSession] = useState<{ session: Session; ready: boolean } | null>(null);
  const [view, setView] = useState<ShellView>("chat");
  // A draft prepared from a chat answer ("Send email") opens in Approvals as Pending approval.
  const [focusDraft, setFocusDraft] = useState<string | null>(null);
  // A recurring request from the chat, filling the Scheduled tasks form (never saved by itself).
  const [taskPrefill, setTaskPrefill] = useState<TaskFields | null>(null);
  const prefillUsed = useCallback(() => setTaskPrefill(null), []);
  // The composer's paperclip asks the Files page to open its file picker.
  const [pickRequest, setPickRequest] = useState(0);

  useEffect(() => {
    let current = true;
    // The panel waits for identity, watcher setup and pending removal retries in Electron.
    void bridge?.setSession(session?.token ?? null).then(
      () => { if (current && session) setDesktopSession({ session, ready: true }); },
      () => { if (current && session) setDesktopSession({ session, ready: false }); },
    );
    setDesktopSession(null);
    setSettings(null);
    setFocusDraft(null);
    if (session) {
      void admin.tenantSettings(session.token).then(
        (value) => { if (current) setSettings(value); },
        () => { if (current) setSettings(null); },
      );
    }
    return () => { current = false; };
  }, [bridge, session]);

  const onSessionEnded = useCallback(() => {
    setSession(null);
    setNotice("Your session ended. Sign in again; your chats are saved.");
  }, []);

  // While the app is open, the session is renewed before it expires (ADR 0101).
  useEffect(() => {
    if (!session) return;
    const { token } = session;
    const stop = keepSession(
      session.identity.session_expires_at,
      async () => {
        try {
          const next = await api.renew(token);
          setRenewed(token, next.access_token);
          void bridge?.renewSession(next.access_token).catch(() => undefined); // the next one repeats it
          return { kind: "renewed", expiresAt: next.expires_at };
        } catch (err) {
          return { kind: err instanceof ApiError && err.status === 401 ? "ended" : "failed" };
        }
      },
      onSessionEnded,
    );
    return stop;
  }, [bridge, session, onSessionEnded]);

  const signOut = useCallback(async () => {
    const current = session;
    setSession(null);
    if (!current) return;
    try {
      await api.logout(current.token);
      setNotice("You have signed out.");
    } catch {
      setNotice("Signed out locally. The server session will expire on its own.");
    } finally {
      forgetToken(current.token);
    }
  }, [session]);

  if (!session) {
    return (
      <div className="eaios-signin">
        <SignInForm
          disabled={status.kind === "unreachable"}
          status={<ApiStatusBar status={status} />}
          notice={notice}
          onSignedIn={(s) => {
            setNotice(null);
            setView("chat");
            setSession(s);
          }}
        />
      </div>
    );
  }

  const caps = session.identity.capabilities.map((c) => c.capability);
  const showActivity = ["resource.admin", "identity.admin", "audit.read", "tenant.config"].some((c) =>
    caps.includes(c),
  );
  const actionsOn = Boolean(settings?.enabled_packs.includes("actions"));
  const canUpload = caps.includes("resource.admin") && Boolean(settings?.enabled_connectors.includes("upload"));

  return (
    <ToastHost>
      {/* Keyed by session: a new sign-in starts with an empty, memory-only chat history. */}
      <ChatPage
        key={session.token}
        token={session.token}
        identity={session.identity}
        modelLabel={status.kind === "unreachable" ? "API unreachable" : null}
        canEmail={actionsOn}
        showActivity={showActivity}
        view={view}
        onNavigate={setView}
        onDraftPrepared={(draftId) => {
          setFocusDraft(draftId);
          setView("approvals");
        }}
        onScheduleTask={(fields) => {
          setTaskPrefill(fields);
          setView("approvals");
        }}
        onSignOut={() => void signOut()}
        onSessionEnded={onSessionEnded}
        attachTitle={canUpload ? "Upload a document" : "Upload a document (Files)"}
        onAttach={() => {
          setView("files");
          if (canUpload) setPickRequest((n) => n + 1);
        }}
        pages={{
          files: (
            <Page
              title="Files and sources"
              lead={
                <>
                  Documents and data the assistant can read for you. Only what your access allows is listed, and nothing
                  outside it is ever used in your answers.
                  {canUpload ? null : " Uploading needs document administrator rights."}
                </>
              }
            >
              <DocumentsPanel token={session.token} identity={session.identity} canUpload={canUpload} pickRequest={pickRequest} />
              {bridge && settings?.enabled_connectors.includes("local_folder") ? (
                desktopSession?.session === session && desktopSession.ready ? (
                  <LocalFoldersPanel token={session.token} groups={session.identity.groups} />
                ) : (
                  <Card title="Local folders">
                    {desktopSession?.session === session ? (
                      <Alert>Could not connect local folders to this account. Sign in again to retry.</Alert>
                    ) : (
                      <p className="muted" role="status">
                        Loading local folders…
                      </p>
                    )}
                  </Card>
                )
              ) : null}
            </Page>
          ),
          approvals: (
            <Page
              title="Approvals"
              lead={
                <>
                  To email a checked answer, press <b>Send email</b> under it in the chat. The draft waits here. Nothing is
                  sent until you approve the exact version and press <b>Send now</b>.
                </>
              }
            >
              {actionsOn ? (
                <>
                  <ActionsPanel token={session.token} focusDraftId={focusDraft} />
                  <div className="card" id="scheduled-tasks">
                    <h3>
                      <Icon k="clock" /> Scheduled tasks
                    </h3>
                    <p className="muted small">
                      The assistant answers a sales question on a schedule, with your access at that moment, and emails the
                      verified report as a PDF. You choose whether each email waits for your review or is sent automatically.
                    </p>
                    <ScheduledTasksPanel token={session.token} prefill={taskPrefill} onPrefillUsed={prefillUsed} />
                  </div>
                </>
              ) : (
                <p className="muted">The actions pack is not enabled for your organization.</p>
              )}
            </Page>
          ),
          activity: (
            <Page
              title="Activity log"
              lead="Everything people did in the assistant, from the server's audit log, and the administration tools your role allows."
            >
              <AdminPanel token={session.token} identity={session.identity} settings={settings} onSettings={setSettings} />
            </Page>
          ),
          settings: (
            <Page title="Settings" lead="Choose a look — every feature stays the same, only the identity changes.">
              <AppearanceSettings appearance={appearance} onChange={setAppearance} />
              <AccountCard session={session} status={status} onSignOut={() => void signOut()} />
            </Page>
          ),
        }}
      />
    </ToastHost>
  );
}
