import assert from "node:assert/strict";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

const compiled = await build({ entryPoints: [fileURLToPath(new URL("src/planning-projection.ts", import.meta.url))], bundle: true, platform: "node", format: "esm", write: false });
const { projectSidebar, incomeShare, taskPercent, sidebarSnapshotFromNative } = await import(`data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString("base64")}`);
const checks = [];
function check(name, callback) { callback(); checks.push(name); }
function item(id, kind, date) { return { item_id: id, title: id, kind, schedule: kind === "event" ? { kind: "all_day", start_date: date, end_date: "2026-10-04" } : null, task_date: kind === "task" ? date : null, task_status: kind === "task" ? "todo" : null }; }
const snapshot = {
  range: { start_date: "2026-10-03", end_date: "2026-10-09", time_zone: "Etc/UTC" },
  calendar: { items: [item("today", "event", "2026-10-03"), item("dated-task", "task", "2026-10-03"), { ...item("future", "event", "2026-10-08"), schedule: { kind: "all_day", start_date: "2026-10-08", end_date: "2026-10-09" } }, { ...item("past", "event", "2026-10-02"), schedule: { kind: "all_day", start_date: "2026-10-02", end_date: "2026-10-03" } }] },
  tasks: { task_progress: [{ task_id: "root", total_leaf_tasks: 3, completed_leaf_tasks: 2 }] },
  recurrences: { series: [], occurrences: [] },
};
check("today_plus_five_future_dates_half_open", () => assert.deepEqual(projectSidebar(snapshot).dates, ["2026-10-03", "2026-10-04", "2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08"]));
check("plans_are_events_not_dated_tasks", () => assert.deepEqual(projectSidebar(snapshot).entries.get("2026-10-03").map(row => row.item.item_id), ["today"]));
check("future_present_past_absent", () => { const result = projectSidebar(snapshot); assert.equal(result.entries.get("2026-10-08")[0].item.item_id, "future"); assert.ok(!Array.from(result.entries.values()).flat().some(row => row.item.item_id === "past")); });
check("progress_maps_by_stable_id_not_visible_children", () => assert.equal(taskPercent(projectSidebar(snapshot).progress.get("root")), 67));
check("leaf_zero_and_complete", () => { assert.equal(taskPercent({ total_leaf_tasks: 1, completed_leaf_tasks: 0 }), 0); assert.equal(taskPercent({ total_leaf_tasks: 1, completed_leaf_tasks: 1 }), 100); });
check("zero_denominator_not_fake_completion", () => { assert.equal(taskPercent({ total_leaf_tasks: 0, completed_leaf_tasks: 0 }), null); assert.equal(taskPercent(undefined), null); });
check("pie_is_income_expense_not_category_or_balance", () => assert.equal(incomeShare("10.00", "30.00"), 25));
check("exact_decimal_visual_ratio", () => assert.equal(incomeShare("0.0001", "0.0003"), 25));
check("large_amount_not_lossy_float_fact", () => assert.equal(incomeShare("999999999999999999999.1234", "999999999999999999999.1234"), 50));
check("zero_income_expense_and_empty", () => { assert.equal(incomeShare("0", "1"), 0); assert.equal(incomeShare("1", "0"), 100); assert.equal(incomeShare("0", "0"), null); });
check("invalid_amount_rejected", () => assert.throws(() => incomeShare("-1", "2")));
check("sidebar_finance_uses_same_service_snapshot_cursor", () => {
  const part = { change_cursor: 7 };
  const value = { change_cursor: 7, calendar: part, tasks: part, recurrences: part,
    finance: { projection: { ...part, records: part, budgets: part } } };
  assert.equal(sidebarSnapshotFromNative(value), value);
  assert.throws(() => sidebarSnapshotFromNative({ ...value, tasks: { change_cursor: 8 } }), /projection_inconsistent/);
  assert.throws(() => sidebarSnapshotFromNative({ ...value, finance: { projection: { ...part, records: { change_cursor: 6 }, budgets: part } } }), /projection_inconsistent/);
  assert.throws(() => sidebarSnapshotFromNative({ ...value, finance: {} }), /projection_inconsistent/);
});
console.log(JSON.stringify({ passed: true, checks, user_data_written: false, model_calls: 0 }, null, 2));
