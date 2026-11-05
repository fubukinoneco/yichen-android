import assert from "node:assert/strict";
import test from "node:test";
import { build } from "esbuild";
import path from "node:path";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";

const root = path.dirname(fileURLToPath(import.meta.url));
const planning = path.resolve(root, "../components/planning/current/apps/yichen-desktop-ui/src/modules/planning");
const compiled = await build({
  stdin: { contents: `export { planningDefaultNewKind } from ${JSON.stringify(path.join(planning, "planning-page.tsx"))};
    export { readPlanningViewPreferences } from ${JSON.stringify(path.join(planning, "view-preferences.ts"))};
    export * from ${JSON.stringify(path.join(planning, "finance-projection-model.ts"))};
    export { normalizePlanningOpenTarget } from ${JSON.stringify(path.resolve(root, "../components/planning/mobile/navigation.ts"))};`,
    loader: "ts", resolveDir: root },
  bundle: true, platform: "node", format: "esm", write: false, jsx: "automatic",
  nodePaths: [path.join(root, "node_modules")],
  plugins: [{ name: "source-owned-styles", setup(builder) {
    builder.onResolve({ filter: /\.css\?inline$/ }, () => ({ path: "styles", namespace: "style" }));
    builder.onLoad({ filter: /.*/, namespace: "style" }, () => ({ contents: 'export default ""', loader: "js" }));
  } }],
});
const current = await import(`data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString("base64")}`);

test("month is the initial calendar and New follows the active tab and finance section", () => {
  globalThis.localStorage = { getItem: () => null };
  assert.equal(current.readPlanningViewPreferences("test-workspace").view, "month");
  assert.equal(current.planningDefaultNewKind("calendar"), "event");
  assert.equal(current.planningDefaultNewKind("plans"), "event");
  assert.equal(current.planningDefaultNewKind("tasks"), "task");
  assert.equal(current.planningDefaultNewKind("finance", "budgets"), "budget");
  assert.equal(current.planningDefaultNewKind("finance", "records"), "record");
  assert.equal(current.planningDefaultNewKind("finance", "overview"), "record");
});

function projection() {
  const filter = { ...current.PLANNING_FINANCE_UNFILTERED,
    range: { start_date: "2026-10-01", end_date: "2026-11-01", time_zone: "Asia/Hong_Kong" } };
  return { change_cursor: 7, filter, record_count: 140, budget_count: 4,
    totals: [{ currency: "CNY", income: "100.00", expense: "25.00", net: "75.00" }],
    categories: [{ category: "food", totals: [{ currency: "CNY", income: "100.00", expense: "25.00", net: "75.00" }] }],
    days: [{ date: "2026-10-03", totals: [{ currency: "CNY", income: "100.00", expense: "25.00", net: "75.00" }] }],
    budget_totals: [{ currency: "CNY", total_limits: "200.00" }],
    budget_categories: [{ category: "food", currency: "CNY", total_limits: "200.00" }],
    budget_periods: [{ date: "2026-10-01", currency: "CNY", total_limits: "200.00" }],
    records: { change_cursor: 7, records: [{ title: "private raw row" }], next_cursor: "next" },
    budgets: { change_cursor: 7, budgets: [], next_cursor: null } };
}

test("pie, bar and line use the same filtered projection without converting financial facts", () => {
  const value = projection();
  assert.deepEqual(current.planningFinanceChartData(value, "records", "pie", "CNY").series,
    [{ label: "支出", amounts: ["25.00"] }]);
  assert.equal(current.planningFinanceChartData(value, "records", "bar", "CNY").series[1].amounts[0], "100.00");
  assert.deepEqual(current.planningFinanceChartData(value, "records", "line", "CNY").labels, ["2026-10-03"]);
  assert.equal(current.planningFinanceChartData(value, "budgets", "line", "CNY").series[0].amounts[0], "200.00");
});

test("analysis is bounded, same-filter and same-cursor, and excludes raw entries", () => {
  const value = projection();
  const message = current.planningFinanceAnalysisText(value, value.filter);
  assert.equal(typeof message, "string");
  assert.ok(message.length <= current.PLANNING_ANALYSIS_MAX_LENGTH);
  assert.ok(!message.includes("private raw row"));
  assert.match(message, /"record_count": 140/);
  assert.match(message, /"records_has_more": true/);
  assert.equal(current.planningFinanceAnalysisText(value, { ...value.filter, category: "different" }), null);
  assert.equal(current.planningFinanceAnalysisText({ ...value, records: { ...value.records, change_cursor: 8 } }, value.filter), null);
  assert.equal(current.planningFinanceAnalysisText({ ...value, totals: [{ currency: "CNY", income: "x".repeat(30_000) }] }, value.filter), null);
});

test("retired purchase and overview navigation reach the combined chart and record page", () => {
  assert.deepEqual(current.normalizePlanningOpenTarget({ view: "finance", financeSection: "purchases" }), { view: "finance", financeSection: "records" });
  assert.deepEqual(current.normalizePlanningOpenTarget({ view: "finance", financeSection: "overview" }), { view: "finance", financeSection: "records" });
  assert.deepEqual(current.normalizePlanningOpenTarget({ finance: { kind: "purchase", entityId: "old-purchase" } }), { view: "finance", financeSection: "records" });
  const target = { finance: { kind: "budget", entityId: "budget-1" } };
  assert.equal(current.normalizePlanningOpenTarget(target), target);
});

test("page analysis is wired only as an explicit host callback, not during mount or refresh", async () => {
  const entry = await readFile(path.join(root, "src/planning-page.ts"), "utf8");
  const mobile = await readFile(path.resolve(root, "../components/planning/mobile/index.tsx"), "utf8");
  assert.match(entry, /onSendAnalysis: async \(text\) => \(await invokeHost\("presentation\.analysis", \{ text \}\)\)\.accepted === true/);
  assert.match(mobile, /onSendAnalysis=\{host\.onSendAnalysis\}/);
  assert.equal((entry.match(/invokeHost\("presentation\.analysis"/g) ?? []).length, 1);
});
