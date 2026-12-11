/**
 * Scheduled tasks (ADR 0603): weekday presets, plain-language run results, and the chat
 * suggestion for requests such as "every day at 9 send my manager yesterday's sales".
 * Nothing here schedules anything: the suggestion only fills the form, which the
 * employee saves.
 */

import type { Occurrence, Schedule, TaskFields } from "./actions.js";

export const MON = 1;
export const TUE = 2;
export const WED = 4;
export const THU = 8;
export const FRI = 16;
export const SAT = 32;
export const SUN = 64;
export const EVERY_DAY = 127;
/** Egypt's working week. */
export const SUN_THU = SUN | MON | TUE | WED | THU;
export const MON_FRI = MON | TUE | WED | THU | FRI;

/** Display order starts the week on Sunday, as NileTech's does. */
export const DAYS: { bit: number; short: string; long: string }[] = [
  { bit: SUN, short: "Sun", long: "Sunday" },
  { bit: MON, short: "Mon", long: "Monday" },
  { bit: TUE, short: "Tue", long: "Tuesday" },
  { bit: WED, short: "Wed", long: "Wednesday" },
  { bit: THU, short: "Thu", long: "Thursday" },
  { bit: FRI, short: "Fri", long: "Friday" },
  { bit: SAT, short: "Sat", long: "Saturday" },
];

export type Repeat = "daily" | "workdays" | "weekly" | "custom";

export function repeatOf(weekdays: number): Repeat {
  if (weekdays === EVERY_DAY) return "daily";
  if (weekdays === SUN_THU) return "workdays";
  if (DAYS.some((d) => d.bit === weekdays)) return "weekly";
  return "custom";
}

/** The browser's time zone, or Cairo when the browser does not say. */
export function localZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "Africa/Cairo";
  } catch {
    return "Africa/Cairo";
  }
}

export function blankTask(): TaskFields {
  return {
    title: null,
    question: "",
    recipientUserId: null,
    toManager: false,
    runTime: "08:00",
    weekdays: EVERY_DAY,
    timezone: localZone(),
    autoSend: false,
  };
}

/** The form's values for an existing task. */
export function taskFields(s: Schedule): TaskFields {
  return {
    title: s.title ?? null,
    question: s.question,
    recipientUserId: s.to_manager ? null : s.recipient.user_id,
    toManager: Boolean(s.to_manager),
    runTime: (s.run_time ?? "08:00").slice(0, 5),
    weekdays: s.weekdays ?? EVERY_DAY,
    timezone: s.timezone ?? localZone(),
    autoSend: Boolean(s.auto_send),
  };
}

const REASONS: Record<string, string> = {
  owner_inactive: "your account is not active",
  pack_disabled: "email actions are turned off for your organization",
  report_pack_disabled: "sales reports are turned off for your organization",
  connector_disabled: "email delivery is turned off for your organization",
  recipient_not_authorized: "the recipient is not allowed to see this report",
  recipient_inactive: "the recipient's account is not active",
  recipient_not_found: "the recipient no longer exists",
  no_manager: "no manager is recorded for you",
  source_access_revoked: "you can no longer see this report",
  unsupported_source: "only verified sales reports can be emailed",
  attachment_render_failed: "the PDF could not be made",
};

export function reasonText(reason: string | null | undefined): string {
  if (!reason) return "";
  if (reason.startsWith("run_")) return "the assistant could not produce a verified report for this question";
  return REASONS[reason] ?? reason.replace(/_/g, " ");
}

export type RunTone = "ok" | "warn" | "error" | "unknown";

/** One run's result in plain words, with a tone for its badge. */
export function runResult(o: Occurrence): { tone: RunTone; text: string } {
  switch (o.status) {
    case "running":
      return { tone: "unknown", text: "Running now…" };
    case "sent": {
      if (o.email_status === "delivered") return { tone: "ok", text: "Sent" };
      if (o.email_status === "blocked" || o.email_status === "failed")
        return { tone: "error", text: "Not delivered. See Approvals." };
      if (o.email_status === "uncertain") return { tone: "warn", text: "Delivery being checked" };
      return { tone: "warn", text: "Sending…" };
    }
    case "review": {
      const stopped = o.status_reason?.startsWith("auto_send_stopped:")
        ? o.status_reason.slice("auto_send_stopped:".length)
        : null;
      if (o.email_status === "delivered") return { tone: "ok", text: "Sent after your review" };
      if (o.email_status === "cancelled") return { tone: "unknown", text: "You cancelled this email" };
      if (stopped) {
        return { tone: "warn", text: `Not sent: ${reasonText(stopped)}. The email waits for you in Approvals.` };
      }
      return { tone: "warn", text: "Waiting for your review in Approvals" };
    }
    case "blocked":
      return { tone: "error", text: `Stopped: ${reasonText(o.status_reason)}` };
    case "failed":
      return { tone: "error", text: `No email: ${reasonText(o.status_reason)}` };
    default:
      return { tone: "unknown", text: o.status };
  }
}

/** The rule for a list row; older tasks have only an interval. */
export function ruleText(s: Schedule): string {
  if (s.rule) return s.rule;
  const days = s.interval_seconds / 86400;
  return days === 1 ? "Every day" : Number.isInteger(days) ? `Every ${days} days` : "Repeating";
}

// -- chat suggestion -------------------------------------------------------------------

const RECURRING: { re: RegExp; weekdays: number }[] = [
  { re: /\b(?:every|each)\s+(?:working|work|business)\s+day\b|\bevery\s+weekday\b|\bon\s+weekdays\b/i, weekdays: SUN_THU },
  { re: /\b(?:every|each)\s+(?:day|morning|evening|night)\b|\bdaily\b|كل\s+يوم|يومي(?:ا|ًا|اً)?/i, weekdays: EVERY_DAY },
  { re: /\b(?:every|each)\s+week\b|\bweekly\b|كل\s+أسبوع|كل\s+اسبوع|أسبوعي(?:ا|ًا|اً)?|اسبوعي(?:ا|ًا|اً)?/i, weekdays: SUN },
];
const DAY_WORDS: [RegExp, number][] = [
  [/\b(?:every|each|on)\s+sundays?\b/i, SUN],
  [/\b(?:every|each|on)\s+mondays?\b/i, MON],
  [/\b(?:every|each|on)\s+tuesdays?\b/i, TUE],
  [/\b(?:every|each|on)\s+wednesdays?\b/i, WED],
  [/\b(?:every|each|on)\s+thursdays?\b/i, THU],
  [/\b(?:every|each|on)\s+fridays?\b/i, FRI],
  [/\b(?:every|each|on)\s+saturdays?\b/i, SAT],
];
const ACTION = /\b(?:send|e-?mail|mail|forward|share|report)\b|ابعت|ابعث|أرسل|ارسل|تقرير/i;
const MANAGER = /\b(?:my|the|our)\s+(?:manager|boss|line\s+manager|team\s+lead)\b|مديري|المدير/i;
const CLOCK = /\b(?:at|@)\s*(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?=\W|$)|الساعة\s*(\d{1,2})(?::(\d{2}))?/i;

function clockOf(text: string): string {
  const m = CLOCK.exec(text);
  if (!m) {
    if (/\b(?:evening|night)\b/i.test(text)) return "18:00";
    return "08:00";
  }
  let hour = Number(m[1] ?? m[4]);
  const minute = Number(m[2] ?? m[5] ?? 0);
  const half = (m[3] ?? "").toLowerCase().replace(/\./g, "");
  if (half === "pm" && hour < 12) hour += 12;
  if (half === "am" && hour === 12) hour = 0;
  if (hour > 23 || minute > 59) return "08:00";
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

const DELIVERY =
  /^\s*(?:please\s+)?(?:send|e-?mail|mail)(?:\s+(?:to\s+)?(?:my\s+manager|me|the\s+team|us))?(?:\s+(?:with|a\s+copy\s+of))?\s+|^\s*(?:ابعت|ابعث|ارسل|أرسل)(?:\s*(?:لمديري|لمدير|لي|ليا))?\s+/iu;

/** The question each run asks: the request without its "every day at 9" part. */
function runQuestion(text: string): string {
  let q = text;
  for (const { re } of RECURRING) q = q.replace(new RegExp(re.source, "gi"), " ");
  for (const [re] of DAY_WORDS) q = q.replace(new RegExp(re.source, "gi"), " ");
  q = q.replace(/\b(?:and\s+)?(?:sun|mon|tues|wednes|thurs|fri|satur)days?\b/gi, " ");
  q = q.replace(new RegExp(CLOCK.source, "gi"), " ").replace(/\b(?:in\s+the\s+)?(?:morning|evening)\b/gi, " ");
  // The delivery is the task's job, not the question's: "send my manager X" asks only X.
  q = q.replace(DELIVERY, " ").replace(/\s+to\s+(?:my\s+manager|me)\s*([.?!]?)\s*$/i, "$1");
  q = q.replace(/\s+([,.?!])/g, "$1").replace(/^[\s,.]+|[\s,]+$/g, "").replace(/\s{2,}/g, " ");
  return q ? q.charAt(0).toUpperCase() + q.slice(1) : text.trim();
}

/**
 * A recurring request typed in the chat, read into the Scheduled tasks form; null when
 * the message is not one. The employee checks and saves the form: this never schedules.
 */
export function suggestTask(text: string, timezone = localZone()): TaskFields | null {
  const trimmed = text.trim();
  if (!trimmed || trimmed.length > 2000 || !ACTION.test(trimmed)) return null;
  let weekdays = 0;
  // "every Monday and Wednesday": one "every <day>" makes every day name count.
  if (DAY_WORDS.some(([re]) => re.test(trimmed))) {
    for (const d of DAYS) if (new RegExp(`\\b${d.long}s?\\b`, "i").test(trimmed)) weekdays |= d.bit;
  }
  if (!weekdays) {
    const found = RECURRING.find(({ re }) => re.test(trimmed));
    if (!found) return null;
    weekdays = found.weekdays;
  }
  return {
    title: null,
    question: runQuestion(trimmed),
    recipientUserId: null,
    toManager: MANAGER.test(trimmed),
    runTime: clockOf(trimmed),
    weekdays,
    timezone,
    autoSend: false,
  };
}
