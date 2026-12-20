/**
 * The rows of the composer's connector popover. Pure, so node:test covers it.
 *
 * A switch here only means "use this source for my questions in this chat". It never
 * connects or disconnects an account, pauses a workspace source or grants anything; those
 * stay on the Connectors page. A provider that cannot be chosen shows its real state, and
 * the action that leads to its settings.
 */

import { CONSULTANT_SOURCES, type ConsultantSource } from "./consultant.js";
import { cardView as googleCard, driveScopeReady, services, type GoogleStatus } from "./google.js";
import { cardView as liveCard, liveAvailability, NAMES, PROVIDERS, type IntegrationsStatus } from "./integrations.js";
import type { SourceScope } from "./reports.js";

/** normal: one of Company data or Drive. consultant: several. view: a dashboard question,
 * which the server answers from the sales data only. */
export type PickerMode = "normal" | "consultant" | "view";
export type RowKey = "company" | ConsultantSource | (typeof services)[number] | "github" | "local_folder";

export interface PickerRow {
  key: RowKey;
  name: string;
  /** one: a single choice; many: on or off; none: shown with its status only. */
  choice: "one" | "many" | "none";
  checked: boolean;
  disabled?: boolean;
  status?: string;
  hint?: string;
  action?: { label: string; to: "connectors" | "activity" | "files" };
}

export interface PickerInput {
  mode: PickerMode;
  sources: SourceScope;
  consultSources: readonly ConsultantSource[];
  consultantOn: boolean;
  google: GoogleStatus | null;
  integrations: IntegrationsStatus | null;
  /** The workspace's enabled connectors; undefined while they load. */
  enabled: readonly string[] | undefined;
  canAdmin: boolean;
  desktop: boolean;
}

export function pickerRows(p: PickerInput): PickerRow[] {
  const rows: PickerRow[] = [];
  if (p.mode === "consultant") {
    for (const s of CONSULTANT_SOURCES)
      rows.push({ key: s.key, name: s.label, choice: "many", checked: p.consultSources.includes(s.key) });
  } else {
    rows.push({
      key: "company",
      name: p.mode === "view" ? "Company sales data" : "Company data",
      choice: "one",
      checked: p.mode === "view" || p.sources === "company",
      disabled: p.mode === "view",
      hint: p.mode === "view" ? "The source of this dashboard view" : "Reports and documents you can open",
    });
  }
  rows.push(...googleRows(p), ...liveRows(p), ...workspaceRows(p));
  return rows;
}

function googleRows(p: PickerInput): PickerRow[] {
  const g = p.google;
  if (!g?.available) return [];
  return services.flatMap((key): PickerRow[] => {
    if (!g[key]?.connector_enabled) return [];
    const card = googleCard(g, key);
    const base = { key, name: card.name, choice: "none" as const, checked: false, hint: card.line };
    if (key === "drive" && driveScopeReady(g)) {
      if (p.mode === "normal") return [{ ...base, choice: "one", checked: p.sources === "drive", hint: "Only the connected folder's PDFs you can open" }];
      return [{ ...base, status: "Not used here", hint: p.mode === "view" ? "Dashboard questions use the sales data" : "Consultant does not read Drive" }];
    }
    switch (card.action?.kind) {
      case "connect":
      case "reconnect":
        return [{ ...base, action: { label: card.action.label, to: "connectors" } }];
      case "setup":
        return [{ ...base, action: { label: "Set up", to: "connectors" } }];
      case "manage":
        return [{ ...base, action: { label: "Manage", to: "connectors" } }];
      default:
        return [{ ...base, status: card.action?.label ?? card.line }];
    }
  });
}

function liveRows(p: PickerInput): PickerRow[] {
  if (!p.integrations) return [];
  const usable = liveAvailability(p.integrations);
  return PROVIDERS.flatMap((key): PickerRow[] => {
    const s = p.integrations?.providers[key];
    if (!s || s.state === "disabled") return []; // off for this workspace
    const card = liveCard(s);
    const base = { key, name: NAMES[key], choice: "none" as const, checked: false, hint: card.detail };
    if (usable[key]) {
      const wait = blocked(card.label);
      if (wait) return [{ ...base, status: wait }];
      if (p.mode === "consultant")
        return [{ ...base, choice: "many", checked: p.consultSources.includes(key), hint: key === "web_search" ? "Sends only a query you approve" : card.detail }];
      return [{ ...base, status: p.mode === "view" ? "Not used here" : p.consultantOn ? "In Consultant" : "Connected" }];
    }
    if (card.actions.includes("connect"))
      return [{ ...base, action: { label: s.state === "expired" ? "Reconnect" : "Connect", to: "connectors" } }];
    if (s.can_manage) return [{ ...base, action: { label: "Manage", to: "connectors" } }];
    return [{ ...base, status: card.label }];
  });
}

/** Connected, but the person's account is not ready to be read yet. */
function blocked(label: string): string | null {
  return label === "Waiting for approval" || label === "Not linked" || label === "Choose a site" ? label : null;
}

function workspaceRows(p: PickerInput): PickerRow[] {
  const rows: PickerRow[] = [];
  const base = { choice: "none" as const, checked: false };
  if (p.enabled?.includes("github"))
    rows.push({
      ...base, key: "github", name: "GitHub", hint: "Synced for the whole workspace",
      ...(p.canAdmin ? { action: { label: "Manage", to: "activity" as const } } : { status: "Workspace" }),
    });
  if (p.enabled?.includes("local_folder"))
    rows.push({
      ...base, key: "local_folder", name: "Local folders", hint: "Folders on this computer, in the desktop app",
      ...(p.desktop ? { action: { label: "Manage", to: "files" as const } } : { status: "Desktop app" }),
    });
  return rows;
}

/** Search as typed: any part of the name, upper or lower case. */
export function searchRows(rows: readonly PickerRow[], query: string, displayName?: (name: string) => string): PickerRow[] {
  const q = query.trim().toLocaleLowerCase();
  if (!q) return [...rows];
  // Arabic construct phrases often omit the article, e.g. مبيعات الشركة.
  const term = q.replace(/^ال(?=.{3})/u, "");
  return rows.filter(({ name }) =>
    name.toLocaleLowerCase().includes(q) || displayName?.(name).toLocaleLowerCase().includes(term)
  );
}

/** Normal chat: one source at a time. Turning Drive off returns to Company data, and
 * Company data itself stays on, so a question always has exactly the source shown. */
export function chooseOne(now: SourceScope, key: RowKey): SourceScope {
  return key === "drive" ? (now === "drive" ? "company" : "drive") : "company";
}

export function toggleMany(now: readonly ConsultantSource[], key: RowKey): ConsultantSource[] {
  const k = key as ConsultantSource;
  return now.includes(k) ? now.filter((s) => s !== k) : [...now, k];
}
