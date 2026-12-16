// Dec 11 2026: scheduled tasks — chat suggestions, presets and run results.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  EVERY_DAY,
  MON,
  repeatOf,
  runResult,
  SUN,
  SUN_THU,
  suggestTask,
  WED,
} from "../src/scheduledTasks.js";

const TZ = "Africa/Cairo";

test("an everyday request to the manager fills the form", () => {
  const t = suggestTask("Every day at 9 send my manager yesterday's sales report", TZ);
  assert.ok(t);
  assert.equal(t.weekdays, EVERY_DAY);
  assert.equal(t.runTime, "09:00");
  assert.equal(t.toManager, true);
  assert.equal(t.question, "Yesterday's sales report");
  assert.equal(t.timezone, TZ);
  assert.equal(t.autoSend, false, "sending without review is always the employee's choice");
});

test("times, weekdays and working days are read", () => {
  assert.equal(suggestTask("daily at 5:30 pm email the sales figures for last week", TZ)?.runTime, "17:30");
  assert.equal(suggestTask("every Monday and Wednesday send the sales report for last week", TZ)?.weekdays, MON | WED);
  assert.equal(suggestTask("every working day send me yesterday's sales report", TZ)?.weekdays, SUN_THU);
  assert.equal(suggestTask("weekly send the team the sales report for last week", TZ)?.weekdays, SUN);
  assert.equal(suggestTask("every morning send the sales report", TZ)?.runTime, "08:00");
});

test("Arabic requests are read too", () => {
  const t = suggestTask("ابعت لمديري تقرير مبيعات امبارح كل يوم الساعة 10", TZ);
  assert.ok(t);
  assert.equal(t.weekdays, EVERY_DAY);
  assert.equal(t.runTime, "10:00");
  assert.equal(t.toManager, true);
});

test("the question leaves out who gets the email", () => {
  const q = (text: string) => suggestTask(text, TZ)?.question;
  assert.equal(q("Every Sunday at 9am send my manager NileTech's net fulfilled sales for Q3 2026"), "NileTech's net fulfilled sales for Q3 2026");
  assert.equal(q("every working day email me yesterday's sales"), "Yesterday's sales");
  assert.equal(q("daily at 8 send the sales for last week to my manager"), "The sales for last week");
  assert.equal(q("ابعت لمديري تقرير مبيعات امبارح كل يوم الساعة 10"), "تقرير مبيعات امبارح");
});

test("one-off questions are not suggestions", () => {
  assert.equal(suggestTask("What were net sales for Q1 2026?", TZ), null);
  assert.equal(suggestTask("Send my manager the sales report for March", TZ), null);
  assert.equal(suggestTask("How many days do I get every year?", TZ), null);
  assert.equal(suggestTask("", TZ), null);
});

test("weekday presets", () => {
  assert.equal(repeatOf(EVERY_DAY), "daily");
  assert.equal(repeatOf(SUN_THU), "workdays");
  assert.equal(repeatOf(MON), "weekly");
  assert.equal(repeatOf(MON | WED), "custom");
});

const occ = (status: string, extra: Record<string, unknown> = {}) => ({
  occurrence_id: "o",
  due_at: "2026-12-11T06:00:00Z",
  status,
  status_reason: null,
  run_id: null,
  action_id: null,
  ...extra,
});

test("run results read as plain words", () => {
  assert.deepEqual(runResult(occ("sent", { email_status: "delivered" })), { tone: "ok", text: "Sent" });
  assert.equal(runResult(occ("sent", { email_status: "queued" })).text, "Sending…");
  assert.equal(runResult(occ("review")).text, "Waiting for your review in Approvals");
  assert.match(
    runResult(occ("review", { status_reason: "auto_send_stopped:recipient_not_authorized" })).text,
    /^Not sent: the recipient is not allowed to see this report\./,
  );
  assert.equal(runResult(occ("blocked", { status_reason: "no_manager" })).text, "Stopped: no manager is recorded for you");
  assert.match(runResult(occ("failed", { status_reason: "run_denied:x" })).text, /could not produce a verified report/);
});

test("delivery days stay separate from the sales period", () => {
  const task = suggestTask("Every Monday send my manager Friday sales at 9", TZ);
  assert.equal(task?.weekdays, MON);
  assert.equal(task?.question, "Friday sales");
  assert.equal(suggestTask("Send Friday sales every Monday and Wednesday @ 9", TZ)?.weekdays, MON | WED);
  assert.equal(suggestTask("Send Friday sales every Monday and Wednesday @ 9", TZ)?.question, "Friday sales");
  assert.equal(suggestTask("Send sales weekly on Wednesday", TZ)?.weekdays, WED);
});

test("clock expressions are removed without changing unrelated report digits", () => {
  const task = suggestTask("Send my manager yesterday's sales every day @ 9", TZ);
  assert.equal(task?.runTime, "09:00");
  assert.equal(task?.question, "Yesterday's sales");
  const arabic = suggestTask("ابعت لمديري تقرير المبيعات كل يوم الساعة ٩ مساءً", TZ);
  assert.equal(arabic?.runTime, "21:00");
  assert.equal(arabic?.question, "تقرير المبيعات");
  assert.equal(suggestTask("كل يوم الساعة ١٢:٣٥ صباحًا ابعت تقرير ٢٠٢٦", TZ)?.runTime, "00:35");
  assert.equal(suggestTask("كل يوم الساعة ١٢:٣٥ صباحًا ابعت تقرير ٢٠٢٦", TZ)?.question, "تقرير ٢٠٢٦");
});

test("invalid and conflicting clocks require the user to pick a time", () => {
  for (const clock of ["25:75", "13 pm", "00 am", "9:5", "9 and at 12"]) {
    assert.equal(suggestTask("Send sales every day at " + clock, TZ)?.runTime, "", clock);
  }
});
