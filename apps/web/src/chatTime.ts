/**
 * Locale- and timezone-aware chat timestamps and elapsed-duration formatting.
 * Never invents timestamps: callers pass real ISO timestamps or measured durations.
 */

const formats = new Map<string, Intl.DateTimeFormat>();

function formatter(locale: string | undefined, kind: string, options: Intl.DateTimeFormatOptions) {
  const key = [locale, kind].join("/");
  let fmt = formats.get(key);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat(locale, options);
    formats.set(key, fmt);
  }
  return fmt;
}

function parseDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

/** Local clock time, e.g. "10:42 PM" (or 24-hour depending on user locale). */
export function formatClockTime(iso: string | null | undefined, locale?: string): string | null {
  const date = parseDate(iso);
  if (!date) return null;
  return formatter(locale, "clock", {
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}

/** Full local date and time for tooltips and accessible titles. */
export function formatFullDateTime(iso: string | null | undefined, locale?: string): string | null {
  const date = parseDate(iso);
  if (!date) return null;
  return formatter(locale, "full", {
    dateStyle: "medium",
    timeStyle: "medium",
  }).format(date);
}

/** Calendar day key in the user's local timezone (YYYY-MM-DD). */
export function localDayKey(iso: string | null | undefined): string | null {
  const date = parseDate(iso);
  if (!date) return null;
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

export function sameLocalDay(aIso: string | null | undefined, bIso: string | null | undefined): boolean {
  const a = localDayKey(aIso);
  const b = localDayKey(bIso);
  return a !== null && b !== null && a === b;
}

/** Subtle date separator heading ("Today", "Yesterday", or localized date). */
export function formatDateHeading(
  iso: string | null | undefined,
  now: Date = new Date(),
  locale?: string,
): string | null {
  const date = parseDate(iso);
  if (!date) return null;
  const todayKey = localDayKey(now.toISOString());
  const dateKey = localDayKey(date.toISOString());
  const ar = locale?.startsWith("ar");
  if (dateKey === todayKey) return ar ? "اليوم" : "Today";
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  if (dateKey === localDayKey(yesterday.toISOString())) return ar ? "أمس" : "Yesterday";
  const sameYear = date.getFullYear() === now.getFullYear();
  return formatter(locale, sameYear ? "short" : "dated", {
    month: "short",
    day: "numeric",
    ...(sameYear ? {} : { year: "numeric" }),
  }).format(date);
}

/** Compact live elapsed timer while the assistant is working: "0s", "12s", "1m 05s". */
export function formatLiveElapsed(ms: number, ar = false): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  if (ar) return totalSeconds < 60 ? `${totalSeconds}ث` : `${Math.floor(totalSeconds / 60)}د ${totalSeconds % 60}ث`;
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

/** Precise completed response duration: "0.4s", "18.4s", "1m 12s". */
export function formatCompletedDuration(ms: number | null | undefined, ar = false): string | null {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) return null;
  if (ar) return `${(ms / 1000).toFixed(1)} ثانية`;
  if (ms < 60_000) {
    const seconds = Math.round(ms / 100) / 10;
    return `${seconds.toFixed(1)}s`;
  }
  const totalSeconds = Math.round(ms / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return seconds === 0 ? `${minutes}m` : `${minutes}m ${seconds}s`;
}
