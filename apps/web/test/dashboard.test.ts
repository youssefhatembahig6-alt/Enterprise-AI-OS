import { available, initialBoard, reportKey, sectionsFor, type Catalog, type Section } from "../src/dashboard/boards.js";
import { salesArabic } from "../src/salesLocale.js";
// The Sales overview page: formatting, chart geometry, filters and the scoped chat question.
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { ApiError } from "../src/api.js";
import {
  areaPath, askedFilters, axisLabel, axisTicks, barWidth, changeView, type Coverage, dashboard, dateTicks, exact, filterQuery, headline,
  lineRuns, metricText, nearest, nextSort, problemOf, rangeProblem, rangeText, readView, shortPeriod, shownFilters,
  viewRequest, viewText, type DashboardView, type Scope,
} from "../src/dashboard.js";
import { startReport } from "../src/reports.js";
import { changeViewChat, dropViewChat, moveViewChat, openViewChat, restoreViewChat } from "../src/viewChats.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

const june = { start: "2026-06-01", end: "2026-06-30", label: "June 2026" };
const may = { start: "2026-05-01", end: "2026-05-31", label: "May 2026" };
const view: DashboardView = { period: june, comparison: may, region: { value: "EUROPE", label: "Europe" }, currency: "USD", source: "Company sales dataset" };
const none = { percent: null, previous: null, difference: null, reason: null };

test("amounts are formatted from their text, never through a rounded number", () => {
  assert.equal(exact("10107731.00"), "10,107,731");
  assert.equal(exact("90071992547409931.27"), "90,071,992,547,409,931.27");
  assert.equal(exact("-1234.50"), "-1,234.50");
  assert.equal(headline("29284796.00"), "29.3M");
  assert.equal(headline("289948.48"), "289,948");
  assert.deepEqual([0, 500_000, 1_500_000].map(axisLabel), ["0", "500k", "1.5M"]);
  const metric = { key: "net_sales", label: "Net sales", kind: "money", note: null, change: none } as const;
  assert.deepEqual(metricText({ ...metric, value: "29284796.00" }, "USD"), { short: "USD 29.3M", full: "USD 29,284,796" });
  assert.equal(metricText({ ...metric, value: null }, "USD").short, "—");
});

test("a change shows its percentage, or the reason there is none", () => {
  assert.deepEqual(changeView({ ...none, percent: "9.1" }, "May"), { tone: "up", text: "9.1%", full: "Up 9.1% vs May" });
  assert.equal(changeView({ ...none, percent: "-11.0" }, "June").text, "11.0%");
  assert.equal(changeView({ ...none, percent: "2200.0" }, null).text, "2,200.0%");
  assert.equal(changeView({ ...none, percent: "0.0" }, "May").tone, "flat");
  assert.deepEqual(changeView({ ...none, reason: "No sales in May 2026" }, "May").text, "No sales in May 2026");
});

test("dates are calendar days in any time zone", () => {
  assert.equal(rangeText("2026-06-01", "2026-06-30"), "Jun 1 – 30, 2026");
  assert.equal(rangeText("2026-05-28", "2026-06-03"), "May 28 – Jun 3, 2026");
  assert.equal(rangeText("2025-12-20", "2026-01-04"), "Dec 20, 2025 – Jan 4, 2026");
  assert.equal(shortPeriod(may, june), "May");
  assert.equal(shortPeriod({ start: "2025-12-01", end: "2025-12-31", label: "December 2025" }, june), "December 2025");
  assert.equal(shortPeriod({ start: "2026-05-02", end: "2026-05-31", label: "May 2–31, 2026" }, june), "May 2–31, 2026");
});

test("a custom range stays inside the covered days", () => {
  const coverage: Coverage = { first: "2024-07-01", last: "2026-06-30", message: "" };
  assert.equal(rangeProblem("2026-06-01", "2026-06-30", coverage), null);
  assert.match(rangeProblem("2026-06-30", "2026-06-01", coverage) ?? "", /first day/);
  assert.match(rangeProblem("2026-06-01", "2026-07-01", coverage) ?? "", /between Jul 1, 2024 and Jun 30, 2026/);
  assert.match(rangeProblem("2024-07-01", "2026-06-30", coverage) ?? "", /366/);
});

test("a missing day breaks the line; a recorded zero does not", () => {
  const box = { left: 0, right: 30, top: 0, bottom: 100 };
  const runs = lineRuns(["50", "0.00", null, "100"], 100, box);
  assert.deepEqual(runs, [[{ x: 0, y: 50 }, { x: 10, y: 100 }], [{ x: 30, y: 0 }]]);
  assert.equal(areaPath(runs[1] ?? [], 100), "");
  assert.equal(nearest(16, 4, box), 2);
  assert.equal(nearest(-50, 4, box), 0);
  assert.deepEqual(axisTicks(2_500_000), [0, 1_000_000, 2_000_000, 3_000_000]);
  assert.deepEqual(axisTicks(0), [0, 1]);
  assert.deepEqual(dateTicks(30, 4), [0, 10, 19, 29]);
  assert.equal(barWidth("25", ["100", "25"]), 25);
  assert.equal(barWidth("0", ["0"]), 0);
});

test("a heading press turns the order round, or starts at its natural end", () => {
  assert.deepEqual(nextSort({ sort: "net_sales", order: "desc" }, "net_sales"), { sort: "net_sales", order: "asc" });
  assert.deepEqual(nextSort({ sort: "net_sales", order: "desc" }, "product"), { sort: "product", order: "asc" });
  assert.deepEqual(nextSort({ sort: "product", order: "asc" }, "units"), { sort: "units", order: "desc" });
});

test("details, evidence and export ask for the view on screen", async () => {
  const scope: Scope = { period: june, partial: false, asked: null, comparison: may, comparison_reason: null, currency: "USD", region: view.region, statuses: [] };
  assert.equal(filterQuery({}), "");
  assert.equal(filterQuery(shownFilters(scope), { page: 2 }), "?start=2026-06-01&end=2026-06-30&currency=USD&region=EUROPE&page=2");
  // Dialogs and the export read exactly the days on screen; the export says they are partial.
  const wide = { start: "2026-06-15", end: "2026-07-15", label: "15 June - 15 July 2026" };
  const part = { ...scope, region: null, partial: true, asked: wide, period: { ...june, start: "2026-06-15" } };
  assert.deepEqual(shownFilters(part), { start: "2026-06-15", end: "2026-06-30", currency: "USD" });
  assert.deepEqual(askedFilters(part), { start: "2026-06-15", end: "2026-07-15", currency: "USD" });
  assert.deepEqual(askedFilters(scope), shownFilters(scope));
  const asked: string[] = [];
  globalThis.fetch = (async (url: RequestInfo | URL) => {
    asked.push(String(url));
    return new Response("x", { headers: { "Content-Disposition": 'attachment; filename="sales.csv"' } });
  }) as typeof fetch;
  assert.equal((await dashboard.exportCsv("t", shownFilters(scope))).filename, "sales.csv");
  assert.match(asked[0] ?? "", /\/dashboard\/sales\/export\.csv\?start=2026-06-01&end=2026-06-30&currency=USD&region=EUROPE$/);
  await dashboard.exportCsv("t", shownFilters(part), part.partial);
  assert.match(asked[1] ?? "", /\?start=2026-06-15&end=2026-06-30&currency=USD&partial=true$/);
});

test("each refusal is its own state", () => {
  const error = (status: number, code = "x") => new ApiError(status, { code, message: "m", request_id: null });
  assert.equal(problemOf(error(403, "dashboard_restricted")).kind, "restricted");
  assert.equal(problemOf(error(403, "capability_disabled")).kind, "off");
  assert.equal(problemOf(error(422)).kind, "filter");
  assert.equal(problemOf(error(401)).kind, "session");
  assert.equal(problemOf(error(503)).kind, "unavailable");
  assert.equal(problemOf(new TypeError("network")).kind, "unavailable");
});

test("a dashboard question sends the filters only, and an ordinary one sends none", async () => {
  const bodies: Record<string, unknown>[] = [];
  globalThis.fetch = (async (_url: RequestInfo | URL, init?: RequestInit) => {
    bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
    return new Response("", { headers: { "Content-Type": "text/event-stream" } });
  }) as typeof fetch;
  const send = (v: DashboardView | null) =>
    startReport("t", "Why?", "r1", () => undefined, new AbortController().signal, "auto", null, undefined, null, "company", null, v && viewRequest(v));
  await send(view);
  await send({ ...view, region: null, comparison: null });
  await send(null);
  assert.deepEqual(bodies[0]?.dashboard, { start: "2026-06-01", end: "2026-06-30", currency: "USD", compare: true, region: "EUROPE" });
  assert.deepEqual(bodies[1]?.dashboard, { start: "2026-06-01", end: "2026-06-30", currency: "USD", compare: false });
  assert.equal("dashboard" in (bodies[2] ?? {}), false);
});

test("a saved view is read back, and an unknown shape is ignored", () => {
  assert.deepEqual(readView(JSON.parse(JSON.stringify(view))), view);
  assert.equal(viewText(view), "June 2026 · vs May 2026 · Europe · USD");
  assert.equal(readView({ period: "June", currency: "USD" }), null);
  assert.equal(readView(null), null);
});

test("a dashboard chat keeps its own draft and view, and neither reaches another chat", () => {
  let chats = openViewChat({}, "new-1", view, "Why did Europe grow?");
  assert.equal(changeViewChat(chats, "ordinary", { draft: "x" }), null);
  chats = changeViewChat(chats, "new-1", { draft: "edited" }) ?? chats;
  chats = moveViewChat(chats, "new-1", "saved-id");
  assert.equal(chats["new-1"], undefined);
  assert.equal(chats["saved-id"]?.draft, "edited");
  chats = changeViewChat(chats, "saved-id", { view: null }) ?? chats;
  assert.equal(chats["saved-id"]?.view, null);
  assert.deepEqual(dropViewChat(chats, "saved-id"), {});
});

test("a reopened dashboard chat goes on inside its view, unless the view was removed", () => {
  assert.deepEqual(restoreViewChat({}, "a", view)["a"]?.view, view);
  const removed = changeViewChat(openViewChat({}, "a", view), "a", { view: null }) ?? {};
  assert.equal(restoreViewChat(removed, "a", view), removed);
  assert.deepEqual(restoreViewChat({}, "a", null), {});
});

test("Arabic labels preserve the checked amounts and provider identities", () => {
  assert.equal(salesArabic("Google Drive"), "Google Drive");
  assert.equal(salesArabic("Search connectors"), "البحث في الموصلات");
  assert.equal(salesArabic("June 2026"), "يونيو 2026");
  assert.equal(salesArabic("Europe had the largest increase"), "سجّلت أوروبا أكبر ارتفاع");
  const text = salesArabic("Europe net sales rose by USD 401 against May 2026. Net sales across all regions rose by USD 305.");
  assert.match(text, /ارتفع.*USD 401.*مايو 2026.*USD 305/);
});

test("only granted dashboards are selectable, including targets without sales actuals", () => {
  const empty: Catalog = { sections: [], sales: false, fetched_at: "" };
  assert.equal(initialBoard(empty, "finance"), undefined);
  const section: Catalog["sections"][number] = { board: "sales", title: "Regional targets", period: "2025-Q4", note: "", currency: "USD",
    metrics: {}, columns: [], rows: [], chart: [], sources: [] };
  const data: Catalog = { ...empty, sections: [section, { ...section, period: "2026-Q1" }, { ...section, board: "hr" }] };
  assert.deepEqual(available(data), ["sales", "hr"]);
  assert.equal(initialBoard(data, "hr", "finance"), "hr");
  assert.equal(initialBoard(data, "hr", "sales"), "sales");
  assert.equal(sectionsFor(data, "sales")[0]?.period, "2026-Q1");
});

test("new department boards, administration and published summaries", () => {
  const section = (board: Section["board"], title: string, extra: Partial<Section> = {}): Section =>
    ({ board, title, period: "Current", note: "", currency: null, metrics: {}, columns: [], rows: [], chart: [], sources: [], ...extra });
  const data: Catalog = { sales: false, fetched_at: "", sections: [
    section("support", "Account coverage"), section("administration", "Account status"),
    section("sales", "Regional targets", { period: "2025-Q3" }), section("sales", "Monthly sales", { published_at: "2026-12-21T00:00:00Z" }),
  ] };
  assert.deepEqual(available(data), ["sales", "support", "administration"]);
  assert.equal(initialBoard(data, "customer-support"), "support");
  assert.equal(initialBoard(data, "legal"), "sales");
  assert.equal(sectionsFor(data, "sales")[0]?.title, "Monthly sales");
});

test("direct, live shared and dated reports in the same period remain selectable", () => {
  const base: Section = { board: "hr", title: "Workforce", period: "2026-06-30", currency: null,
    note: "", metrics: {}, columns: [], rows: [], chart: [], sources: [] };
  const options = [base, { ...base, shared_live: true }, { ...base, published_at: "2026-12-20T00:00:00Z" }];
  for (const item of options) {
    assert.equal(options.find(s => reportKey(s) === reportKey(item)), item);
  }
});
