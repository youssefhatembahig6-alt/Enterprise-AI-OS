// Live 2026-12-06: the Documents panel took one file at a time, and the same test files
// ended up uploaded three times. Several files can now be chosen at once, and files that
// can't or shouldn't be uploaded are set aside with a reason.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  addFiles,
  chosenLabel,
  failedFiles,
  deleteQuestion,
  departmentLabel,
  groupOptions,
  groupsSummary,
  MAX_UPLOAD_BYTES,
  salesImportNote,
  readyFileLabel,
  titleFromFilename,
  uploadButtonLabel,
  uploadDepartments,
} from "../src/uploadQueue.js";

const f = (name: string, size = 1000) => ({ name, size });

test("several supported files are chosen in one pick", () => {
  const { chosen, rejected } = addFiles([], [f("q3.pdf"), f("q4.PDF"), f("notes.md"), f("t.xlsx")], []);
  assert.deepEqual(chosen.map((c) => c.name), ["q3.pdf", "q4.PDF", "notes.md", "t.xlsx"]);
  assert.equal(rejected.length, 0);
});

test("scripts, pages and data dumps are set aside, not uploaded", () => {
  const { chosen, rejected } = addFiles([], [f("make.py"), f("report.html"), f("orders.jsonl"), f("README")], []);
  assert.equal(chosen.length, 0);
  assert.deepEqual(rejected.map((r) => r.reason), [
    ".py files can't be uploaded here",
    ".html files can't be uploaded here",
    ".jsonl files can't be uploaded here",
    "no extension files can't be uploaded here",
  ]);
});

test("files over 10 MB or empty are set aside", () => {
  const { chosen, rejected } = addFiles([], [f("big.pdf", MAX_UPLOAD_BYTES + 1), f("ok.pdf", MAX_UPLOAD_BYTES), f("e.txt", 0)], []);
  assert.deepEqual(chosen.map((c) => c.name), ["ok.pdf"]);
  assert.match(rejected[0]?.reason ?? "", /^10\.0 MB is over the 10 MB limit$/);
  assert.equal(rejected[1]?.reason, "the file is empty");
});

test("picking the same file twice keeps one", () => {
  const first = addFiles([], [f("q3.pdf")], []);
  const second = addFiles(first.chosen, [f("q3.pdf"), f("q4.pdf")], []);
  assert.deepEqual(second.chosen.map((c) => c.name), ["q3.pdf", "q4.pdf"]);
  assert.equal(second.rejected[0]?.reason ?? "", "already chosen");
});

test("a file already in Documents (same title) is not uploaded again", () => {
  const { chosen, rejected } = addFiles(
    [],
    [f("NileTech-sales-orders-Q3-2026.pdf"), f("Travel Policy.md"), f("new.pdf")],
    ["nileTech-sales-orders-q3-2026", "Travel Policy"],
  );
  assert.deepEqual(chosen.map((c) => c.name), ["new.pdf"]);
  assert.equal(rejected.length, 2);
  assert.ok(rejected.every((r) => r.reason === "a document with this name is already in Documents"));
});

test("titles follow the API: the name without its extension", () => {
  assert.equal(titleFromFilename("NileTech-sales-orders-Q3-2026.pdf"), "NileTech-sales-orders-Q3-2026");
  assert.equal(titleFromFilename("a.b.csv"), "a.b");
  assert.equal(titleFromFilename(".pdf"), "Untitled");
});

test("labels say how many files and how far the upload is", () => {
  assert.equal(chosenLabel(0), "No files chosen");
  assert.equal(chosenLabel(1), "1 file chosen");
  assert.equal(chosenLabel(3), "3 files chosen");
  assert.equal(uploadButtonLabel(1, null), "Upload");
  assert.equal(uploadButtonLabel(3, null), "Upload 3 files");
  assert.equal(uploadButtonLabel(3, { done: 1, total: 3 }), "Uploading 2 of 3…");
});

test("a department admin can choose only their departments", () => {
  const caps = [
    { capability: "resource.admin", scope_department: "finance" },
    { capability: "identity.admin", scope_department: "finance" },
  ];
  assert.deepEqual(uploadDepartments(caps, ["hr", "sales", "finance"]), ["finance"]);
});

test("a tenant-wide admin can choose every known department, once each", () => {
  const caps = [{ capability: "resource.admin", scope_department: null }];
  assert.deepEqual(uploadDepartments(caps, ["Finance", "hr", null, "", "sales", "finance", "it"]), [
    "finance",
    "hr",
    "it",
    "sales",
  ]);
});

test("no upload grant means no departments", () => {
  assert.deepEqual(uploadDepartments([{ capability: "resource.read", scope_department: null }], ["finance"]), []);
});

test("groups come from the tenant list, else from the user's own groups", () => {
  const listed = [
    { key: "finance-team", name: "Finance team" },
    { key: "all-staff", name: "All staff" },
  ];
  assert.deepEqual(groupOptions(listed, ["x"]).map((g) => g.key), ["all-staff", "finance-team"]);
  assert.deepEqual(groupOptions(null, ["finance-team", "all-staff", "all-staff"]), [
    { key: "all-staff", name: "all-staff" },
    { key: "finance-team", name: "finance-team" },
  ]);
});

test("the closed group dropdown names what is chosen", () => {
  const opts = [
    { key: "all-staff", name: "All staff" },
    { key: "finance-team", name: "Finance team" },
    { key: "hr-team", name: "HR team" },
  ];
  assert.equal(groupsSummary([], opts), "No groups selected");
  assert.equal(groupsSummary(["finance-team"], opts), "Finance team");
  assert.equal(groupsSummary(["all-staff", "finance-team", "hr-team"], opts), "All staff, Finance team +1 more");
  assert.equal(departmentLabel("finance"), "Finance");
  assert.equal(departmentLabel("hr"), "HR");
  assert.equal(departmentLabel("executive-management"), "Executive management");
});

// 2026-12-06: uploaded order registers now load into the sales data and leave it on delete.
test("a file whose orders were added says how many and for which days", () => {
  const note = salesImportNote({
    status: "imported",
    orders: 392,
    period_start: "2026-07-01",
    period_end: "2026-09-30",
    message: null,
  });
  assert.deepEqual(note, { text: "Sales data: 392 orders added (1 Jul 2026 – 30 Sep 2026)", tone: "ok" });
});

test("a file that clashes or is invalid says why nothing was added", () => {
  const clash = salesImportNote({
    status: "conflict",
    orders: 0,
    period_start: null,
    period_end: null,
    message: "Order SO-000001 is already in the sales data.",
  });
  assert.equal(clash?.tone, "warn");
  assert.equal(clash?.text, "Sales data: not added. Order SO-000001 is already in the sales data.");
  const bad = salesImportNote({ status: "invalid", orders: 0, period_start: null, period_end: null, message: null });
  assert.equal(bad?.text, "Sales data: not added, the order table is not valid.");
  assert.equal(salesImportNote(null), null);
});

test("deleting asks first and says the orders leave the sales data", () => {
  const imported = { status: "imported" as const, orders: 1200, period_start: null, period_end: null, message: null };
  assert.equal(
    deleteQuestion("Q3 orders", imported),
    'Delete "Q3 orders"? The assistant will no longer find it. Its 1,200 orders will be removed from the sales data.',
  );
  assert.equal(deleteQuestion("Memo", null), 'Delete "Memo"? The assistant will no longer find it.');
});

test("a retry offers only the files whose own upload failed (review Dec 10)", () => {
  // Two different files with the same name (different folders, different sizes).
  const first = f("report.pdf", 1000);
  const second = f("report.pdf", 2000);
  const results = [
    { name: "report.pdf", ok: true },
    { name: "report.pdf", ok: false },
  ];
  const again = failedFiles([first, second], results);
  assert.equal(again.length, 1);
  assert.strictEqual(again[0], second);
  assert.deepEqual(failedFiles([first, second], [{ ok: true }]), []); // not reached yet
});

test("file status reflects the current reader's access", () => {
  assert.equal(readyFileLabel({ searchable: true, can_read: false }), "Manage only");
  assert.equal(readyFileLabel({ searchable: true, can_read: true }), "Searchable");
  assert.equal(readyFileLabel({ searchable: false, can_read: true }), "Not searchable");
});
