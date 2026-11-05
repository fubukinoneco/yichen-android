import { useState } from "react";
import { createRoot } from "react-dom/client";
import { PlanningPage, type PlanningOpenTarget } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning-page.js";
import type { PlanningRuntimePort } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/api.js";
import "../src/shell.css";
import "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning.css";
import "../../components/planning/mobile/mobile.css";
import "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning-redesign.css";

// Bounded browser-only fixtures. No native bridge, real identity, database, device, or network.
const clone = <T,>(value: T): T => structuredClone(value);
const now = 1792000000000;
const base = { kind: "task", body: "任务正文", notes: "独立备注", body_preview: "任务正文", notes_preview: "独立备注", schedule: null, task_status: "todo", parent_task_id: null, task_date: null, task_has_children: false, effectively_archived: false, completed_at_unix_ms: null, archived_at_unix_ms: null, created_at_unix_ms: now, updated_at_unix_ms: now, revision: 1 };
let items: any[] = [
  { ...base, item_id: "root", title: "日常安排", task_has_children: true },
  { ...base, item_id: "branch", title: "待删除分支", parent_task_id: "root", task_has_children: true },
  { ...base, item_id: "leaf", title: "分支子任务", parent_task_id: "branch" },
  { ...base, item_id: "sibling", title: "保留的同级任务", parent_task_id: "root" },
  { ...base, item_id: "done", title: "已办完的任务", task_status: "completed", completed_at_unix_ms: now },
  { ...base, item_id: "done-parent", title: "已办完的父任务", task_has_children: true, task_status: "completed", completed_at_unix_ms: now },
  { ...base, item_id: "done-child", title: "已办完的子任务", parent_task_id: "done-parent", task_status: "completed", completed_at_unix_ms: now },
  { ...base, item_id: "archived", title: "已归档的任务", effectively_archived: true, archived_at_unix_ms: now },
  ...["2026-10-12", "2026-10-15"].map((date, index) => ({ ...base, item_id: `event-${index}`, title: index ? "当日日程" : "历史日程", kind: "event", task_status: null,
    notes: "保留日程详情", schedule: { kind: "all_day", start_date: date, end_date: index ? "2026-10-16" : "2026-10-13" }, effectively_archived: !index, archived_at_unix_ms: index ? null : now })),
  { ...base, item_id: "repeat", title: "重复日程", kind: "event", task_status: null, schedule: { kind: "all_day", start_date: "2026-10-15", end_date: "2026-10-16" } },
];
const series = { series_id: "repeat-series", item_id: "repeat", rule: { kind: "interval", frequency: "daily", interval: 1, weekdays: [], month_days: [], count: null, until_date: null },
  anchor_schedule: items.find(item => item.item_id === "repeat").schedule, time_zone: "Asia/Hong_Kong", state: "active", revision: 1, created_at_unix_ms: now, updated_at_unix_ms: now };
let occurrences: any[] = [15, 16].map(day => ({ occurrence_id: `occ-${day}`, series_id: series.series_id, item_id: series.item_id, title: `重复日程${day}`, kind: "event",
  schedule: { kind: "all_day", start_date: `2026-10-${day}`, end_date: `2026-10-${day + 1}` }, original_schedule: { kind: "all_day", start_date: `2026-10-${day}`, end_date: `2026-10-${day + 1}` }, status: "pending", revision: 0 }));
let cursor = 1;
const listeners = new Set<() => void>();
const receipts = new Map<string, any>();
const unknown = new URLSearchParams(location.search).has("unknown");
const state = { reads: [] as any[], deletes: [] as any[], completions: [] as any[], occurrenceDeletes: [] as any[], lookups: [] as string[], releaseReceipts: !unknown,
  addBranchChild: () => { items.push({ ...base, item_id: "new-child", title: "并发新增子任务", parent_task_id: "branch" }); cursor++; for (const listener of listeners) listener(); },
  remaining: () => items.map(item => item.item_id), occurrenceStates: () => occurrences.map(value => ({ id: value.occurrence_id, status: value.status })) };
Object.assign(window, { taskDetailFixture: state });
const fail = (code: string): never => { throw Object.assign(new Error(code), { code }); };
const find = (itemId: string) => items.find(item => item.item_id === itemId) ?? fail("planning.item_not_found");
const publish = () => { for (const listener of listeners) listener(); };
const progress = (values: any[]) => values.filter(item => item.kind === "task").map(item => ({ task_id: item.item_id, total_leaf_tasks: 1, completed_leaf_tasks: item.task_status === "completed" ? 1 : 0 }));
const branch = (itemId: string) => {
  const selected = new Set([itemId]);
  for (let changed = true; changed;) { changed = false; for (const item of items) if (selected.has(item.parent_task_id) && !selected.has(item.item_id)) { selected.add(item.item_id); changed = true; } }
  return items.filter(item => selected.has(item.item_id));
};
const list = (request: any, calendar = false) => {
  state.reads.push({ command: calendar ? "calendar" : "items", request: clone(request) });
  const filters = request.filters;
  const values = items.filter(item => (!filters.kinds?.length || filters.kinds.includes(item.kind)) &&
    (!filters.task_statuses?.length || item.kind !== "task" || filters.task_statuses.includes(item.task_status)) &&
    (filters.archive === "all" || item.effectively_archived === (filters.archive === "archived")) &&
    (!filters.roots_only || item.parent_task_id === null) && (filters.parent_task_id == null || item.parent_task_id === filters.parent_task_id) &&
    (!calendar || item.schedule !== null || item.task_date !== null));
  return clone({ items: values, task_progress: progress(values), next_cursor: null, change_cursor: cursor });
};
const runtime = {
  scopeKey: "synthetic-task-detail:1", preferenceScope: "synthetic-task-detail", subscribeChanged(listener: () => void) { listeners.add(listener); return () => listeners.delete(listener); }, dispose() {},
  itemsList: async (request: any) => list(request), calendarList: async (request: any) => list(request, true),
  get: async ({ item_id }: any) => clone({ item: find(item_id), task_progress: progress([find(item_id)])[0] ?? null, change_cursor: cursor }),
  taskTreeGet: async ({ task_id }: any) => {
    state.reads.push({ command: "tree", task_id });
    let root = find(task_id);
    while (root.parent_task_id !== null) root = find(root.parent_task_id);
    const values = branch(root.item_id);
    return clone({ root_task_id: root.item_id, items: values, task_progress: progress(values), change_cursor: cursor });
  },
  taskComplete: async (request: any) => {
    state.completions.push(clone(request));
    const item = find(request.precondition.target_id);
    if (item.revision !== request.precondition.expected_revision) fail("planning.revision_conflict");
    if (item.task_has_children || item.effectively_archived) fail("planning.state_conflict");
    Object.assign(item, { task_status: request.completed ? "completed" : "todo", completed_at_unix_ms: request.completed ? now : null, revision: item.revision + 1 });
    const receipt = clone({ mutation_id: request.mutation_id, action: "task_complete", item, change_cursor: ++cursor, committed_at_unix_ms: now });
    receipts.set(request.mutation_id, receipt); publish(); return { receipt, replayed: false };
  },
  itemDelete: async (request: any) => {
    state.deletes.push(clone(request));
    if (receipts.has(request.mutation_id)) return { receipt: receipts.get(request.mutation_id), replayed: true };
    const item = clone(find(request.precondition.target_id));
    if (request.precondition.target_type !== "planning.item" || item.revision !== request.precondition.expected_revision) fail("planning.revision_conflict");
    const ids = new Set(branch(item.item_id).map(value => value.item_id));
    items = items.filter(value => !ids.has(value.item_id));
    occurrences = occurrences.filter(value => !ids.has(value.item_id));
    const receipt = { mutation_id: request.mutation_id, action: "item_delete", item, change_cursor: ++cursor, committed_at_unix_ms: now };
    receipts.set(request.mutation_id, receipt);
    if (unknown) fail("planning.effect_uncertain");
    publish(); return { receipt: clone(receipt), replayed: false };
  },
  operationGet: async ({ mutation_id }: any) => { state.lookups.push(mutation_id); return clone({ receipt: state.releaseReceipts ? receipts.get(mutation_id) ?? null : null }); },
  recurrenceList: async (request: any) => clone({ series: items.some(item => item.item_id === "repeat") && (request.item_id == null || request.item_id === "repeat") ? [series] : [],
    occurrences: occurrences.filter(value => value.status !== "deleted" && (request.item_id == null || value.item_id === request.item_id)), has_more: false, change_cursor: cursor }),
  occurrenceChange: async (request: any) => {
    state.occurrenceDeletes.push(clone(request));
    const occurrence = occurrences.find(value => value.occurrence_id === request.occurrence_id) ?? fail("planning.item_not_found");
    if (request.action !== "delete" || request.expected_revision !== occurrence.revision || request.series_id !== occurrence.series_id || JSON.stringify(request.original_schedule) !== JSON.stringify(occurrence.original_schedule)) fail("planning.revision_conflict");
    occurrence.status = "deleted"; occurrence.revision++;
    const receipt = clone({ mutation_id: request.mutation_id, operation: "planning.occurrence.change", result: { occurrence }, change_cursor: ++cursor });
    receipts.set(request.mutation_id, receipt); publish(); return { receipt, replayed: false };
  },
  scheduleOperationGet: async ({ mutation_id }: any) => clone({ receipt: receipts.get(mutation_id) ?? null }),
  financeStatistics: async () => ({ days: [], totals: [], change_cursor: cursor }),
} as unknown as PlanningRuntimePort;

function Fixture() {
  const view = location.hash === "#plans" ? "plans" : "tasks";
  const [target] = useState<PlanningOpenTarget>({ view });
  return <div className="fixture-shell"><header className="fixture-native-header"><h1>计划</h1></header>
    <PlanningPage runtime={runtime} hostHeader initialDate="2026-10-15" initialTarget={target} timeZone="Asia/Hong_Kong" /></div>;
}
createRoot(document.getElementById("fixture")!).render(<Fixture />);
