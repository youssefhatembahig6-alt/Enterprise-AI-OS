/**
 * Consultant integrations (ADR 1001): Google Docs, Odoo, Jira Cloud, Slack and public web
 * search. Status cards, connection test, one bounded preview read, personal connection
 * (Docs and Jira) and local disconnect. Pure view logic lives here so node:test covers it.
 *
 * The browser never sees a provider credential and never names a tenant, user, role,
 * origin, URL to fetch, JQL or domain: the server resolves all of those.
 */

import { request } from "./api.js";

export const PROVIDERS = ["google_docs", "odoo", "jira", "slack", "web_search"] as const;
export type Provider = (typeof PROVIDERS)[number];

export const OPERATIONS = {
  google_docs: ["docs.read_document"],
  odoo: ["odoo.read_sales_orders", "odoo.read_invoices"],
  jira: ["jira.search_issues"],
  slack: ["slack.read_channel_history"],
  web_search: ["web.search"],
} as const satisfies Record<Provider, readonly string[]>;
export type Operation = (typeof OPERATIONS)[Provider][number];

export type IntegrationState =
  | "disabled" | "setup_needed" | "connected" | "expired" | "denied" | "error" | "disconnected";
export type Outcome = "ok" | "empty" | "truncated" | "stale" | "unavailable" | "denied" | "rate_limited";

export interface ProviderStatus {
  provider: Provider;
  state: IntegrationState;
  tenant_enabled: boolean | null;
  scope?: "tenant" | "user";
  configured: boolean | null;
  operations: Partial<Record<Operation, boolean>>;
  sources: number;
  identity_mapped?: boolean | null;
  /** Jira only (the owner's card): sites the grant reaches and the chosen one. */
  sites?: {
    available: { cloud_id: string; site_url: string; name: string | null }[];
    selected: string | null;
    site_url: string | null;
  } | null;
  connection: {
    account: string | null;
    fake: boolean;
    state: string;
    connected_at: string | null;
    last_verified_at: string | null;
    disconnected_at: string | null;
    remote_revocation: "not_applicable" | "pending" | "confirmed" | "failed";
    last_error_code: string | null;
  } | null;
  can_manage: boolean;
  can_disconnect: boolean;
  fake: boolean;
}

export interface AccountMapping { user_id: string; email: string; external_user_id: string; account?: string | null }
export interface AdminOverview {
  jira_mappings: AccountMapping[];
  jira_pending: AccountMapping[];
  slack_mappings: AccountMapping[];
}

export interface IntegrationsStatus {
  fake: boolean;
  providers: Partial<Record<Provider, ProviderStatus>>;
}

export interface Evidence {
  id: string;
  source: Provider;
  kind: "internal_record" | "company_policy" | "conversation" | "public_lead" | "user_assumption" | "computed_result";
  title: string;
  text: string | null;
  facts: Record<string, string | number | boolean | null>;
  money: { amount: string; currency: string }[];
  locator: { object_ref: string; detail: Record<string, string>; url: string | null };
  observed_at: string;
  revision: string | null;
  classification: string;
  completeness: "complete" | "partial" | "non_atomic";
  untrusted: true;
}

export interface DocsCheck {
  budget: string | null;
  calculations: { label: string; inputs: { ref: string }[] }[];
  evidence: Evidence[];
  fake: boolean;
  checked_at: string;
}

export interface ReadResult {
  provider: Provider;
  operation: Operation;
  outcome: Outcome;
  completeness: "complete" | "partial" | "non_atomic";
  retry_after_seconds: number | null;
  detail_code: string | null;
  fake: boolean;
  evidence: Evidence[];
  /** Odoo only: per-document-kind, per-currency sums of a whole read (never mixed). */
  summary?: OdooTotal[] | null;
}

export interface OdooTotal {
  document: "customer_invoice" | "customer_refund" | "sales_order";
  currency: string;
  count: number;
  amount_untaxed: string;
  amount_tax: string;
  amount_total: string;
  amount_residual?: string;
}

/** One line per Odoo total, e.g. "2 customer invoices · USD · 2,300.00 total · 750.00 open". */
export function odooTotalText(t: OdooTotal): string {
  const kind = { customer_invoice: "customer invoice", customer_refund: "customer refund", sales_order: "confirmed sales order" }[t.document];
  const fmt = (v: string) => Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const parts = [`${t.count} ${kind}${t.count === 1 ? "" : "s"}`, t.currency, `${fmt(t.amount_untaxed)} before tax`, `${fmt(t.amount_total)} total`];
  if (t.amount_residual !== undefined) parts.push(`${fmt(t.amount_residual)} open`);
  return parts.join(" · ");
}

export const NAMES: Record<Provider, string> = {
  google_docs: "Google Docs",
  odoo: "Odoo",
  jira: "Jira Cloud",
  slack: "Slack",
  web_search: "Web search",
};

const base = "/api/v1/connectors";
const post = <T>(path: string, token: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }, token);

export const integrations = {
  status: (token: string) => request<IntegrationsStatus>(`${base}/status`, {}, token),
  /** Ask the server for a single-use approval: it screens the text first and refuses
   *  (query_unsafe, quota_exhausted, ...) before anything is stored or sent. */
  approveWeb: (token: string, query: string, purpose: "preview" | "consultant") =>
    post<WebApprovalOut>(`${base}/web_search/approvals`, token, { query: approvalText(query), purpose }),
  test: (token: string, provider: Provider) =>
    post<{ ok: boolean; code: string; account: string | null; fake: boolean }>(`${base}/${provider}/test`, token),
  start: (token: string, provider: "google_docs" | "jira") =>
    post<{ state?: string; fake?: boolean; authorization_url?: string }>(`${base}/${provider}/start`, token),
  disconnect: (token: string, provider: Provider) =>
    post<{ state: string; remote_revocation: string }>(`${base}/${provider}/disconnect`, token),
  preview: (token: string, provider: Provider, body: Record<string, unknown>) =>
    post<ReadResult>(`${base}/${provider}/preview`, token, body),
  recheck: (token: string, evidenceId: string) =>
    request<{ state: "valid" | "changed" | "revoked" | "expired"; reason?: string; url?: string | null }>(
      `${base}/evidence/${encodeURIComponent(evidenceId)}`, {}, token),
  removeDocument: (token:string, id:string) =>
    request(`${base}/sources/${encodeURIComponent(id)}`,{method:"DELETE"},token),
  documents: (token: string) =>
    request<{ source_id: string; document: string; label: string }[]>(`${base}/google_docs/documents`, {}, token),
  compareDocument: (token: string, run: string, source_id: string) =>
    post<DocsCheck>(`/api/v1/consultant/runs/${encodeURIComponent(run)}/google-docs`, token, { source_id }),
  selectJiraSite: (token: string, cloud_id: string) =>
    request<{ cloud_id: string; site_url: string; name: string | null }>(
      `${base}/jira/site`, { method: "PUT", body: JSON.stringify({ cloud_id }) }, token),
  adminOverview: (token: string) =>
    request<AdminOverview>("/api/v1/admin/integrations", {}, token),
  approveJira: (token: string, user_id: string, external_user_id: string) =>
    request<{ mapped: boolean }>("/api/v1/admin/integrations/jira-mappings",
      { method: "PUT", body: JSON.stringify({ user_id, external_user_id }) }, token),
  mapSlack: (token: string, user_id: string, external_user_id: string) =>
    request<{ mapped: boolean }>("/api/v1/admin/integrations/slack-mappings",
      { method: "PUT", body: JSON.stringify({ user_id, external_user_id }) }, token),
  unmapSlack: (token: string, user_id: string) =>
    request<{ mapped: boolean }>(`/api/v1/admin/integrations/slack-mappings/${encodeURIComponent(user_id)}`,
      { method: "DELETE" }, token),
  removeJiraApproval: (token: string, user_id: string) =>
    request<{ mapped: boolean }>(`/api/v1/admin/integrations/jira-mappings/${encodeURIComponent(user_id)}`,
      { method: "DELETE" }, token),
  /** Operators only: turn one provider on or off for the whole workspace. */
  setSwitch: (token: string, provider: Provider, enabled: boolean) =>
    request<{ provider: Provider; enabled: boolean; seeded_policies: Operation[] }>(
      `/api/v1/admin/integrations/${provider}/switch`, { method: "PUT", body: JSON.stringify({ enabled }) }, token),
  selectDocument: (token: string, document: string, label: string) =>
    post<{ source_id: string }>(`${base}/google_docs/documents`, token, { document, label }),
};

// -- pure view logic ---------------------------------------------------------------------

export const LIVE_KEYS: Record<Provider, true> = {
  google_docs: true, odoo: true, jira: true, slack: true, web_search: true,
};

/** Connected, but the person's account is not ready to be read yet: why, or null. */
export function waitingFor(s: ProviderStatus): string | null {
  if (s.state !== "connected") return null;
  // The server refuses an unlinked Slack account to managers too; their card still tests it.
  if (s.provider === "slack" && s.identity_mapped === false) return "Not linked";
  const { label } = cardView(s);
  if (label === "Waiting for approval" || label === "Choose a site") return label;
  // The server refuses a read with no allowed source. Web search has no source list.
  return s.provider !== "web_search" && s.sources === 0 ? "No sources" : null;
}

/** Which providers this person could read in a consultant run right now: switched on,
 * connected, not waiting for a link, approval, site or source, and at least one operation allowed. Web search also needs a per-run query
 * approval, so it is offered here but only sent with an approved query. */
export function liveAvailability(s: IntegrationsStatus): Partial<Record<Provider, boolean>> {
  const out: Partial<Record<Provider, boolean>> = {};
  for (const p of PROVIDERS) {
    const st = s.providers[p];
    out[p] = Boolean(st && st.state === "connected" && !waitingFor(st) && Object.values(st.operations).some(Boolean));
  }
  return out;
}

export interface CardView {
  label: string;
  tone: "ok" | "warn" | "crit" | "muted";
  detail: string;
  actions: ("test" | "connect" | "preview" | "disconnect")[];
}

/** One card's text and the actions this caller may take. Unknown or missing status is
 * shown as an error for that card only; the other providers stay usable. */
export function cardView(status: ProviderStatus | undefined): CardView {
  if (!status) return { label: "Unavailable", tone: "crit", detail: "Status could not be loaded.", actions: [] };
  const fake = status.fake || status.connection?.fake ? " · Fake" : "";
  const account = status.connection?.account ? ` · ${status.connection.account}` : "";
  const canRead = Object.values(status.operations).some(Boolean);
  const personal = status.scope === "user";
  const connectable = personal && canRead;
  const actions: CardView["actions"] = [];
  switch (status.state) {
    case "disabled":
      return { label: "Off", tone: "muted", detail: status.can_manage ? "Turn it on to let allowed staff use it." : "Not enabled for this workspace.", actions };
    case "denied":
      return { label: "No access", tone: "muted", detail: "Ask an administrator for access.", actions };
    case "setup_needed":
      if (connectable) actions.push("connect");
      if (!personal && status.can_manage) actions.push("test");
      return {
        label: "Setup needed",
        tone: "warn",
        detail: personal ? "Connect your own account." : status.can_manage ? "Test the connection to finish setup." : "An administrator has not finished setup.",
        actions,
      };
    case "connected":
      if (status.provider === "jira" && status.identity_mapped === false) {
        if (status.can_disconnect) actions.push("disconnect");
        return { label: "Waiting for approval", tone: "warn", detail: "An administrator must approve this Atlassian account before Jira is read" + account + ".", actions };
      }
      if (status.provider === "slack" && status.identity_mapped === false && !status.can_manage) {
        return { label: "Not linked", tone: "warn", detail: "Ask an administrator to link your Slack account before Slack is read.", actions };
      }
      if (status.provider === "jira" && status.sites && !status.sites.selected) {
        if (status.can_disconnect) actions.push("disconnect");
        return { label: "Choose a site", tone: "warn", detail: "Pick the Jira site to read. Nothing is read until you choose.", actions };
      }
      if (status.can_manage || personal) actions.push("test");
      if (canRead) actions.push("preview");
      if (status.can_disconnect) actions.push("disconnect");
      return { label: "Connected" + fake, tone: "ok", detail: freshness(status) + account + (status.sites?.site_url ? ` · ${status.sites.site_url.replace("https://", "")}` : ""), actions };
    case "expired":
      if (connectable) actions.push("connect");
      if (status.can_disconnect) actions.push("disconnect");
      return { label: "Expired", tone: "warn", detail: status.connection?.last_error_code === "identity_changed" ? "A different Atlassian account answered. Reconnect with your own account." : "Reauthorize to keep reading.", actions };
    case "disconnected":
      if (connectable) actions.push("connect");
      if (!personal && status.can_manage) actions.push("test");
      return { label: "Disconnected", tone: "muted", detail: revocationText(status), actions };
    default:
      if (status.can_manage || personal) actions.push("test");
      return { label: "Temporary error", tone: "crit", detail: "Try again shortly. Other connectors are unaffected.", actions };
  }
}

function freshness(status: ProviderStatus): string {
  const at = status.connection?.last_verified_at;
  return at ? `Checked ${new Date(at).toLocaleString()}` : "Not checked yet";
}

export function revocationText(status: ProviderStatus): string {
  switch (status.connection?.remote_revocation) {
    case "confirmed": return "Unlinked here; access was revoked at the provider.";
    case "pending": return "Unlinked here; revocation at the provider is not confirmed yet.";
    case "failed": return "Unlinked here; revoke the app at the provider as well.";
    default: return "Unlinked here.";
  }
}

export function outcomeText(result: Pick<ReadResult, "outcome" | "retry_after_seconds" | "evidence">): string {
  switch (result.outcome) {
    case "ok": return `${result.evidence.length} item${result.evidence.length === 1 ? "" : "s"} read.`;
    case "empty": return "Nothing matched. This is an empty result, not zero.";
    case "truncated": return `Partial: the first ${result.evidence.length} items only. Totals cannot be taken from this.`;
    case "stale": return "This source is out of date.";
    case "rate_limited": return `The provider is busy. Retry in ${result.retry_after_seconds ?? 30} seconds.`;
    case "denied": return "Access was denied or changed during the read. Nothing is shown.";
    default: return "The source is unavailable. Nothing is assumed from it.";
  }
}

/** Default preview requests. Web search is built separately: its query must be approved. */
export function previewBody(provider: Exclude<Provider, "web_search">, input = "", today = new Date()): Record<string, unknown> {
  switch (provider) {
    case "google_docs": return { document: input.trim() };
    case "odoo": {
      // The last 365 days up to today; input picks orders or (finance only) invoices.
      const end = today.toISOString().slice(0, 10);
      const start = new Date(today.getTime() - 365 * 86400000).toISOString().slice(0, 10);
      const operation = input === "odoo.read_sales_orders" ? input : "odoo.read_invoices";
      return { operation, date_from: start, date_to: end, limit: 80 };
    }
    case "jira": return { projects: ["NT"], statuses: ["open"], limit: 20 };
    case "slack": return { days: 7, limit: 50 };
  }
}

/** The exact text an approval covers: trimmed, inner spaces collapsed (as the server does). */
export function approvalText(query: string): string {
  return query.trim().split(/\s+/).join(" ");
}

/** A single-use approval the server issued for one exact query. */
export interface WebApprovalOut {
  approval_id: string;
  query: string;
  provider: string;
  destination: string;
  credits: number;
  purpose: "preview" | "consultant";
  expires_at: string;
  used_today: number;
  daily_budget: number;
}

/** The body of one approved web preview: the approved text and the server's approval ID. */
export function webSearchBody(approval: { query: string; approval_id: string }): Record<string, unknown> {
  return { query: approval.query, approval_id: approval.approval_id, count: 5 };
}

/** A Slack member ID as Slack shows it (U… or W…), checked before it is sent. */
export function slackMemberId(raw: string): string | null {
  const v = raw.trim().toUpperCase();
  return /^[UW][A-Z0-9]{8,12}$/.test(v) ? v : null;
}
