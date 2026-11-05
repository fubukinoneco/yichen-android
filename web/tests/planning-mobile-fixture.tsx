import { createRoot } from "react-dom/client";
import { useCallback, useMemo, useRef, useState } from "react";
import { Archive, ArrowLeft, Plus } from "lucide-react";
import { Chart } from "chart.js";
import { PlanningTaskDraftEditor } from "../../components/planning/mobile/task-draft-editor.js";
import { PlanningPage, type PlanningOpenTarget } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning-page.js";
import { PlanningTaskTreeEditor } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning-task-tree-editor.js";
import type { PlanningRuntimePort } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/api.js";
import { attachFinanceRuntime } from "../../components/planning/mobile/finance-runtime.js";
import type { PlanningHeader } from "../../components/planning/mobile/presentation.js";
import { createPlanningBackPort } from "../../components/planning/mobile/back-port.js";
import { PlanningBackContext } from "../../components/planning/mobile/back-hooks.js";
import "../src/shell.css";
import "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning.css";
import "../../components/planning/mobile/mobile.css";
import "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning-redesign.css";

// Synthetic fixtures never enter the APK and never access a real identity or model.
const source = [
  { record_id: "meal", title: "午餐", date: "2026-10-15", category: "餐饮", direction: "expense", money: { currency: "CNY", amount: "38.00" }, manual_conversion: null },
  { record_id: "book", title: "周末书店", date: "2026-10-14", category: "阅读", direction: "expense", money: { currency: "CNY", amount: "68.00" }, manual_conversion: null },
  { record_id: "salary", title: "本月收入", date: "2026-10-10", category: "工资", direction: "income", money: { currency: "CNY", amount: "8000.00" }, manual_conversion: null },
];
if (new URLSearchParams(location.search).get("dataset") === "edge") source.push(
  { ...source[0]!, record_id: "meal-two", title: "早餐与咖啡", date: "2026-10-13", money: { currency: "CNY", amount: "2.00" } },
  { ...source[0]!, record_id: "meal-three", title: "晚餐", date: "2026-10-16", money: { currency: "CNY", amount: "9.33" } },
  { ...source[0]!, record_id: "foreign", title: "外币午餐", date: "2026-10-16", money: { currency: "USD", amount: "3.44" } },
  { ...source[0]!, record_id: "equal-in", title: "原额入账", date: "2026-10-17", category: "对冲", direction: "income", money: { currency: "CNY", amount: "9.33" } },
  { ...source[0]!, record_id: "equal-out", title: "原额支出", date: "2026-10-17", category: "对冲", money: { currency: "CNY", amount: "9.33" } },
);
const categoryMetadata = [ { title: "餐饮", color: "#347F89", revision: 1 }, { title: "阅读", color: "#A76780", revision: 1 }, { title: "工资", color: "#6C8650", revision: 1 }, { title: "对冲", color: "#657EB4", revision: 1 }, ...Array.from({ length: 121 }, (_, index) => ({ title: `分类${String(index).padStart(3, "0")}`, color: "#657EB4", revision: 1 })) ];
const amount = (records: typeof source, currency = "CNY") => {
  const units = (value: string) => { const [whole, fraction = ""] = value.split("."); return BigInt(whole!) * 100n + BigInt(fraction.padEnd(2, "0")); };
  const format = (value: bigint) => `${value < 0n ? "-" : ""}${(value < 0n ? -value : value) / 100n}.${String((value < 0n ? -value : value) % 100n).padStart(2, "0")}`;
  const income = records.filter(row => row.direction === "income" && row.money.currency === currency).reduce((sum, row) => sum + units(row.money.amount), 0n);
  const expense = records.filter(row => row.direction === "expense" && row.money.currency === currency).reduce((sum, row) => sum + units(row.money.amount), 0n);
  return { currency, income: format(income), expense: format(expense), net: format(income - expense) };
};
const totals = (records: typeof source) => [...new Set(records.map(row => row.money.currency))].sort().map(currency => amount(records, currency));
const state = { submissions: [] as any[], analysis: [] as string[], selectedDate: "", categories: [] as any[], reads: [] as any[], weatherReads: [] as any[], categoryFailure: new URLSearchParams(location.search).has("categoryFailure"), headers: [] as PlanningHeader[], deletes: [] as any[], back: () => false, create: () => {}, navigate: (_target: PlanningOpenTarget) => {}, chart: () => { const canvas = document.querySelector("canvas"); const chart = canvas === null ? undefined : Chart.getChart(canvas); return chart === undefined ? null : { data: chart.data, points: chart.getDatasetMeta(0).data.map((point: any) => ({ x: point.x, y: point.y, skip: point.skip, radius: point.options.radius })) }; } };
Object.assign(window, { planningFixture: state });
let cursor = 1;
let monthlyAmount = "0.00";
let budgetDefaultsRevision = 0;
const budgetWrites: any[] = [];
const budgetReceipts = new Map<string, any>();
Object.assign(state, { budgetWrites });
const listeners = new Set<(change: any) => void>();
const publish = (change: any) => { for (const listener of listeners) listener(change); };
const existing = { item_id: "existing-root", kind: "task", title: "原有任务", body: "已有内容", notes: "已有备注", body_preview: "已有内容", notes_preview: "已有备注", schedule: null, task_status: "todo", parent_task_id: null, task_date: null, task_has_children: false, effectively_archived: false, completed_at_unix_ms: null, archived_at_unix_ms: null, created_at_unix_ms: 1792000000000, updated_at_unix_ms: 1792000000000, revision: 1 };
const events = ["2026-10-12", "2026-10-15", "2026-10-18"].map((date, index) => ({ ...existing, item_id: `event-${index}`, kind: "event", title: ["整理书房", "晚间散步", "朋友聚餐"][index], notes: ["整理书架和工作台，留下本周正在阅读的书。", "晚饭后沿河边步道散步，顺路购买水果。", "带上相机，提前确认餐厅位置。费用各自记录。"][index], notes_preview: "", schedule: { kind: "all_day", start_date: date, end_date: `${date.slice(0, 8)}${String(Number(date.slice(-2)) + 1).padStart(2, "0")}` }, task_status: null, effectively_archived: index === 0, archived_at_unix_ms: index === 0 ? 1792000000000 : null }));
const items = [...events, { ...existing, item_id: "dated-task", title: "准备周末行李", task_date: "2026-10-15" }];
const list = (request: any, calendar: boolean) => {
  const values = (calendar ? items : [existing, ...items]).filter(item => (request.filters.kinds.length === 0 || request.filters.kinds.includes(item.kind)) && (request.filters.archive === "all" || request.filters.archive === "archived" === item.effectively_archived) && (!calendar || item.schedule !== null || item.task_date !== null));
  return { items: values, task_progress: values.filter(item => item.kind === "task").map(item => ({ task_id: item.item_id, total_leaf_tasks: 1, completed_leaf_tasks: 0 })), next_cursor: null, change_cursor: cursor };
};
const baseRuntime = {
  scopeKey: "synthetic-planning-ui:1", preferenceScope: "synthetic-planning-redesign", subscribeChanged(listener: any) { listeners.add(listener); return () => listeners.delete(listener); }, dispose() {},
  calendarList: async (request: any) => { state.reads.push({ command: "calendar", request }); return list(request, true); },
  itemsList: async (request: any) => list(request, false),
  recurrenceList: async () => ({ series: [], occurrences: [], has_more: false, change_cursor: cursor }),
  financeStatistics: async (request: any) => { state.reads.push({ command: "statistics", request }); const records = source.filter(row => row.date >= request.range.start_date && row.date < request.range.end_date); return { range: request.range, days: [...new Set(records.map(row => row.date))].map(date => { const group = records.filter(row => row.date === date); return { date, totals: totals(group), record_count: group.length }; }), totals: totals(records), change_cursor: cursor }; },
  financeSettingsGet: async () => ({ settings: { default_currency: "CNY", revision: 0 }, change_cursor: cursor }),
  financeCategories: async (request: any) => {
    state.reads.push({ command: "categories", request });
    if (Object.keys(request).some(key => !["search", "limit", "cursor"].includes(key)) || !Number.isInteger(request.limit) || request.limit < 1 || request.limit > 100 || request.search != null && (typeof request.search !== "string" || new TextEncoder().encode(request.search).byteLength > 256 || /[\u0000-\u001f\u007f-\u009f]/.test(request.search))) throw Object.assign(new Error("Invalid categories request"), { code: "planning.request_invalid" });
    if (state.categoryFailure) throw Object.assign(new Error("Fixture category read failed"), { code: "planning.storage_unavailable" });
    const after = request.cursor ? JSON.parse(request.cursor) : null;
    if (after && (after.search !== request.search || after.limit !== request.limit || after.change_cursor !== cursor)) throw Object.assign(new Error("Expired category cursor"), { code: "planning.cursor_expired" });
    const all = categoryMetadata.filter(value => (!request.search || value.title.toLowerCase().includes(request.search.toLowerCase())) && (!after || value.title > after.title)).sort((a, b) => a.title < b.title ? -1 : a.title > b.title ? 1 : 0);
    const page = all.slice(0, request.limit);
    const has_more = all.length > request.limit;
    return { categories: page.map(value => value.title), category_metadata: page, has_more, next_cursor: has_more ? JSON.stringify({ search: request.search, limit: request.limit, change_cursor: cursor, title: page.at(-1)!.title }) : null, change_cursor: cursor };
  },
  financeProjection: async (request: any) => {
    state.reads.push({ command: "finance", request });
    const records = source.filter(row => row.date >= request.filter.range.start_date && row.date < request.filter.range.end_date && (!request.filter.category || row.category === request.filter.category) && (!request.filter.direction || row.direction === request.filter.direction) && (!request.filter.effective_currency || row.money.currency === request.filter.effective_currency) && (!request.filter.search || row.title.includes(request.filter.search)));
    const budget = { budget_id: "monthly", title: "十月日常", period_start_date: "2026-10-01", period_end_date: "2026-11-01", category: null, limit: { currency: "CNY", amount: "2000.00" } };
    const period = (date: string) => request.chart_granularity === "month" ? `${date.slice(0, 7)}-01` : date;
    const periods = [...new Set(records.map(row => period(row.date)))].sort().map(date => { const group = records.filter(row => period(row.date) === date); return { period_start_date: date, totals: totals(group), record_count: group.length }; });
    const budgetFixture = new URLSearchParams(location.search).get("dataset") === "budgets";
    const half = request.filter.range.end_date === "2026-10-16";
    const fixtureCurrency = request.filter.effective_currency ?? "CNY";
    const configured = monthlyAmount !== "0.00";
    // Literal backend-result fixture. Domain tests, not this fixture, prove proration arithmetic.
    const allocation = half ? "241.94" : "500.00";
    const total = configured ? half ? "483.87" : request.filter.range.end_date === "2027-01-01" ? "12000.00" : "1000.00" : "0.00";
    const share = configured ? request.filter.range.end_date === "2027-01-01" ? "4.17" : "50.00" : null;
    const fixtureBudgets = [
      { budget: { ...budget, budget_id: "food", title: "餐饮", category: "餐饮", limit: { currency: fixtureCurrency, amount: "300.00" } }, allocated_in_range: half ? "145.16" : "300.00", allocation_percent: configured ? "30.00" : null },
      { budget: { ...budget, budget_id: "travel", title: "通勤交通", category: "交通", limit: { currency: fixtureCurrency, amount: "200.00" } }, allocated_in_range: half ? "96.78" : "200.00", allocation_percent: configured ? "20.00" : null },
    ].filter(value => !request.filter.category || value.budget.category === request.filter.category).filter(value => !request.filter.search || value.budget.title.includes(request.filter.search));
    return { filter: request.filter, change_cursor: cursor, record_count: records.length, budget_count: budgetFixture ? fixtureBudgets.length : 1,
      ...(budgetFixture ? { budget_overview: { totals: [{ currency: fixtureCurrency, monthly_amount: monthlyAmount, period_budget: total, allocated: allocation, remaining: configured ? half ? "241.93" : total === "12000.00" ? "11500.00" : "500.00" : "-500.00", allocated_percent: share, remaining_percent: share === null ? null : total === "12000.00" ? "95.83" : "50.00", actual_expense: amount(records).expense }], categories: fixtureBudgets.map(value => ({ currency: fixtureCurrency, category: value.budget.category, allocated: value.allocated_in_range, percent: value.allocation_percent })) } } : {}),
      records: { records: records.slice(0, request.records_page.limit), next_cursor: records.length > request.records_page.limit ? "fixture-more-records" : null, change_cursor: cursor }, budgets: { budgets: budgetFixture ? fixtureBudgets : [{ budget, expense: "106.00", remaining: "1894.00", exceeded: false, filtered_expense: amount(records).expense }], next_cursor: null, change_cursor: cursor },
      totals: totals(records), categories: [...new Set(records.map(row => row.category))].map(category => { const group = records.filter(row => row.category === category); return { category, totals: totals(group), record_count: group.length }; }),
      days: [...new Set(records.map(row => row.date))].sort().map(date => { const group = records.filter(row => row.date === date); return { date, totals: totals(group), record_count: group.length }; }),
      chart_granularity: request.chart_granularity ?? "day", periods, category_metadata: categoryMetadata,
      category_periods: [...new Set(records.map(row => `${period(row.date)}:${row.category}`))].map(key => { const [date, category] = key.split(":"); const group = records.filter(row => period(row.date) === date && row.category === category); return { period_start_date: date, category, record_count: group.length, totals: totals(group) }; }),
      budget_totals: [{ currency: "CNY", budget_count: 1, total_limits: "2000.00" }], budget_categories: [{ category: null, currency: "CNY", budget_count: 1, total_limits: "2000.00" }], budget_periods: [{ date: "2026-10-01", currency: "CNY", budget_count: 1, total_limits: "2000.00" }],
    };
  },
  taskTreeCreate: async (request: any) => { state.submissions.push(request); return { receipt: { mutation_id: request.mutation_id, action: "task_tree_create", root_task_id: "fixture-root", task_ids: Object.fromEntries(request.nodes.map((node: any) => [node.key, `fixture-${node.key}`])), change_cursor: cursor, committed_at_unix_ms: 1792000000000 }, replayed: false }; },
  taskTreeOperationGet: async () => ({ receipt: null, change_cursor: 0 }),
  get: async (request: any) => ({ item: items.find(item => item.item_id === request.item_id) ?? existing, task_progress: { task_id: existing.item_id, total_leaf_tasks: 1, completed_leaf_tasks: 0 }, change_cursor: cursor }),
  taskTreeGet: async () => ({ root_task_id: existing.item_id, items: [existing], task_progress: [{ task_id: existing.item_id, total_leaf_tasks: 1, completed_leaf_tasks: 0 }], change_cursor: cursor }),
  itemDelete: async (request: any) => { state.deletes.push(request); return { receipt: { mutation_id: request.mutation_id, action: "item_delete", item: items.find(item => item.item_id === request.precondition.target_id), change_cursor: ++cursor, committed_at_unix_ms: 1792000000000 }, replayed: false }; },
} as unknown as PlanningRuntimePort;
const runtime = attachFinanceRuntime(baseRuntime, async (command, payload: any) => {
  if (command === "planning.finance.budget.defaults.get") return { defaults: { currency: payload.currency, monthly_amount: monthlyAmount, revision: budgetDefaultsRevision, updated_at_unix_ms: budgetDefaultsRevision ? 1792000000000 : null }, change_cursor: cursor };
  if (command === "planning.finance.budget.defaults.save") {
    budgetWrites.push(payload);
    if (payload.expected_revision !== budgetDefaultsRevision) throw Object.assign(new Error("Fixture revision conflict"), { code: "planning.revision_conflict" });
    monthlyAmount = payload.monthly_amount.includes(".") ? payload.monthly_amount : `${payload.monthly_amount}.00`;
    const receipt = { mutation_id: payload.mutation_id, action: "budget_defaults_save", defaults: { currency: payload.currency, monthly_amount: monthlyAmount, revision: ++budgetDefaultsRevision, updated_at_unix_ms: 1792000000000 }, change_cursor: ++cursor, committed_at_unix_ms: 1792000000000 };
    budgetReceipts.set(payload.mutation_id, receipt);
    return { receipt, replayed: false };
  }
  if (command === "planning.finance.budget.defaults.operation.get") return { receipt: budgetReceipts.get(payload.mutation_id) ?? null };
  if (command === "planning.finance.category.save") {
    state.categories.push(payload);
    const category = { title: payload.title, color: payload.color ?? "#347F89", revision: payload.expected_revision + 1 };
    const old = categoryMetadata.findIndex(value => value.title === category.title);
    if (old >= 0) categoryMetadata[old] = category; else categoryMetadata.push(category);
    return { receipt: { mutation_id: payload.mutation_id, action: "category_save", category, change_cursor: ++cursor, committed_at_unix_ms: 1792000000000 }, replayed: false };
  }
  if (command === "planning.finance.category.operation.get") return { receipt: null };
  throw new Error(`Unexpected fixture command ${command}`);
}, publish);

function PageFixture({ view }: { view: "calendar" | "finance" | "plans" }) {
  const [target, setTarget] = useState<PlanningOpenTarget>({ view });
  const [header, setHeader] = useState<PlanningHeader>({ view, newKind: "event", title: "新建日程" });
  const create = useRef<(() => void) | null>(null);
  const back = useMemo(() => createPlanningBackPort(), []);
  state.back = () => back.handleBack();
  state.create = () => create.current?.();
  state.navigate = value => setTarget(value);
  const onCreateReady = useCallback((value: (() => void) | null) => { create.current = value; }, []);
  const onHeaderChange = useCallback((value: PlanningHeader) => { state.headers.push(value); setHeader(value); }, []);
  return <PlanningBackContext.Provider value={back}><div id="component" data-display-percent={new URLSearchParams(location.search).get("display") ?? "100"} className="fixture-shell"><header className="fixture-native-header"><button aria-label="返回"><ArrowLeft size={19} /></button><h1>计划</h1><button aria-label="归档" title="归档" onClick={() => setTarget({ view: "archive" })}><Archive size={18} /></button><button aria-label={header.title} title={header.title} onClick={() => create.current?.()}><Plus size={21} /></button></header>
    <PlanningPage runtime={runtime} hostHeader initialDate="2026-10-15" initialTarget={target} onHeaderChange={onHeaderChange} onCreateReady={onCreateReady} timeZone="Asia/Hong_Kong" onPickColor={async () => "#5F76A8"} onCalendarOpen={range => state.weatherReads.push({ operation: "calendar_open", range })} onWeatherRange={range => state.weatherReads.push({ operation: "snapshot", range })} onRefreshWeather={range => state.weatherReads.push({ operation: "refresh", range })} onSendAnalysis={async text => { state.analysis.push(text); return true; }} /></div></PlanningBackContext.Provider>;
}
function TaskFixture() { const [closed, setClosed] = useState(false); return closed ? <main>任务已创建</main> : <PlanningTaskDraftEditor runtime={runtime} target={{ kind: "task", date: "2026-10-15" }} onClose={() => setClosed(true)} />; }
function ExistingTaskFixture() { return <PlanningTaskTreeEditor runtime={runtime} target={{ itemId: existing.item_id }} date="2026-10-15" timeZone="Asia/Hong_Kong" onClose={() => {}} />; }
const mode = location.hash.slice(1);
createRoot(document.getElementById("fixture")!).render(mode === "existing" ? <ExistingTaskFixture /> : mode === "calendar" || mode === "finance" || mode === "plans" ? <PageFixture view={mode} /> : <TaskFixture />);
