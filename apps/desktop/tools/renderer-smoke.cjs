// Exercise the production React bundle against local fixtures. No live provider or account.
const { app, BrowserWindow, net, protocol } = require("electron");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { setTimeout: sleep } = require("node:timers/promises");

const dist = path.resolve(__dirname, "../../web/dist");
const origin = "https://renderer.test";

// Runs before the bundle, in the renderer. Only the desktop scenario gets the bridge.
function fixtures() {
  window.localStorage.setItem("niletech.sales.language", "en");
  const mode = location.search.slice(1);
  const ticket = "abcdefghijklmnopqrstuv";
  const url = "https://accounts.google.com/o/oauth2/v2/auth";
  window.polls = 0;
  let connected = true;
  // What Google's return leaves for the sign-in form, which reads it when it appears.
  window.returnFromGoogle = () => {
    window.sessionStorage.setItem("niletech.signin.proof", "binding");
    history.replaceState(null, "", "#google=" + ticket);
  };
  if (mode === "web" || mode === "files") window.returnFromGoogle();
  if (mode === "files") window.account = "administrator";
  if (mode === "desktop") {
    window.eaiosDesktop = {
      setSession: async () => {},
      openGoogleConsent: async (target) => target === url && !document.querySelector(".gcards"),
    };
  }
  // With shortLimit, the 20-second limit of a dashboard refresh passes at once.
  const later = window.setTimeout.bind(window);
  window.setTimeout = (run, ms, ...args) => later(run, window.shortLimit && ms === 20_000 ? 200 : ms, ...args);
  window.fetch = async (input, init) => {
    const endpoint = new URL(input, location.href).pathname;
    const body = JSON.parse(init?.body || "{}");
    const ok = (value) => Response.json(value);
    const offline = () => Response.json({ detail: "Unavailable" }, { status: 503 });
    if (endpoint === "/health") return ok({ status: "ok" });
    if (endpoint === "/ready") {
      return mode === "bad" ? offline() : ok({ status: "ready", checks: { db: "ok" }, model_inference: "fake" });
    }
    if (endpoint.endsWith("/auth/google/start") && body.desktop) return ok({ proof: "binding", url });
    if (endpoint.endsWith("/auth/google/finish") && body.ticket === ticket && body.proof === "binding") {
      return ok({ access_token: window.account || "test" });
    }
    if (mode === "files") {
      // Two accounts. Every answer to the Files list waits until the test releases it.
      const token = (new Headers(init?.headers).get("Authorization") || "").replace("Bearer ", "");
      if (endpoint.endsWith("/documents")) {
        return new Promise((resolve) => {
          (window.lists ||= []).push({ token, answer: (files, status = 200) => resolve(
            status === 200 ? ok(files) : Response.json({ error: { code: "x", message: "No.", request_id: null } }, { status })) });
        });
      }
      if (endpoint.endsWith("/me")) return ok({
        user_id: token, email: token + "@example.invalid", display_name: token,
        tenant: { id: "1", slug: "local", name: "Test" }, roles: [], groups: [], capabilities: [],
        attributes: {}, session_expires_at: new Date(Date.now() + 3600000).toISOString(),
      });
      if (endpoint.endsWith("/auth/logout")) return new Response(null, { status: 204 });
      return offline();
    }
    if (new Headers(init?.headers).get("Authorization") !== "Bearer test") return offline();
    if (endpoint.endsWith("/dashboard/views")) {
      if (window.stalled === "body") return new Response(new ReadableStream({
        start: (body) => init.signal.addEventListener("abort", () => body.error(new DOMException("Aborted", "AbortError"))),
      }));
      if (window.stalled) return new Promise((_, reject) => {
        init.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
      });
      const amount = window.updatedAmount || "123.00";
      return ok({ sales: true, fetched_at: new Date().toISOString(), sections: [{
        board: "finance", title: "Invoice status", period: "2026-06-30", currency: "USD",
        metrics: { Outstanding: amount }, note: "Fulfilled orders only.", chart: [2, 1],
        columns: ["Status", "Invoices", "Amount"], rows: [["Open", "3", amount]], sources: ["Test ledger"],
      }] });
    }
    if (endpoint.endsWith("/dashboard/sales")) {
      const period = { start: "2026-06-08", end: "2026-06-14", label: "June 8–14, 2026" };
      const region = { value: "EUROPE", label: "Europe" };
      return ok({
        status: "ready", tenant: "Test", fetched_at: new Date().toISOString(),
        options: { regions: [region], currencies: ["USD"], months: [] },
        scope: { period, region, currency: "USD", comparison: null }, notices: [],
        metrics: [{ key: "orders", label: "Fulfilled orders", kind: "count", value: "17", change: { percent: null } }],
      });
    }
    if (endpoint.endsWith("/me")) return ok({
      user_id: "1", email: "test@example.invalid", display_name: "Test",
      tenant: { id: "1", slug: "local", name: "Test" }, roles: [], groups: [], capabilities: [],
      attributes: {}, session_expires_at: new Date(Date.now() + 3600000).toISOString(),
    });
    if (endpoint.endsWith("/google/start")) return ok({ authorization_url: url });
    if (endpoint.endsWith("/google/disconnect") && body.service === "all") {
      connected = false;
      return ok({ revocation_status: "failed" });
    }
    if (endpoint.endsWith("/google/status")) {
      if (++window.polls <= 2 && mode === "web") return offline();
      return ok({
        available: true, can_manage: true,
        sheets: { state: "disconnected", connector_enabled: true, can_manage: true },
        calendar: { state: "disconnected", connector_enabled: true, can_manage: true },
        drive: { state: "disconnected", connector_enabled: true },
        gmail: { state: connected ? "connected" : "disconnected", connector_enabled: true },
      });
    }
    return offline();
  };
}

/** BUG-005: the Files page never says that there are no files before the server did, and
 * never shows one account's files to the next one. */
async function filesPage(win, { evaluate, expectText, click }) {
  const none = "No documents you can see yet";
  const page = () => evaluate('document.querySelector(".other-view:not([hidden])").innerText');
  const rows = () => evaluate('document.querySelectorAll("table.docs tbody tr").length');
  const file = (title, extra = {}) => ({
    document_id: title, title, department: "finance", classification: "internal", permission_state: "verified",
    current_version: 1, searchable: true, status: "ready", error: null, can_administer: false, can_read: true, ...extra,
  });
  const sent = () => evaluate("(window.lists || []).map((list) => list.token)");
  const answer = (index, files, status = 200) =>
    evaluate(`window.lists[${index}].answer(${JSON.stringify(files)}, ${status})`);
  const answerLast = async (files, status) => answer((await sent()).length - 1, files, status);
  const openFiles = async (account) => {
    for (let tries = 0; !(await sent()).includes(account); tries++) {
      assert.ok(tries < 50, "no list was requested for " + account);
      await sleep(100);
    }
    await evaluate('document.querySelector(".nav button[title=Files]").click()');
    await expectText("Loading files…");
    assert.ok(!(await page()).includes(none), "loading is not an empty list");
    assert.equal(await rows(), 0);
  };

  await win.loadURL(origin + "/?files");
  await openFiles("administrator");
  // More records than the audited page had, one with an Arabic title, one in processing.
  const many = Array.from({ length: 440 }, (_, i) => file("File " + i));
  await answerLast([...many, file("سياسة الإجازات", { can_administer: true, can_read: false }), file("Draft", { status: "indexing" })]);
  await expectText("سياسة الإجازات");
  assert.equal(await rows(), 442);
  assert.ok(!(await page()).includes("Loading files…"));

  await click("Refresh");
  await expectText("Refreshing…");
  assert.equal(await rows(), 442, "a refresh keeps the list on screen");
  await answerLast([file("Kept")]);
  await expectText("Kept");
  assert.equal(await rows(), 1, "files that were deleted or revoked are gone");

  await click("Refresh");
  await answerLast(null, 503);
  await expectText("It may be out of date");
  assert.equal(await rows(), 1);
  await click("Try again");
  await answerLast([]);
  await expectText(none);

  // The administrator signs out with a request on its way, and an employee signs in.
  await click("Refresh");
  const late = (await sent()).length - 1;
  await evaluate('window.account = "employee"; window.returnFromGoogle(); document.querySelector(".nav button[title=Settings]").click()');
  await click("Sign out");
  await openFiles("employee");
  await answer(late, [file("Board minutes")]);
  await sleep(300);
  assert.ok((await page()).includes("Loading files…"), "the administrator's late answer is ignored");
  assert.ok(!(await evaluate("document.body.innerText")).includes("Board minutes"));
  await answerLast(null, 503);
  await expectText("Could not load your files.");
  assert.ok(!(await page()).includes(none), "a failure is not an empty list");
  await click("Try again");
  await answerLast([file("Handbook")]);
  await expectText("Handbook");
  assert.equal(await rows(), 1);
  assert.deepEqual([...new Set(await sent())], ["administrator", "employee"]);
  console.log("Files page: loading, refresh, failure, empty and account switch passed.");
}

async function run() {
  const html = readFileSync(path.join(dist, "index.html"), "utf8")
    .replace("<head>", "<head><script>(" + fixtures.toString() + ")()</script>");
  protocol.handle("https", ({ url }) => {
    const target = new URL(url);
    if (target.origin !== origin) return Response.error();
    if (target.pathname === "/") return new Response(html, { headers: { "Content-Type": "text/html" } });
    if (!/^\/assets\/[\w.-]+$/.test(target.pathname)) return Response.error();
    return net.fetch(pathToFileURL(path.join(dist, target.pathname)).href);
  });
  const win = new BrowserWindow({ show: false, width: 375, height: 700, webPreferences: { backgroundThrottling: false } });
  const evaluate = (js) => win.webContents.executeJavaScript(js).catch((error) => {
    throw new Error("Renderer check failed: " + js, { cause: error });
  });
  const click = (text) => evaluate(
    '[...document.querySelectorAll("button")].find(b => b.innerText.trim() === ' + JSON.stringify(text) + ').click()',
  );
  async function expectText(text, timeout = 5000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      if ((await evaluate("document.body.innerText")).includes(text)) return;
      await sleep(100);
    }
    throw Error("Missing renderer text: " + text + "\n" + await evaluate("document.body.innerText"));
  }

  await win.loadURL(origin + "/?bad");
  await expectText("API unreachable");
  // React can render the readiness alert before Chromium finishes decoding the image.
  await evaluate("document.querySelector('.google-signin-logo').decode()");
  await evaluate("document.fonts.ready.then(() => true)");
  assert.ok(await evaluate("document.body.scrollWidth <= innerWidth"));
  console.log("Malformed readiness response preserved sign-in and logo.");

  await win.loadURL(origin + "/?web");
  await expectText("Retry now");
  await expectText("1 of 4 connected", 15000);
  assert.equal(await evaluate("window.polls"), 3);
  assert.ok(await evaluate("!location.hash && !window.sessionStorage.getItem('niletech.signin.proof')"));
  await evaluate('document.querySelector(".nav button[title=Dashboard]").click()');
  await expectText("Fulfilled orders");
  await click("Finance");
  await expectText("Invoice status");
  await expectText("Outstanding");
  await evaluate('document.querySelector(".board-page .dash-bars button").click()');
  await expectText("Invoices");
  // A hidden test window returns to the foreground with a changed invoice total.
  await evaluate(`
    window.updatedAmount = "456.00";
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    document.dispatchEvent(new Event("visibilitychange"));
  `);
  await expectText("456");
  assert.equal(await evaluate('document.querySelector(".board-page .dash-kpis .v").title'), "456");
  // A refresh that never answers must not leave the earlier figures on screen.
  for (const part of ["headers", "body"]) {
    await evaluate(`window.stalled = "${part}"; window.shortLimit = true; document.dispatchEvent(new Event("visibilitychange"))`);
    await expectText("Could not load dashboards");
    assert.ok(!(await evaluate("document.body.innerText")).includes("456"));
    await evaluate('window.stalled = window.shortLimit = false; document.dispatchEvent(new Event("visibilitychange"))');
    await expectText("Invoice status");
  }
  await evaluate("delete document.hidden");
  await click("العربية");
  await expectText("حالة الفواتير");
  await click("المبيعات");
  await expectText("الطلبات المنفذة");
  assert.equal(await evaluate('document.querySelector(".eaios-dash").dir'), "rtl");
  await expectText("أوروبا");
  assert.equal(await evaluate('document.querySelector(".dash-kpis .v").innerText.trim()'), "17");
  await evaluate('document.querySelector(".dash-ask .connector-plus").click()');
  await expectText("إدارة الموصلات");
  await evaluate(`
    const search = document.querySelector(".connector-pop input");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(search, "المبيعات");
    search.dispatchEvent(new Event("input", { bubbles: true }));
  `);
  await expectText("بيانات مبيعات الشركة");
  assert.equal(await evaluate('document.querySelector(".connector-pop [role=radio]").getAttribute("aria-checked")'), "true");
  await evaluate('document.querySelector(".connector-pop input").dispatchEvent(new KeyboardEvent("keydown", {key:"Escape", bubbles:true}))');
  await click("English");
  await expectText("Fulfilled orders");
  await evaluate('document.querySelector(".nav button[title=Ask]").click()');
  await expectText("1 of 4 connected");
  await evaluate('document.querySelector(".connector-plus").click()');
  await expectText("Manage connectors");
  // The menu chooses sources for the next question; it never connects an account.
  const choices = () => evaluate(`[...document.querySelectorAll('.connector-pop [role="radio"], .connector-pop [role="switch"]')]
    .map(row => [row.innerText.trim(), row.getAttribute("aria-checked")])`);
  assert.deepEqual(await choices(), [["Company data", "true"]]);
  assert.ok(await evaluate(`document.querySelector('.connector-pop [aria-label="Connect Google Drive"]') !== null`));
  const switches = () => evaluate(`[...document.querySelectorAll('.connector-row [role="switch"]')]
    .map(button => [button.getAttribute("aria-label"), button.getAttribute("aria-checked")])`);
  const expected = [["Google Drive", "false"], ["Gmail", "true"], ["Google Sheets", "false"], ["Google Calendar", "false"]];
  await click("Manage connectors");
  await expectText("Workspace sources");
  assert.deepEqual(await switches(), expected);
  await evaluate('document.querySelector(".nav button[title=Ask]").click()');
  await expectText("✓ Connected");
  await click("✓ Connected");
  await expectText("Disconnect Google entirely…");
  await click("Disconnect Google entirely…");
  await expectText("Yes, disconnect Google");
  await click("Yes, disconnect Google");
  await expectText("Google revocation failed");
  console.log("Web callback, automatic retry and failed revocation passed.");

  await win.loadURL(origin + "/?desktop");
  await expectText("API ready");
  await click("Continue with Google");
  await expectText("One-time code");
  await evaluate(`
    const field = document.querySelector("#handoff");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(field, "abcdefghijklmnopqrstuv");
    field.dispatchEvent(new Event("input", { bubbles: true }));
  `);
  await click("Finish sign-in");
  await expectText("1 of 4 connected");
  await click("Connect");
  await expectText("Could not open your browser");
  console.log("Desktop handoff and refused browser launch passed.");
  await filesPage(win, { evaluate, expectText, click });
  win.destroy();
}

app.whenReady().then(run).then(() => app.exit(0), (err) => {
  console.error(err);
  app.exit(1);
});
