/**
 * The tenant's Google connection (ADR 0604): status, connect, folder sync and disconnect,
 * and the pure view logic for the New Chat cards and the Sources picker.
 *
 * Connecting opens Google's consent page in a separate window (the system browser on
 * desktop); this app only polls status until the connection changes. No Google token
 * ever reaches the browser: the server keeps them sealed.
 */

import { API_BASE_URL, ApiError, type ApiErrorBody, FETCH_CREDENTIALS } from "./api.js";
import { bearer } from "./sessionToken.js";

export type ServiceState = "unavailable" | "disconnected" | "connecting" | "connected" | "disabled" | "reconnect";

export type DriveSourceState = "sync_pending" | "ready" | "empty" | "error" | "resync_required" | "paused";

export interface DriveSource {
  source_id: string;
  name: string;
  state: DriveSourceState;
  indexed: number;
  skipped: number;
  last_verified_sync_at: string | null;
  last_error_code: string | null;
}

export interface ServiceStatus {
  state: ServiceState;
  connector_enabled: boolean;
  scope_granted: boolean;
}

export interface GmailStatus extends ServiceStatus {
  personal?: boolean;
  can_manage?: boolean;
  live_send_enabled: boolean;
  sender: string | null;
  can_send: boolean;
  allowed_recipients: string[];
}

export interface WorkspaceStatus extends ServiceStatus {
  can_manage: boolean;
  account?: string;
  guests?: string[];
}

export interface GoogleStatus {
  sheets?: WorkspaceStatus;
  calendar?: WorkspaceStatus;
  available: boolean;
  unavailable_reason: string | null;
  fake_google: boolean;
  can_manage: boolean;
  account: string | null;
  connection_status: "none" | "active" | "reconnect_required" | "disconnected";
  last_error_code: string | null;
  revocation_status: string | null;
  connected_at: string | null;
  drive: ServiceStatus & { source: DriveSource | null };
  gmail: GmailStatus;
}

export const services = ["drive", "gmail", "sheets", "calendar"] as const;
export type Service = typeof services[number];

export async function call<T>(token: string, path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_BASE_URL}/api/v1/connectors/google${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", Authorization: bearer(token) },
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error =
      body && typeof body === "object" && "error" in body
        ? (body as { error: ApiErrorBody }).error
        : { code: "http_error", message: `Request failed (${response.status})`, request_id: null };
    throw new ApiError(response.status, error);
  }
  return body as T;
}

/** Once a send is unconfirmed, every check result short of "sent" keeps Check delivery and
 * Start over: even "not created" can be Google catching up, and other refusals (connection
 * changed, Calendar disabled) leave the invitation possibly sent. */
export function calendarErrorState(checking: boolean, status?: number): "uncertain" | "review" {
  if (checking || status === undefined || status >= 500) return "uncertain";
  return "review";
}

export const google = {
  status: async (t: string, signal?: AbortSignal) => {
    const status = await call<GoogleStatus>(t, "/status", { signal });
    if (!status?.drive || !status.gmail) throw new Error("Incomplete Google status");
    return status;
  },
  start: (t: string, service: Service) =>
    call<{ authorization_url: string; request_id: string; expires_at: string }>(t, "/start", {
      method: "POST",
      body: JSON.stringify({ service }),
    }),
  disconnect: (t: string, service: Service | "all") =>
    call<GoogleStatus>(t, "/disconnect", { method: "POST", body: JSON.stringify({ service }) }),
  syncDrive: (t: string) => call<{ source_id: string; status: string; run_id: string }>(t, "/drive/sync", { method: "POST" }),
};

// -- the consent URL (also checked again by the desktop main process) ----------------------

const GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth";

/** Only Google's own consent page, or the local fake Google in development, may open. */
export function consentUrlAllowed(url: string, fake: boolean): boolean {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  if (parsed.username || parsed.password || parsed.hash) return false;
  if (`${parsed.origin}${parsed.pathname}` === GOOGLE_AUTH) return true;
  // Consultant PR 4: Atlassian's consent page for a personal Jira Cloud connection.
  if (`${parsed.origin}${parsed.pathname}` === "https://auth.atlassian.com/authorize") return true;
  return (
    fake &&
    parsed.protocol === "http:" &&
    (parsed.hostname === "localhost" || parsed.hostname === "127.0.0.1") &&
    parsed.pathname === "/o/oauth2/v2/auth"
  );
}

// -- view logic ------------------------------------------------------------------------------

export interface CardView {
  service: Service;
  name: string;
  purpose: string;
  /** One short status line under the name. */
  line: string;
  tone: "ok" | "warn" | "crit" | "muted";
  /** The card's button: what it does for this user now (null: nothing to do). */
  action: { label: string; kind: "connect" | "reconnect" | "manage" | "setup" | "info"; disabled?: boolean } | null;
}

const REASONS: Record<string, string> = {
  google_not_configured: "Not set up on this server",
  tenant_not_enabled: "Not available for this workspace",
  token_key_unavailable: "Server key missing",
  client_config_unavailable: "Server client file missing",
  redirect_uri_not_registered: "Redirect URI not registered",
};

const ERRORS: Record<string, string> = {
  access_denied: "Access was not granted",
  account_mismatch: "That Google account is not allowed here",
  scope_not_granted: "The permission was not granted",
  missing_refresh_token: "Google did not grant offline access",
  state_expired: "The sign-in link expired",
  session_ended: "Your session ended during sign-in",
  invalid_grant: "Google access was revoked",
  token_rejected: "Google rejected the stored access",
  gmail_auth_failed: "Gmail rejected the stored access",
};

export function errorText(code: string | null | undefined): string | null {
  if (!code) return null;
  return ERRORS[code] ?? "Google could not be reached";
}

function driveLine(status: GoogleStatus): Pick<CardView, "line" | "tone"> {
  const source = status.drive.source;
  if (!source) return { line: status.can_manage ? "Connected · set up the folder" : "Connected · folder not set up yet", tone: "warn" };
  switch (source.state) {
    case "ready":
      return { line: `Ready · ${source.indexed} PDF${source.indexed === 1 ? "" : "s"}${source.skipped ? ` · ${source.skipped} skipped` : ""}`, tone: "ok" };
    case "empty":
      return { line: "Connected · no PDFs in the folder", tone: "warn" };
    case "sync_pending":
      return { line: "Sync pending…", tone: "muted" };
    case "resync_required":
      return { line: "Limited access · sync needed", tone: "warn" };
    case "paused":
      return { line: "Paused by an administrator", tone: "warn" };
    default:
      return { line: "Sync failed · try again", tone: "crit" };
  }
}

export function cardView(status: GoogleStatus | null, service: Service): CardView {
  const name = { drive: "Google Drive", gmail: "Gmail", sheets: "Google Sheets", calendar: "Google Calendar" }[service];
  const purpose = { drive: "Search company PDFs", gmail: "Send approved emails", sheets: "Review targets and budgets", calendar: "Find time and schedule meetings" }[service];
  if (!status) return { service, name, purpose, line: "Checking…", tone: "muted", action: null };
  const s = status[service];
  if (!s) return { service, name, purpose, line: "Unavailable", tone: "muted", action: null };
  const manage = service === "drive" ? status.can_manage : status[service]?.can_manage ?? status.can_manage;
  if (!status.available) {
    return {
      service,
      name,
      purpose,
      line: REASONS[status.unavailable_reason ?? ""] ?? "Unavailable",
      tone: "muted",
      action: { label: "Unavailable", kind: "info", disabled: true },
    };
  }
  if (!s.connector_enabled) {
    return { service, name, purpose, line: "Turned off for this workspace", tone: "muted", action: { label: "Off", kind: "info", disabled: true } };
  }
  switch (s.state) {
    case "unavailable":
      return { service, name, purpose, line: "Account unavailable", tone: "muted", action: null };
    case "connecting":
      // A started sign-in may never come back (window closed, pop-up lost): the operator
      // can always start again, which replaces the pending request.
      return {
        service,
        name,
        purpose,
        line: "Waiting for Google…",
        tone: "muted",
        action: manage ? { label: "Try again", kind: "connect" } : { label: "Connecting…", kind: "info", disabled: true },
      };
    case "reconnect":
      return {
        service,
        name,
        purpose,
        line: errorText(status.last_error_code) ?? "Reconnect needed",
        tone: "crit",
        action: manage ? { label: "Reconnect", kind: "reconnect" } : { label: "Needs the operator", kind: "info", disabled: true },
      };
    case "connected": {
      if (service === "sheets" || service === "calendar") {
        return { service, name, purpose, line: purpose, tone: "ok", action: { label: service === "sheets" ? "Analyze" : "Schedule", kind: "manage" } };
      }
      const detail =
        service === "drive"
          ? driveLine(status)
          : status.gmail.live_send_enabled
            ? { line: status.gmail.sender ? `Sends as ${status.gmail.sender}` : "Connected", tone: "ok" as const }
            : { line: "Connected · live sending is off", tone: "warn" as const };
      if (service === "drive" && manage && !status.drive.source) {
        // Connected, but the folder is not set up yet: that is the operator's next step.
        return { service, name, purpose, ...detail, action: { label: "Set up folder", kind: "setup" } };
      }
      return { service, name, purpose, ...detail, action: { label: "✓ Connected", kind: "manage" } };
    }
    case "disabled":
    case "disconnected":
    default: {
      const failed = errorText(status.last_error_code);
      return {
        service,
        name,
        purpose,
        line: failed && s.state === "disconnected" ? failed : purpose,
        tone: failed && s.state === "disconnected" ? "warn" : "muted",
        action: manage ? { label: "Connect", kind: "connect" } : { label: "Not connected", kind: "info", disabled: true },
      };
    }
  }
}

export function connectedCount(status: GoogleStatus | null): number {
  if (!status) return 0;
  return services.filter((s) => status[s]?.state === "connected").length;
}

/** Drive-only questions are possible once the folder's PDFs are ready for this user. */
export function driveScopeReady(status: GoogleStatus | null): boolean {
  return Boolean(status?.available && status.drive.state === "connected" && status.drive.source?.state === "ready");
}

/** Keep polling while something is changing; slow down otherwise. */
export function pollDelay(status: GoogleStatus | null): number {
  if (!status) return 5000;
  const changing =
    services.some((s) => status[s]?.state === "connecting") ||
    status.drive.source?.state === "sync_pending";
  return changing ? 2000 : 30000;
}

/** Local disconnection can succeed even if Google did not confirm revocation. */
export function disconnectMessage(result: GoogleStatus): string {
  switch (result.revocation_status) {
    case "revoked": return "Google disconnected and access revoked";
    case "failed": return "Disconnected locally. Google revocation failed. Remove access in your Google Account.";
    case "not_attempted": return "Disconnected locally. Revocation was not attempted. Check access in your Google Account.";
    default: return "Disconnected locally. Check access in your Google Account.";
  }
}
