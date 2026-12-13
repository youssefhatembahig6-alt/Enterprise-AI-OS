/**
 * New Chat "Connect your apps" cards (ADR 0604): Google Drive (search company PDFs) and
 * Gmail (send approved emails), with their real server state. Only the designated
 * operator can connect, sync or disconnect; everyone else sees the state only.
 *
 * Connect opens Google's consent page in a separate window (the system browser on
 * desktop) and polls status until it changes; the draft in the composer is untouched.
 */
import { useState, type ReactElement } from "react";
import { ApiError } from "./api";
import { desktop } from "./desktop";
import {
  cardView,
  connectedCount,
  consentUrlAllowed,
  errorText,
  google,
  type CardView,
  type GoogleStatus,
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

function openConsent(url: string, fake: boolean): boolean {
  if (!consentUrlAllowed(url, fake)) return false;
  const bridge = desktop();
  if (bridge?.openGoogleConsent) {
    void bridge.openGoogleConsent(url);
    return true;
  }
  // A separate window: the chat (and its draft) stays as it is.
  const win = window.open(url, "eaios-google-consent", "popup,width=520,height=680,noopener,noreferrer");
  return win !== null || true; // noopener windows report null even when they open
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
      {a ? (
        <button
          type="button"
          className={`btn sm${a.kind === "manage" ? " on" : a.kind === "connect" || a.kind === "reconnect" ? " p" : ""}`}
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
}: {
  token: string;
  status: GoogleStatus | null;
  refresh: () => Promise<void>;
}) {
  const toast = useToast();
  const [managing, setManaging] = useState<Service | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (status && !status.available && !status.can_manage && status.unavailable_reason === "tenant_not_enabled") {
    return null; // nothing to offer in a workspace without Google
  }
  const n = connectedCount(status);
  const views = { drive: cardView(status, "drive"), gmail: cardView(status, "gmail") };

  const connect = async (service: Service) => {
    setError(null);
    setBusy(true);
    try {
      const started = await google.start(token, service);
      if (!openConsent(started.authorization_url, Boolean(status?.fake_google))) {
        setError("The sign-in address was not Google's; nothing was opened.");
        return;
      }
      toast("Finish in the Google window, then come back here");
      await refresh();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const act = (service: Service) => {
    const kind = views[service].action?.kind;
    if (kind === "connect" || kind === "reconnect") void connect(service);
    else if (kind === "manage") setManaging(service);
  };

  const run = async (what: () => Promise<unknown>, done: string) => {
    setError(null);
    setBusy(true);
    try {
      await what();
      toast(done);
      await refresh();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const m = managing ? views[managing] : null;
  const source = status?.drive.source ?? null;
  return (
    <section className="gapps" aria-labelledby="gapps-h">
      <div className="gapps-hd">
        <h3 id="gapps-h">{n ? "Your apps" : "Connect your apps"}</h3>
        <span className="muted">{n ? `${n} of 2 connected` : "Optional"}</span>
        {status?.fake_google ? <span className="chip warn">Fake Google · development</span> : null}
      </div>
      <div className="gcards">
        <Card view={views.drive} logo={<DriveLogo />} onAction={() => act("drive")} />
        <Card view={views.gmail} logo={<GmailLogo />} onAction={() => act("gmail")} />
      </div>
      {error ? (
        <p className="cnote crit" role="alert">
          {error}
        </p>
      ) : null}
      {managing && m && status ? (
        <Modal label={m.name} onClose={() => setManaging(null)}>
          <div className="row">
            <h2 className="grow">{m.name}</h2>
            <button type="button" className="ib" aria-label="Close" onClick={() => setManaging(null)}>
              <Icon k="x" />
            </button>
          </div>
          <div className="row glogo-row">
            {managing === "drive" ? <DriveLogo /> : <GmailLogo />}
            <p>
              {status.account ?? "Connected account"}
              <br />
              <span className="muted">{m.line}</span>
            </p>
          </div>
          {managing === "drive" ? (
            <p className="muted">
              Answers marked “Drive only” come from the PDFs in the one folder the server allows, and only those each person can
              open in Drive. {source?.last_verified_sync_at ? `Last checked ${new Date(source.last_verified_sync_at).toLocaleString()}.` : ""}
            </p>
          ) : (
            <p className="muted">
              Gmail sends only drafts a person reviewed and approved, to allowed recipients
              {status.gmail.allowed_recipients.length ? ` (${status.gmail.allowed_recipients.join(", ")})` : ""}.{" "}
              {status.gmail.live_send_enabled ? "Live sending is on." : "Live sending is switched off on the server."}
            </p>
          )}
          {errorText(status.last_error_code) ? <p className="cnote crit">{errorText(status.last_error_code)}</p> : null}
          {status.can_manage ? (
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
                onClick={() => void run(() => google.disconnect(token, managing), `${m.name} disconnected`).then(() => setManaging(null))}
              >
                Disconnect {m.name}
              </button>
              <button
                type="button"
                className="btn danger"
                disabled={busy}
                onClick={() =>
                  void run(() => google.disconnect(token, "all"), "Google disconnected and access revoked").then(() => setManaging(null))
                }
              >
                Disconnect Google entirely
              </button>
            </div>
          ) : (
            <p className="muted">Only the workspace's Google operator can change this connection.</p>
          )}
        </Modal>
      ) : null}
    </section>
  );
}
