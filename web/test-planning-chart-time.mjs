import assert from "node:assert/strict";
import { createRequire } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const root = path.dirname(fileURLToPath(import.meta.url));
const mobile = path.resolve(root, "../components/planning/mobile");
const planning = path.resolve(mobile, "../current/apps/yichen-desktop-ui/src/modules/planning");
const compiled = await build({
  stdin: {
    contents: `export * from ${JSON.stringify(path.join(mobile, "finance-chart-model.ts"))};
      export { PlanningChartYearField } from ${JSON.stringify(path.join(planning, "planning-chart-year-field.tsx"))};
      export { createElement } from "react"; export { renderToStaticMarkup } from "react-dom/server";`,
    resolveDir: root, loader: "tsx",
  },
  bundle: true, packages: "external", jsx: "automatic", platform: "node", format: "cjs", write: false,
});
const compiledModule = { exports: {} };
new Function("require", "module", "exports", compiled.outputFiles[0].text)(createRequire(import.meta.url), compiledModule, compiledModule.exports);
const model = compiledModule.exports;
const timeZone = "Asia/Hong_Kong";
const initial = model.planningChartInitialSelection("2024-02-29");
const base = {
  range: { start_date: "2024-02-01", end_date: "2024-03-01", time_zone: timeZone },
  archive: "all", direction: "expense", effective_currency: null, category: null,
  search: "午餐", min_amount: "2.00", max_amount: "999999999999999999.00",
};
const money = (income, expense, net) => [{ currency: "CNY", income, expense, net }];
function projection(selection, extra = {}) {
  return {
    filter: model.planningChartFilter(base, selection, timeZone),
    chart_granularity: model.planningChartGranularity(selection),
    records: { records: [{ record_id: "PRIVATE_RECORD" }], change_cursor: 9, next_cursor: null },
    budgets: { budgets: [{ title: "PRIVATE_BUDGET" }], change_cursor: 9, next_cursor: null },
    change_cursor: 9, record_count: 2, budget_count: 1,
    totals: money("1.00", "38.00", "-37.00"), categories: [], periods: [], category_periods: [],
    category_metadata: [{ title: "餐饮", color: "#123456", revision: 1 }],
    ...extra,
  };
}

test("year dropdown pages cover every supported historical and future year and retain the selected year", () => {
  const all = new Set();
  for (const range of model.PLANNING_CHART_YEAR_RANGES) {
    const years = model.planningChartYearOptions(range.start, "2024");
    assert.ok(years.includes("2024"));
    assert.ok(years.length <= 101);
    for (const year of years) all.add(year);
  }
  assert.equal(all.size, 8999);
  assert.ok(all.has("1000") && all.has("1924") && all.has("3024") && all.has("9998"));
  assert.ok(!all.has("9999"));
  assert.equal(model.planningChartYearRangeStart("1000"), 1000);
  assert.equal(model.planningChartYearRangeStart("9998"), 9900);
  assert.equal(model.planningChartYearOptions(9900, "9998").at(-1), "9998");
  const html = model.renderToStaticMarkup(model.createElement(model.PlanningChartYearField, { value: "1924", onChange() {} }));
  assert.match(html, /<select aria-label="图表年份范围"/);
  assert.match(html, /<select aria-label="图表年份"/);
  assert.match(html, /<option value="1924" selected="">1924年<\/option>/);
  assert.ok(!html.includes("<input"));
});

test("range and horizontal-axis grouping are distinct: monthly daily, yearly monthly by default or explicitly daily", () => {
  const monthly = { ...initial, meaning: "surplus" };
  assert.equal(model.planningChartGranularity(monthly), "day");
  assert.equal(model.planningChartGranularity({ ...monthly, granularity: "month" }), "day");
  const yearly = { ...monthly, period: "year", granularity: null };
  assert.equal(model.planningChartGranularity(yearly), "month");
  assert.equal(model.planningChartGranularity({ ...yearly, granularity: "day" }), "day");
  assert.deepEqual(model.planningChartRange(yearly, timeZone), { start_date: "2024-01-01", end_date: "2025-01-01", time_zone: timeZone });
  assert.equal(model.planningChartGranularity({ ...yearly, meaning: "composition", granularity: "day" }), "month");
});

test("a composition day anchors a full month daily trend without mutating or forgetting the chosen day", () => {
  const day = { ...initial, period: "day", month: "2026-10" };
  assert.deepEqual(model.planningChartRange(day, timeZone), { start_date: "2024-02-29", end_date: "2024-03-01", time_zone: timeZone });
  for (const meaning of ["surplus", "category"]) {
    const trend = { ...day, meaning, category: "餐饮" };
    assert.equal(model.planningChartPeriod(trend), "month");
    assert.equal(model.planningChartMonth(trend), "2024-02");
    assert.equal(model.planningChartGranularity(trend), "day");
    assert.deepEqual(model.planningChartRange(trend, timeZone), { start_date: "2024-02-01", end_date: "2024-03-01", time_zone: timeZone });
    assert.equal(model.planningSemanticChartData(projection(trend), trend, "CNY").labels.length, 29);
    assert.deepEqual(model.planningChartRange({ ...trend, meaning: "composition" }, timeZone), model.planningChartRange(day, timeZone));
    assert.equal(trend.period, "day");
  }
  assert.equal(model.planningChartRange({ ...day, meaning: "surplus", date: "2024-02-30" }, timeZone), null);
});

test("yearly daily trends use 365 or 366 unique chronological month/day positions and preserve exact negative net", () => {
  const selection = { ...initial, meaning: "surplus", period: "year", granularity: "day" };
  const projected = projection(selection, { periods: [
    { period_start_date: "2024-02-29", totals: money("0.00", "1234567890123456.0100", "-1234567890123456.0100") },
    { period_start_date: "2024-03-01", totals: money("1.00", "0.00", "1.00") },
  ] });
  const data = model.planningSemanticChartData(projected, selection, "CNY");
  assert.equal(data.labels.length, 366);
  assert.equal(new Set(data.labels).size, 366);
  assert.equal(data.labels[0], "1月1日");
  assert.equal(data.labels[59], "2月29日");
  assert.equal(data.labels[60], "3月1日");
  assert.equal(data.labels.at(-1), "12月31日");
  assert.equal(data.series[0].amounts[58], "0");
  assert.equal(data.series[0].amounts[59], "-1234567890123456.0100");
  assert.equal(data.series[0].amounts[60], "1.00");
  const ordinary = { ...selection, year: "2025" };
  assert.equal(model.planningSemanticChartData(projection(ordinary), ordinary, "CNY").labels.length, 365);
  assert.throws(() => model.planningSemanticChartData({ ...projected, filter: { ...projected.filter, range: { ...projected.filter.range, end_date: "2026-01-01" } } }, selection, "CNY"), /display limit/);
});

test("yearly monthly positions remain monthly, while category daily gaps stay null and observed zero stays exact", () => {
  const monthly = { ...initial, meaning: "surplus", period: "year" };
  const monthlyData = model.planningSemanticChartData(projection(monthly, { periods: [
    { period_start_date: "2024-02-01", totals: money("0.00", "38.00", "-38.00") },
  ] }), monthly, "CNY");
  assert.equal(monthlyData.labels.length, 12);
  assert.equal(monthlyData.labels[1], "2月");
  assert.equal(monthlyData.series[0].amounts[1], "-38.00");
  const daily = { ...monthly, meaning: "category", category: "餐饮", granularity: "day" };
  const projected = projection(daily, { category_periods: [
    { category: "餐饮", period_start_date: "2024-02-29", totals: money("0.00", "0.00", "0.00") },
  ] });
  const data = model.planningSemanticChartData(projected, daily, "CNY");
  assert.equal(data.series[0].color, "#123456");
  assert.equal(data.series[0].amounts.filter(value => value !== null).length, 1);
  assert.equal(data.series[0].amounts[58], null);
  assert.equal(data.series[0].amounts[59], "0.00");
  assert.equal(data.series[0].amounts[60], null);
  assert.ok(model.planningSemanticChartData(projected, daily, "USD").series[0].amounts.every(value => value === null));
});

test("AI analysis uses the rendered daily or monthly snapshot and refuses a different granularity, filter or cursor", () => {
  for (const granularity of ["day", "month"]) {
    const selection = { ...initial, meaning: "surplus", period: "year", granularity };
    const projected = projection(selection, { periods: [
      { period_start_date: granularity === "day" ? "2024-02-29" : "2024-02-01", totals: money("0.00", "38.00", "-38.00") },
    ] });
    const data = model.planningSemanticChartData(projected, selection, "CNY");
    const text = model.planningCurrentChartAnalysis(projected, projected.filter, selection, "CNY", data);
    assert.equal(typeof text, "string");
    const snapshot = JSON.parse(text.slice(text.indexOf("\n\n") + 2));
    assert.equal(snapshot.日期.分组, granularity === "day" ? "日" : "月");
    assert.equal(snapshot.日期.开始, "2024-01-01");
    assert.equal(snapshot.日期.结束, "2024-12-31");
    assert.equal(snapshot.数据.length, data.labels.length);
    assert.deepEqual(snapshot.数据.map(value => value.净收支), data.series[0].amounts);
    assert.equal(snapshot.筛选.搜索, "午餐");
    assert.equal(snapshot.筛选.最低金额, "2.00");
    assert.ok(!text.includes("PRIVATE_RECORD") && !text.includes("PRIVATE_BUDGET"));
    assert.equal(model.planningCurrentChartAnalysis({ ...projected, chart_granularity: granularity === "day" ? "month" : "day" }, projected.filter, selection, "CNY", data), null);
    assert.equal(model.planningCurrentChartAnalysis(projected, { ...projected.filter, search: null }, selection, "CNY", data), null);
    assert.equal(model.planningCurrentChartAnalysis({ ...projected, records: { ...projected.records, change_cursor: 10 } }, projected.filter, selection, "CNY", data), null);
  }
});

test("composition keeps exact category amounts, saved colors and independent currencies with the year picker", () => {
  const selection = { ...initial, period: "year", granularity: "day" };
  const projected = projection(selection, { categories: [
    { category: "餐饮", totals: money("0.00", "38.0100", "-38.0100") },
  ] });
  const data = model.planningSemanticChartData(projected, selection, "CNY");
  assert.deepEqual(data.labels, ["餐饮"]);
  assert.deepEqual(data.colors, ["#123456"]);
  assert.deepEqual(data.series[0].amounts, ["38.0100"]);
  assert.deepEqual(model.planningSemanticChartData(projected, selection, "USD").labels, []);
});
