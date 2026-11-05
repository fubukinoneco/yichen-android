import assert from "node:assert/strict";
import test from "node:test";
import { build } from "esbuild";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.dirname(fileURLToPath(import.meta.url));
const mobile = path.resolve(root, "../components/planning/mobile");
const planning = path.resolve(mobile, "../current/apps/yichen-desktop-ui/src/modules/planning");
const compiled = await build({ stdin: { contents: `export * from ${JSON.stringify(path.join(mobile, "finance-chart-model.ts"))}; export * from ${JSON.stringify(path.join(mobile, "finance-runtime.ts"))}; export * from ${JSON.stringify(path.join(mobile, "presentation.ts"))}; export * from ${JSON.stringify(path.join(planning, "calendar/occurrences.ts"))}; export { planningLunarDateLabel } from ${JSON.stringify(path.join(planning, "calendar/dates.ts"))};`, resolveDir: root, loader: "ts" }, bundle: true, platform: "node", format: "esm", write: false });
const model = await import(`data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString("base64")}`);
const range = { start_date: "2026-10-01", end_date: "2026-11-01", time_zone: "Asia/Hong_Kong" };
const filter = { range, archive: "all", direction: "expense", effective_currency: null, category: null, search: null, min_amount: null, max_amount: null };
const money = (income, expense, net) => [{ currency: "CNY", income, expense, net }];
const projection = {
  filter, records: { records: [{ record_id: "PRIVATE_ROW" }], next_cursor: "more", change_cursor: 8 }, budgets: { budgets: [{ title: "PRIVATE_BUDGET" }], next_cursor: null, change_cursor: 8 },
  change_cursor: 8, chart_granularity: "day", record_count: 90, budget_count: 20,
  totals: money("9000.00", "138.00", "8862.00"), categories: [{ category: "餐饮", totals: money("0", "38.00", "-38.00") }, { category: "工资", totals: money("9000.00", "0", "9000.00") }],
  periods: [{ period_start_date: "2026-10-15", totals: money("0", "38.00", "-38.00") }],
  category_periods: [{ period_start_date: "2026-10-15", category: "餐饮", totals: money("0", "38.00", "-38.00") }],
  category_metadata: [{ title: "餐饮", color: "#123456", revision: 1 }],
};

test("semantic charts separate income and expense, preserve exact decimals and category colors", () => {
  const selection = model.planningChartInitialSelection("2026-10-15");
  const expense = model.planningSemanticChartData(projection, selection, "CNY");
  assert.deepEqual(expense.labels, ["餐饮"]);
  assert.deepEqual(expense.series[0].amounts, ["38.00"]);
  assert.deepEqual(expense.colors, ["#123456"]);
  const income = model.planningSemanticChartData(projection, { ...selection, direction: "income" }, "CNY");
  assert.deepEqual(income.labels, ["工资"]);
  assert.deepEqual(income.series[0].amounts, ["9000.00"]);
  assert.deepEqual(model.planningSemanticChartData(projection, selection, "USD").labels, []);
});

test("category titles follow the domain UTF-8 boundary without silently truncating content", () => {
  assert.equal(model.planningCategoryTitleValid("餐".repeat(42)), true);
  assert.equal(model.planningCategoryTitleValid("餐".repeat(43)), false);
  assert.equal(model.planningCategoryTitleValid("x".repeat(128)), true);
  assert.equal(model.planningCategoryTitleValid("x".repeat(129)), false);
  assert.equal(model.planningCategoryTitleValid("\n"), false);
  assert.equal(model.planningCategoryTitleValid("food\u007f"), false);
});

test("year trends have twelve monthly positions, month trends include zero days and negative net", () => {
  const selection = { ...model.planningChartInitialSelection("2026-10-15"), meaning: "surplus" };
  const month = model.planningSemanticChartData(projection, selection, "CNY");
  assert.equal(month.labels.length, 31);
  assert.equal(month.series[0].amounts[0], "0");
  assert.equal(month.series[0].amounts[14], "-38.00");
  const annual = model.planningSemanticChartData({ ...projection, periods: [{ period_start_date: "2026-10-01", totals: money("0", "38.00", "-38.00") }] }, { ...selection, period: "year" }, "CNY");
  assert.equal(annual.labels.length, 12);
  assert.equal(annual.series[0].amounts[9], "-38.00");
  assert.deepEqual(model.planningChartRange({ ...selection, period: "month", month: "2026-02" }, "UTC"), { start_date: "2026-02-01", end_date: "2026-03-01", time_zone: "UTC" });
  assert.equal(model.planningChartRange({ ...selection, period: "day", date: "2026-02-30" }, "UTC"), null);
});

test("AI snapshot contains only selected chart data and refuses mismatched filter/cursor/granularity", () => {
  const selection = { ...model.planningChartInitialSelection("2026-10-15"), meaning: "category", category: "餐饮" };
  const data = model.planningSemanticChartData(projection, selection, "CNY");
  const text = model.planningCurrentChartAnalysis(projection, filter, selection, "CNY", data);
  assert.match(text, /38\.00/);
  assert.ok(!text.includes("9000.00") && !text.includes("PRIVATE_ROW") && !text.includes("PRIVATE_BUDGET") && !text.includes("change_cursor"));
  assert.equal(model.planningCurrentChartAnalysis(projection, { ...filter, category: "other" }, selection, "CNY", data), null);
  assert.equal(model.planningCurrentChartAnalysis({ ...projection, records: { ...projection.records, change_cursor: 9 } }, filter, selection, "CNY", data), null);
  assert.equal(model.planningCurrentChartAnalysis({ ...projection, chart_granularity: "month" }, filter, selection, "CNY", data), null);
  assert.equal(model.planningCurrentChartAnalysis(projection, filter, selection, "CNY", { labels: ["x".repeat(30000)], series: [] }), null);
});

test("category trends retain a single point, observed zero and real gaps instead of fabricated points", () => {
  const selection = { ...model.planningChartInitialSelection("2026-10-15"), meaning: "category", category: "餐饮" };
  const data = model.planningSemanticChartData(projection, selection, "CNY");
  assert.equal(data.series[0].amounts.filter(value => value !== null).length, 1);
  assert.equal(data.series[0].amounts[14], "38.00");
  assert.equal(data.series[0].amounts[13], null);
  const zero = { ...projection, category_periods: [{ period_start_date: "2026-10-15", category: "餐饮", totals: money("0.00", "0.00", "0.00") }] };
  assert.equal(model.planningSemanticChartData(zero, selection, "CNY").series[0].amounts[14], "0.00");
  assert.equal(model.planningSemanticChartData(projection, selection, "USD").series[0].amounts.filter(value => value !== null).length, 0);
  const text = model.planningCurrentChartAnalysis(projection, filter, selection, "CNY", data);
  assert.match(text, /null/);
});

test("chart category and direction override inherited fields while explicit narrowing remains visible", () => {
  const selection = { ...model.planningChartInitialSelection("2026-10-15"), meaning: "category", category: "餐饮", direction: "income" };
  const narrowed = { ...filter, category: "OTHER", direction: "expense", search: "午餐", effective_currency: "USD", min_amount: "2.00", max_amount: "9.33" };
  const result = model.planningChartFilter(narrowed, selection, "Asia/Hong_Kong");
  assert.deepEqual(result, { ...narrowed, category: "餐饮", direction: "income" });
  assert.equal(model.planningChartFilter(narrowed, { ...selection, meaning: "surplus" }, "Asia/Hong_Kong").direction, null);
});

test("category selectors page at bounded100 and reject incomplete or mixed snapshots", async () => {
  const all = Array.from({ length: 205 }, (_, index) => ({ title: `category-${index}`, color: "#123456", revision: 1 }));
  const requests = [];
  const runtime = { mobileFinanceProjection() {}, async mobileFinanceCategories(request) {
    requests.push(request);
    const offset = Number(request.cursor ?? 0);
    const page = all.slice(offset, offset + request.limit);
    return { categories: page.map(value => value.title), category_metadata: page, change_cursor: 7, has_more: offset + page.length < all.length, next_cursor: offset + page.length < all.length ? String(offset + page.length) : null };
  } };
  assert.deepEqual(await model.loadPlanningCategories(runtime), all);
  assert.deepEqual(requests.map(value => [value.limit, value.cursor]), [[100, null], [100, "100"], [100, "200"]]);
  await assert.rejects(model.loadPlanningCategories({ ...runtime, async mobileFinanceCategories() { return { categories: [], category_metadata: [], has_more: true, change_cursor: 7 }; } }), /Incomplete/);
  let page = 0;
  await assert.rejects(model.loadPlanningCategories({ ...runtime, async mobileFinanceCategories(request) { const value = await runtime.mobileFinanceCategories(request); return { ...value, change_cursor: ++page === 1 ? 7 : 8 }; } }), /snapshot changed/);
});

test("historical calendar includes ended occurrences but never deleted ones or archived tasks", () => {
  const task = { item_id: "task", kind: "task", task_status: "todo", effectively_archived: true };
  const occurrence = { series_id: "series", occurrence_id: "one", item_id: "event", kind: "event", title: "过去日程", status: "archived", revision: 1, schedule: { kind: "all_day", start_date: "2026-10-01", end_date: "2026-10-02" } };
  assert.equal(model.planningCalendarProjection([], [], [occurrence], false, "all").length, 0);
  const history = model.planningCalendarProjection([task], [], [occurrence, { ...occurrence, occurrence_id: "two", status: "deleted" }], false, "all", true);
  assert.equal(history.length, 1);
  assert.equal(history[0].effectively_archived, true);
});

test("weather never leaks place, does not reuse current weather for past dates, and honors off", () => {
  const weather = { status: "ready", place: "SHOULD_NOT_SHOW", current: { date: "2026-10-15", code: 0, temperatureC: 23.4 }, forecast: [{ date: "2026-10-16", code: 61, minC: 17, maxC: 22 }], updatedAt: "", attribution: "Open-Meteo" };
  assert.equal(model.planningWeatherForDate(weather, "2026-10-14", "2026-10-15"), null);
  assert.match(model.planningWeatherForDate({ ...weather, forecast: [{ date: "2026-10-14", code: 61, minC: 17, maxC: 22 }] }, "2026-10-14", "2026-10-15"), /雨/);
  assert.equal(model.planningWeatherForDate({ ...weather, status: "off" }, "2026-10-15", "2026-10-15"), null);
  assert.equal(model.planningWeatherForDate(weather, "2026-10-15", "2026-10-15"), "晴 23°C");
  assert.match(model.planningWeatherForDate(weather, "2026-10-16", "2026-10-15"), /雨/);
  assert.equal(model.planningWeatherForDate(weather, "2026-11-16", "2026-10-15"), null);
  assert.match(model.planningLunarDateLabel("2026-10-15"), /月/);
});

test("category CAS receipts are validated and old-scope commits do not refresh another identity", async () => {
  const changes = [];
  let resolve;
  const base = { scopeKey: "scope1", dispose() {}, financeProjection: async () => projection, financeCategories: async () => ({ categories: [], category_metadata: [], has_more: false, change_cursor: 0 }) };
  const runtime = model.attachFinanceRuntime(base, async () => await new Promise(done => { resolve = done; }), value => changes.push(value));
  const request = { mutation_id: "one", title: "餐饮", color: "#123456", expected_revision: 0 };
  const pending = runtime.financeCategorySave(request);
  runtime.dispose();
  resolve({ receipt: { mutation_id: "one", action: "category_save", category: { title: "餐饮", color: "#123456", revision: 1 }, change_cursor: 1 } });
  await pending;
  assert.deepEqual(changes, []);
  await assert.rejects(runtime.financeCategorySave(request), /scope closed/i);
  const wrong = model.attachFinanceRuntime({ ...base, dispose() {} }, async () => ({ receipt: { mutation_id: "one", action: "category_save", category: { title: "OTHER", color: "#123456", revision: 1 }, change_cursor: 1 } }), () => {});
  await assert.rejects(wrong.financeCategorySave(request), /mismatch/);
});
