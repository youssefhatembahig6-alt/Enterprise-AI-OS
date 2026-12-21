/**
 * Sales dashboard (docs/contracts/dashboard.md): the typed client and the pure helpers of
 * the Sales overview page, so node:test covers them.
 *
 * The server reads every figure under the caller's current permissions and sends exact
 * decimal strings. This module only formats and draws them: it never adds, averages or
 * compares amounts. A browser number is used for lengths on screen, never for a figure.
 */

import { API_BASE_URL, ApiError, FETCH_CREDENTIALS, request, type ApiErrorBody } from "./api.js";
import { bearer } from "./sessionToken.js";

export interface Period {
  start: string;
  end: string;
  label: string;
}
export interface Region {
  value: string;
  label: string;
}
export interface Scope {
  period: Period;
  partial: boolean;
  asked: Period | null;
  comparison: Period | null;
  comparison_reason: string | null;
  currency: string;
  region: Region | null;
  statuses: string[];
}
export interface Change {
  percent: string | null;
  previous: string | null;
  difference: string | null;
  reason: string | null;
}
export interface Metric {
  key: "net_sales" | "orders" | "average_order" | "active_customers" | "known_customers" | "tax";
  label: string;
  kind: "money" | "count";
  value: string | null;
  note: string | null;
  change: Change;
}
export interface Point {
  label: string;
  start: string | null;
  end: string | null;
  value: string | null;
  orders: number | null;
  previous_start: string | null;
  previous_end: string | null;
  previous: string | null;
}
export interface Series {
  grain: "day" | "week";
  title: string;
  points: Point[];
}
export interface Part {
  key: string;
  label: string;
  value: string;
  orders: number;
  share: string | null;
  filter: string | null;
}
export interface Breakdown {
  kind: "region" | "week" | "month";
  title: string;
  items: Part[];
  note: string | null;
}
export interface Product {
  product: string;
  skus: string[];
  units: number;
  orders: number;
  net_sales: string;
  change: Change;
}
export interface Day {
  day: string;
  label: string;
  orders: number;
  net_sales: string;
  average: string | null;
}
export type TableKind = "products" | "days";
export interface TopTable {
  kind: TableKind;
  title: string;
  reason: string | null;
  products: Product[];
  days: Day[];
  total: number;
}
export interface Insight {
  label: "Data insight";
  headline: string;
  text: string;
  figures: { label: string; value: string }[];
  method: string;
  question: string;
}
export interface Coverage {
  first: string;
  last: string;
  message: string;
}
export interface Source {
  name: string;
  basis: string;
  uploads: string[];
}
export interface SalesDashboard {
  status: "ready" | "empty" | "period_unavailable" | "region_unavailable" | "no_data";
  message: string | null;
  tenant: string;
  fetched_at: string;
  coverage: Coverage | null;
  source: Source | null;
  options: { currencies: string[]; regions: Region[]; regions_reason: string | null; months: Period[] };
  scope: Scope | null;
  notices: string[];
  metrics: Metric[];
  series: Series | null;
  breakdown: Breakdown | null;
  table: TopTable | null;
  insight: Insight | null;
}
export interface Details {
  scope: Scope;
  kind: TableKind;
  sort: string;
  order: "asc" | "desc";
  page: number;
  page_size: number;
  total: number;
  products: Product[];
  days: Day[];
}
export interface Evidence {
  scope: Scope;
  coverage: Coverage;
  source: Source;
  fetched_at: string;
  dataset_fingerprint: string;
  policy_epoch: number;
  definitions: string[];
  figures: Metric[];
  insight: Insight | null;
  checks: { name: string; passed: boolean; detail: string }[];
  queries: { name: string; sql: string; parameters: Record<string, unknown>; row_count: number; executed_at: string }[];
}

/** What the employee chose. Empty: the server's default period, all regions. */
export interface Filters {
  start?: string;
  end?: string;
  region?: string;
  currency?: string;
}

export function filterQuery(filters: Filters, extra: Record<string, string | number> = {}): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries({ ...filters, ...extra })) if (v !== undefined && v !== "") q.set(k, String(v));
  const text = q.toString();
  return text ? `?${text}` : "";
}

/** The filters of the view on screen, so details, evidence and export show the same one. */
export function shownFilters(scope: Scope): Filters {
  return {
    start: scope.period.start,
    end: scope.period.end,
    currency: scope.currency,
    ...(scope.region ? { region: scope.region.value } : {}),
  };
}

/** The same filters with the period as it was asked for, so the server marks a partly
 * covered one partial again when one other filter changes. */
export function askedFilters(scope: Scope): Filters {
  const { start, end } = scope.asked ?? scope.period;
  return { ...shownFilters(scope), start, end };
}

const PATH = "/api/v1/dashboard/sales";

export const dashboard = {
  overview: (token: string, filters: Filters, signal?: AbortSignal) =>
    request<SalesDashboard>(PATH + filterQuery(filters), { signal }, token),
  details: (
    token: string,
    filters: Filters,
    list: { kind: TableKind; sort: string; order: "asc" | "desc"; page: number },
    signal?: AbortSignal,
  ) => request<Details>(`${PATH}/details${filterQuery(filters, list)}`, { signal }, token),
  evidence: (token: string, filters: Filters, signal?: AbortSignal) =>
    request<Evidence>(`${PATH}/evidence${filterQuery(filters)}`, { signal }, token),
  /** The current view as CSV, written and access-checked by the server. */
  exportCsv: async (token: string, filters: Filters, partial = false): Promise<{ blob: Blob; filename: string }> => {
    const response = await fetch(`${API_BASE_URL}${PATH}/export.csv${filterQuery(filters, partial ? { partial: "true" } : {})}`, {
      headers: { Authorization: bearer(token) },
      credentials: FETCH_CREDENTIALS,
      cache: "no-store",
    });
    if (!response.ok) {
      const body = (await response.json().catch(() => null)) as { error?: ApiErrorBody } | null;
      throw new ApiError(
        response.status,
        body?.error ?? { code: "http_error", message: `Request failed (${response.status})`, request_id: null },
      );
    }
    const named = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "");
    return { blob: await response.blob(), filename: named?.[1] ?? "sales-overview.csv" };
  },
};

// -- what an error means here ------------------------------------------------------------

export type Problem = { kind: "restricted" | "off" | "filter" | "unavailable" | "session"; message: string };

export function problemOf(err: unknown): Problem {
  if (err instanceof ApiError) {
    if (err.status === 401) return { kind: "session", message: "Your session has ended. Sign in again." };
    if (err.code === "capability_disabled") return { kind: "off", message: err.message };
    if (err.status === 403) return { kind: "restricted", message: err.message };
    if (err.status === 422) return { kind: "filter", message: err.message };
    return { kind: "unavailable", message: err.message };
  }
  return { kind: "unavailable", message: "Could not reach the API." };
}

// -- the dashboard view a chat question is limited to ------------------------------------

/** Shown as chips beside the question and on its answer; only the filters are sent. */
export interface DashboardView {
  period: Period;
  comparison: Period | null;
  region: Region | null;
  currency: string;
  source: string;
}

export interface DashboardRequest {
  start: string;
  end: string;
  currency: string;
  compare: boolean;
  region?: string;
}

export function viewOf(d: SalesDashboard): DashboardView | null {
  if (!d.scope) return null;
  const { period, comparison, region, currency } = d.scope;
  return { period, comparison, region, currency, source: d.source?.name ?? "Company sales dataset" };
}

/** Filters only. The server reads every figure again, so no amount is ever sent. */
export function viewRequest(v: DashboardView): DashboardRequest {
  return {
    start: v.period.start,
    end: v.period.end,
    currency: v.currency,
    compare: v.comparison !== null,
    ...(v.region ? { region: v.region.value } : {}),
  };
}

/** The view saved with a run (its first event), or null when the shape is not known. */
export function readView(data: unknown): DashboardView | null {
  if (!data || typeof data !== "object") return null;
  const d = data as Record<string, unknown>;
  const period = (p: unknown): Period | null => {
    const x = p as Partial<Period> | null;
    return x && typeof x.start === "string" && typeof x.end === "string" && typeof x.label === "string"
      ? { start: x.start, end: x.end, label: x.label }
      : null;
  };
  const p = period(d.period);
  if (!p || typeof d.currency !== "string") return null;
  const r = d.region as Partial<Region> | null | undefined;
  return {
    period: p,
    comparison: period(d.comparison),
    region: r && typeof r.value === "string" && typeof r.label === "string" ? { value: r.value, label: r.label } : null,
    currency: d.currency,
    source: typeof d.source === "string" ? d.source : "Company sales dataset",
  };
}

/** One line, e.g. "June 2026 · vs May 2026 · Europe · USD". */
export function viewText(v: DashboardView): string {
  return [
    v.period.label,
    v.comparison ? `vs ${v.comparison.label}` : "no comparison",
    v.region?.label ?? "All regions",
    v.currency,
  ].join(" · ");
}

// -- formatting --------------------------------------------------------------------------

/** "10107731.00" → "10,107,731"; cents are kept unless they are zero. Works on the string. */
export function exact(value: string): string {
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!m) return value;
  const whole = (m[2] ?? "").replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const cents = m[3] && /[1-9]/.test(m[3]) ? `.${m[3]}` : "";
  return `${m[1]}${whole}${cents}`;
}

/** Thousands separators only: "2200.0" → "2,200.0". */
function grouped(value: string): string {
  const [whole = "", ...rest] = value.split(".");
  return [whole.replace(/\B(?=(\d{3})+(?!\d))/g, ","), ...rest].join(".");
}

const UNITS: [number, string][] = [
  [1e12, "T"],
  [1e9, "B"],
  [1e6, "M"],
];

/** A headline: "29.3M" from a million, otherwise the rounded whole amount. */
export function headline(value: string): string {
  const n = Number(value);
  for (const [size, unit] of UNITS) if (Math.abs(n) >= size) return `${(n / size).toFixed(1)}${unit}`;
  return exact(String(Math.round(n)));
}

/** An axis label: 0, 500k, 1.5M. */
export function axisLabel(n: number): string {
  const trim = (x: number) => String(Number(x.toFixed(2)));
  for (const [size, unit] of UNITS) if (n >= size) return `${trim(n / size)}${unit}`;
  return n >= 1000 ? `${trim(n / 1000)}k` : trim(n);
}

export function metricText(m: Metric, currency: string): { short: string; full: string } {
  if (m.value === null) return { short: "—", full: "Not available" };
  if (m.kind === "count") return { short: exact(m.value), full: exact(m.value) };
  return { short: `${currency} ${headline(m.value)}`, full: `${currency} ${exact(m.value)}` };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

// Dates are calendar days: read from the text, never through a time zone.
function parts(iso: string): { y: number; m: number; d: number } {
  const [y = 0, m = 1, d = 1] = iso.split("-").map(Number);
  return { y, m, d };
}

export function dayText(iso: string): string {
  const { y, m, d } = parts(iso);
  return `${MONTHS[m - 1]} ${d}, ${y}`;
}

/** "Jun 1 – 30, 2026", "May 28 – Jun 3, 2026", "Dec 20, 2025 – Jan 4, 2026". */
export function rangeText(start: string, end: string): string {
  const a = parts(start);
  const b = parts(end);
  if (start === end) return dayText(start);
  if (a.y !== b.y) return `${dayText(start)} – ${dayText(end)}`;
  if (a.m !== b.m) return `${MONTHS[a.m - 1]} ${a.d} – ${MONTHS[b.m - 1]} ${b.d}, ${b.y}`;
  return `${MONTHS[a.m - 1]} ${a.d} – ${b.d}, ${b.y}`;
}

export function isMonth(p: Period): boolean {
  const a = parts(p.start);
  const b = parts(p.end);
  return a.d === 1 && a.y === b.y && a.m === b.m && b.d === new Date(Date.UTC(a.y, a.m, 0)).getUTCDate();
}

/** A short name for a legend: "May" beside "June" of the same year, otherwise the label. */
export function shortPeriod(p: Period, beside: Period | null): string {
  const same = beside !== null && parts(beside.start).y === parts(p.start).y;
  return isMonth(p) && same ? (LONG[parts(p.start).m - 1] ?? p.label) : p.label;
}

export interface ChangeView {
  tone: "up" | "down" | "flat" | "none";
  text: string;
  /** The whole change in words, for a screen reader and the tooltip. */
  full: string;
}

/** A change from the comparison period. Without a valid percentage the reason is shown. */
export function changeView(c: Change, against: string | null): ChangeView {
  const vs = against ? ` vs ${against}` : "";
  if (c.percent === null) {
    const why = c.reason ?? "No comparison";
    return { tone: "none", text: why, full: why };
  }
  const size = c.percent.replace("-", "");
  if (Number(size) === 0) return { tone: "flat", text: "0.0%", full: `No change${vs}` };
  const up = !c.percent.startsWith("-");
  return { tone: up ? "up" : "down", text: `${grouped(size)}%`, full: `${up ? "Up" : "Down"} ${grouped(size)}%${vs}` };
}

// -- chart geometry ----------------------------------------------------------------------

/** Round steps from zero up to the top of the axis: at most five. */
export function axisTicks(max: number): number[] {
  if (!(max > 0)) return [0, 1];
  const rough = max / 4;
  const pow = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((s) => s * pow).find((s) => s >= rough) ?? 10 * pow;
  const ticks = [0];
  while ((ticks[ticks.length - 1] ?? 0) < max) ticks.push(ticks.length * step);
  return ticks;
}

/** Which points get a date under the axis: the first, the last and a few between. Pass the
 * number of points that have a date (a shorter month ends before the one it is compared with). */
export function dateTicks(count: number, room: number): number[] {
  if (count <= 1) return count === 1 ? [0] : [];
  const wanted = Math.max(2, Math.min(room, count));
  const out = Array.from({ length: wanted }, (_, i) => Math.round((i * (count - 1)) / (wanted - 1)));
  return [...new Set(out)];
}

export interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

/** The points of one line as runs: a missing day breaks the line and is never joined. */
export function lineRuns(
  values: (string | null)[],
  max: number,
  box: Box,
): { x: number; y: number }[][] {
  const runs: { x: number; y: number }[][] = [[]];
  values.forEach((v, i) => {
    if (v === null) {
      if (runs[runs.length - 1]?.length) runs.push([]);
      return;
    }
    runs[runs.length - 1]?.push({ x: pointX(i, values.length, box), y: box.bottom - (Number(v) / max) * (box.bottom - box.top) });
  });
  return runs.filter((r) => r.length > 0);
}

export function pointX(i: number, count: number, box: Box): number {
  return count <= 1 ? (box.left + box.right) / 2 : box.left + (i * (box.right - box.left)) / (count - 1);
}

/** The point nearest to a place on the chart. */
export function nearest(x: number, count: number, box: Box): number {
  if (count <= 1) return 0;
  const i = Math.round(((x - box.left) / (box.right - box.left)) * (count - 1));
  return Math.max(0, Math.min(count - 1, i));
}

const r1 = (n: number) => Math.round(n * 10) / 10;
export const linePath = (run: { x: number; y: number }[]) =>
  run.map((p, i) => `${i ? "L" : "M"}${r1(p.x)} ${r1(p.y)}`).join("");
export const areaPath = (run: { x: number; y: number }[], base: number) =>
  run.length < 2 ? "" : `${linePath(run)}L${r1(run[run.length - 1]?.x ?? 0)} ${base}L${r1(run[0]?.x ?? 0)} ${base}Z`;

/** The share of the widest bar, for its length only. */
export function barWidth(value: string, values: string[]): number {
  const max = Math.max(...values.map(Number), 0);
  return max > 0 ? Math.max(0, Math.min(100, (Number(value) / max) * 100)) : 0;
}

// -- tables ------------------------------------------------------------------------------

export const COLUMNS: Record<TableKind, { key: string; label: string; n?: boolean; sort: boolean }[]> = {
  products: [
    { key: "product", label: "Product", sort: true },
    { key: "units", label: "Units", n: true, sort: true },
    { key: "net_sales", label: "Net sales", n: true, sort: true },
    { key: "change", label: "Change", n: true, sort: true },
  ],
  days: [
    { key: "day", label: "Date", sort: true },
    { key: "orders", label: "Fulfilled orders", n: true, sort: true },
    { key: "net_sales", label: "Net sales", n: true, sort: true },
    { key: "average", label: "Average", n: true, sort: true },
  ],
};

/** Pressing a heading: the same one turns the order round; another starts at its natural end. */
export function nextSort(
  now: { sort: string; order: "asc" | "desc" },
  key: string,
): { sort: string; order: "asc" | "desc" } {
  if (now.sort === key) return { sort: key, order: now.order === "asc" ? "desc" : "asc" };
  return { sort: key, order: key === "product" || key === "day" ? "asc" : "desc" };
}

/** A custom range the server would accept, or the reason it would not. */
export function rangeProblem(start: string, end: string, coverage: Coverage | null): string | null {
  if (!start || !end) return "Choose both dates.";
  if (start > end) return "The first day must be before the last day.";
  if (coverage && (start < coverage.first || end > coverage.last))
    return `Choose days between ${dayText(coverage.first)} and ${dayText(coverage.last)}.`;
  const days = (Date.parse(`${end}T00:00:00Z`) - Date.parse(`${start}T00:00:00Z`)) / 86_400_000 + 1;
  return days > 366 ? "Choose at most 366 days." : null;
}
