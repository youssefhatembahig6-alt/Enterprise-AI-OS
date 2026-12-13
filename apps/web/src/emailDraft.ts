/**
 * Email from a chat answer (M8). "Send email" under a verified sales report prepares a
 * draft for exactly that report: the draft is created from the answer's own run id, never
 * from "the latest report", so a slower or newer report cannot take its place. Preparing a
 * draft sends nothing: the draft waits in Approvals as "Pending approval" until the
 * employee approves that exact version and presses "Send now" (ADR 0601).
 */

import { actions, type Draft, type Provider } from "./actions.js";

export function prepareEmailDraft(
  token: string,
  reportRunId: string,
  recipientUserId: string,
  provider: Provider = "mailpit",
): Promise<Draft> {
  return actions.create(token, reportRunId, recipientUserId, provider);
}

/** Gmail sends only to the server's allowlist (the server checks it again). */
export function gmailRecipientBlocked(email: string, allowed: readonly string[]): boolean {
  return !allowed.map((a) => a.toLowerCase()).includes(email.toLowerCase());
}

/** Short status names shown to employees (the API's own status names stay unchanged). */
const LABELS: Record<string, string> = {
  draft: "Pending approval",
  approved: "Approved — not sent",
  queued: "Sending",
  sending: "Sending",
  uncertain: "Delivery uncertain",
  delivered: "Delivered",
  blocked: "Blocked",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function draftStatusLabel(status: string): string {
  return LABELS[status] ?? status;
}

/**
 * The recipient choices for one report (review Dec 10, F8): people who may not see it are
 * shown but cannot be chosen, with the reason in their label.
 */
export function recipientChoice(
  r: { display_name: string; email: string; can_receive?: boolean | null },
  what: "report" | "sources" = "report",
): {
  label: string;
  disabled: boolean;
} {
  const blocked = r.can_receive === false;
  const why = what === "sources" ? " — cannot open these sources" : " — cannot see this report";
  return {
    label: `${r.display_name} (${r.email})${blocked ? why : ""}`,
    disabled: blocked,
  };
}
