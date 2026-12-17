/**
 * New Chat "Connect your apps" cards (ADR 0604): Google Drive (search company PDFs) and
 * Gmail (send approved emails), with their real server state. Only the designated
 * operator can connect, sync or disconnect; everyone else sees the state only.
 *
 * Connect opens Google's consent page in a separate window (the system browser on
 * desktop) and polls status until it changes; the draft in the composer is untouched.
 */
import { useEffect, useId, useState, type ReactElement } from "react";
import { CalendarPanel, SheetsPanel, WorkspaceLogo } from "./WorkspacePanels";
import { ApiError } from "./api";
import { desktop } from "./desktop";
import {
  cardView,
  connectedCount,
  disconnectMessage,
  consentUrlAllowed,
  errorText,
  google,
  type CardView,
  type GoogleStatus,
  services,
  type Service,
} from "./google";
import { Icon, Modal } from "./shell/ui";
import { useToast } from "./shell/toast";

function DriveLogo() {
  return (
    <svg className="glogo" viewBox="0 0 36 32" aria-hidden="true">
      <path fill="#0066da" d="M0 21h12L6 32Z" />
      <path fill="#00ac47" d="M0 21 12 0h12L12 21Z" />
      <path fill="#ffba00" d="M12 0h12l12 21H24Z" />
      <path fill="#2684fc" d="M12 21h24l-6 11H6Z" />
      <path fill="#ea4335" d="M24 21h12l-6 11Z" />
    </svg>
  );
}

function GmailLogo() {
  return (
    <svg className="glogo" viewBox="0 0 36 32" aria-hidden="true">
      <path fill="#4285f4" d="M0 8h8v22H3q-3 0-3-3Z" />
      <path fill="#34a853" d="M28 8h8v19q0 3-3 3h-5Z" />
      <path fill="#ea4335" d="M0 11V6q1-6 7-2l11 8L29 4q6-4 7 2v5L18 24Z" />
      <path fill="#c5221f" d="M0 11V6q1-6 7-2l1 1v12Z" />
      <path fill="#fbbc04" d="M36 11V6q-1-6-7-2l-1 1v12Z" />
    </svg>
  );
}

/** On the web, open the consent window during the click itself (a window opened after the
 * server answers would be blocked as a pop-up); it is pointed at Google once the address
 * is known. The desktop app opens the system browser instead. */
export function preopen(): Window | null {
  if (desktop()?.openGoogleConsent) return null;
  return window.open("about:blank", "eaios-google-consent", "popup,width=520,height=680");
}

export async function openConsent(url: string, fake: boolean, win: Window | null) {
  if (!consentUrlAllowed(url, fake)) {
    win?.close();
    return "refused";
  }
  const bridge = desktop();
  if (bridge?.openGoogleConsent) {
    try {
      return await bridge.openGoogleConsent(url) ? "opened" : "unavailable";
    } catch {
      return "unavailable";
    }
  }
  if (!win) return "blocked";
  win.opener = null; // Google's page gets no handle back to the chat
  win.location.replace(url);
  return "opened";
}

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : "Google could not be reached. Try again.";
}

function Card({ view, logo, onAction }: { view: CardView; logo: ReactElement; onAction: () => void }) {
  const a = view.action;
  return (
    <article className="gcard" aria-label={`${view.name}: ${view.line}`}>
      {logo}
      <div className="grow">
        <strong>{view.name}</strong>
        <div className={`sub ${view.tone}`}>{view.line}</div>
      </div>
      {a && a.kind === "info" ? (
        <span className="gstate">{a.label}</span>
      ) : a ? (
        <button
          type="button"
          className={`btn sm${a.kind === "manage" ? " on" : a.kind === "info" ? "" : " p"}`}
          disabled={a.disabled}
          aria-label={a.kind === "manage" ? `Manage ${view.name}` : `${a.label} ${view.name}`}
          onClick={onAction}
        >
          {a.label}
        </button>
      ) : null}
    </article>
  );
}

export function GoogleCards({
  token,
  status,
  refresh,
  failed,
  layout = "cards",
}: {
  layout?: "cards" | "menu" | "page";
  failed: boolean;
  token: string;
  status: GoogleStatus | null;
  refresh: () => Promise<void>;
}) {
  const heading = useId();
  const toast = useToast();
  const [managing, setManaging] = useState<Service | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmAll, setConfirmAll] = useState(false);
  // A connection or sync that moved on makes an earlier error stale.
  const stateKey = status ? `${services.map(s => status[s]?.state).join("|")}|${status.drive.source?.state ?? ""}` : "";
  useEffect(() => setError(null), [stateKey]);
  if (layout === "cards" && status && !status.available && !status.can_manage && status.unavailable_reason === "tenant_not_enabled") {
    return null; // nothing to offer in a workspace without Google
  }
  const n = connectedCount(status);
  const views = { drive: cardView(status, "drive"), gmail: cardView(status, "gmail"), sheets: cardView(status, "sheets"), calendar: cardView(status, "calendar") };

  const connect = async (service: Service) => {
    setError(null);
    setBusy(true);
    let win: Window | null = null;
    try {
      win = preopen();
      const started = await google.start(token, service);
      const opened = await openConsent(started.authorization_url, Boolean(status?.fake_google), win);
      if (opened === "refused") {
        setError("The sign-in address was not Google's; nothing was opened.");
        return;
      }
      if (opened === "unavailable") {
        setError("Could not open your browser. Check your default browser and try again.");
        return;
      }
      if (opened === "blocked") {
        setError("The browser blocked the Google window. Allow pop-ups for this site, then press Connect again.");
        return;
      }
      toast("Finish in the Google window, then come back here");
      await refresh();
    } catch (e) {
      win?.close();
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const act = (service: Service) => {
    const kind = views[service].action?.kind;
    if (kind === "connect" || kind === "reconnect") void connect(service);
    else if (kind === "manage") setManaging(service);
    else if (kind === "setup") void run(() => google.syncDrive(token), "Folder set up · sync started");
  };

  const run = async <T,>(what: () => Promise<T>, done: string | ((result: T) => string), onSuccess?: () => void) => {
    setError(null);
    setBusy(true);
    try {
      const result = await what();
      toast(typeof done === "string" ? done : done(result));
      onSuccess?.();
      await refresh();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const close = () => {
    setManaging(null);
    setConfirmAll(false);
  };
  const m = managing ? views[managing] : null;
  const source = status?.drive.source ?? null;
  return (
    <section className={`gapps gapps-${layout}`} aria-labelledby={heading}>
      <div className="gapps-hd">
        <h3 id={heading}>{layout === "menu" ? "Connectors" : layout === "page" ? "Google Workspace" : n ? "Your apps" : "Connect your apps"}</h3>
        <span className="muted">{layout === "menu" ? `${n} Google ${n === 1 ? "app" : "apps"} connected` : n ? `${n} of 4 connected` : "Optional"}</span>
        {status?.fake_google ? <span className="chip warn">Fake Google · development</span> : null}
      </div>
      {failed ? (
        <p className="cnote" role="status">
          Google status could not be updated. Retrying automatically.{" "}
          <button type="button" className="btn sm" disabled={busy} onClick={() => void refresh()}>Retry now</button>
        </p>
      ) : null}
      {layout !== "cards" ? services.map(service => {
        const view = views[service];
        const connected = status?.[service]?.state === "connected";
        const manage = service === "drive" ? status?.can_manage : status?.[service]?.can_manage ?? status?.can_manage;
        const disabled = busy || failed || !status?.available || !manage || !status[service]?.connector_enabled;
        const action = connected ? "Disconnect" : "Connect";
        return <div className="connector-row" key={service}>
          {service === "drive" ? <DriveLogo /> : service === "gmail" ? <GmailLogo /> : <WorkspaceLogo service={service} />}
          <div className="grow">
            <strong>{view.name}</strong>
            <small>{connected && !manage ? "Managed by your organization" : view.line}</small>
          </div>
          {layout === "page" && connected && <button type="button" className="btn sm" disabled={busy} onClick={() => act(service)}>
            {service === "sheets" || service === "calendar" || view.action?.kind === "setup" ? view.action?.label : "Manage"}
          </button>}
          <button type="button" role="switch" className="connector-toggle" aria-checked={connected}
            aria-label={view.name} title={disabled ? view.line : action + " " + view.name} disabled={disabled}
            onClick={() => {
              if (!connected) void connect(service);
              else if (service !== "drive" || window.confirm("Disconnect the shared Drive folder? Everyone in this workspace will lose access to its answers.")) {
                void run(() => google.disconnect(token, service), view.name + " disconnected");
              }
            }} />
        </div>;
      }) : <div className="gcards">
        <Card view={views.drive} logo={<DriveLogo />} onAction={() => act("drive")} />
        {(["sheets", "calendar"] as const).map(s => (
          <Card key={s} view={views[s]} logo={<WorkspaceLogo service={s} />} onAction={() => act(s)} />
        ))}
        <Card view={views.gmail} logo={<GmailLogo />} onAction={() => act("gmail")} />
      </div>}
      {error ? (
        <p className="cnote crit" role="alert">
          {error}
        </p>
      ) : null}
      {managing && m && status ? (
        <Modal label={m.name} onClose={close}>
          <div className="row">
            <h2 className="grow">{m.name}</h2>
            <button type="button" className="ib" aria-label="Close" onClick={close}>
              <Icon k="x" />
            </button>
          </div>
          <div className="row glogo-row">
            {managing === "drive" ? <DriveLogo /> : managing === "gmail" ? <GmailLogo /> : <WorkspaceLogo service={managing} />}
            <p>
              {(managing === "gmail" ? status.gmail.sender : managing === "drive" ? status.account : status[managing]?.account) ?? "Connected account"}
              <br />
              <span className="muted">{m.line}</span>
            </p>
          </div>
          {managing === "sheets" || managing === "calendar" ? (
            status[managing]?.state !== "connected" || !status[managing]?.can_manage ? <p>Reconnect to continue.</p> :
            managing === "sheets" ? <SheetsPanel token={token} /> :
            <CalendarPanel token={token} guests={status.calendar?.guests ?? []} />
          ) : managing === "drive" ? (
            <p className="muted">
              Answers marked “Drive only” come from the PDFs in the one folder the server allows, and only those each person can
              open in Drive. {source?.last_verified_sync_at ? `Last checked ${new Date(source.last_verified_sync_at).toLocaleString()}.` : ""}
            </p>
          ) : (
            <p className="muted">
              Gmail sends only drafts you approve. Recipients must have access to the report or its sources.{" "}
              {status.gmail.live_send_enabled ? "Live sending is on." : "Live sending is switched off on the server."}
            </p>
          )}
          {errorText(status.last_error_code) ? <p className="cnote crit">{errorText(status.last_error_code)}</p> : null}
          {error ? (
            <p className="cnote crit" role="alert">
              {error}
            </p>
          ) : null}
          {status.can_manage && confirmAll ? (
            <div role="group" aria-label="Confirm disconnecting Google">
              <p className="cnote warn">
                This turns off all four Google services, requests revocation from Google and removes Drive answers from search at once.
                Queued Gmail sends are blocked. Reconnecting needs Google consent again.
              </p>
              <div className="row end wrap">
                <button type="button" className="btn" disabled={busy} onClick={() => setConfirmAll(false)}>
                  Keep connected
                </button>
                <button
                  type="button"
                  className="btn danger"
                  disabled={busy}
                  onClick={() => void run(() => google.disconnect(token, "all"), disconnectMessage, close)}
                >
                  Yes, disconnect Google
                </button>
              </div>
            </div>
          ) : (managing === "drive" ? status.can_manage : status[managing]?.can_manage ?? status.can_manage) ? (
            <div className="row end wrap">
              {managing === "drive" ? (
                <button type="button" className="btn" disabled={busy} onClick={() => void run(() => google.syncDrive(token), "Drive sync started")}>
                  <Icon k="redo" /> {source ? "Sync now" : "Set up folder and sync"}
                </button>
              ) : null}
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={() => void run(() => google.disconnect(token, managing), `${m.name} disconnected`, close)}
              >
                Disconnect {m.name}
              </button>
              {status.can_manage && !status.gmail.personal && <button type="button" className="btn danger" disabled={busy} onClick={() => setConfirmAll(true)}>
                Disconnect Google entirely…
              </button>}
            </div>
          ) : (
            <p className="muted">Only the workspace's Google operator can change this connection.</p>
          )}
        </Modal>
      ) : null}
    </section>
  );
}
