import assert from "node:assert/strict";
import { build } from "esbuild";
import { mkdir, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { planningBackOverlay } from "./planning-back-overlay.mjs";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const root = path.dirname(fileURLToPath(import.meta.url));
const output = path.resolve(root, "../evidence/planning-budget-ui-20261016");
await mkdir(output, { recursive: true });
const result = await build({ absWorkingDir: root, entryPoints: ["tests/planning-mobile-fixture.tsx"], outfile: "fixture.js", bundle: true, platform: "browser", format: "iife", jsx: "automatic", write: false, nodePaths: [path.join(root, "node_modules")], plugins: [planningBackOverlay(root)] });
const script = result.outputFiles.find(value => value.path.endsWith(".js")).text;
const css = result.outputFiles.find(value => value.path.endsWith(".css")).text;
const fixture = path.join(output, "fixture.html");
await writeFile(fixture, `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body,#fixture{margin:0;height:100%;font-family:system-ui,sans-serif}.fixture-shell{display:flex;flex-direction:column;height:100dvh}.fixture-shell>.planning-page{flex:1;min-height:0}.fixture-native-header{display:flex;align-items:center;gap:4px;min-height:48px;padding:0 8px;border-bottom:1px solid #e0e6e8}.fixture-native-header h1{flex:1;font-size:17px;margin:0}.fixture-native-header button{width:44px;height:44px;border:0;background:transparent}${css}</style><div id="fixture"></div><script>${script.replaceAll("</script", "<\\/script")}</script></html>`);
const browser = await chromium.launch({ channel: "msedge", headless: true });
const checks = [];
try {
  for (const [width, display] of [[320, 100], [390, 100], [320, 150], [800, 100]]) {
    const page = await browser.newPage({ viewport: { width, height: 850 }, deviceScaleFactor: 1, reducedMotion: "reduce" });
    const errors = [];
    page.on("pageerror", error => errors.push(String(error)));
    await page.goto(`${pathToFileURL(fixture).href}?dataset=budgets&display=${display}#finance`);
    await page.getByRole("group", { name: "财务视图", exact: true }).getByRole("button", { name: "预算", exact: true }).click();
    const summary = page.getByRole("region", { name: "预算分配汇总", exact: true });
    await summary.getByText("未设置总预算", { exact: true }).waitFor();
    assert.equal(await summary.locator(".is-allocated dd").textContent(), "CNY 500.00");
    assert.equal(await summary.locator("dt small").count(), 0);
    assert.equal(await page.getByRole("combobox", { name: "预算时间范围", exact: true }).inputValue(), "month");
    assert.equal(await page.locator(".planning-budget-record-list li").count(), 2);
    assert.equal(await page.locator(".planning-budget-record-list .planning-category-badge").count(), 1, "matching title/category must not be duplicated");
    await summary.getByRole("button", { name: "每月总预算", exact: true }).click();
    await summary.getByRole("textbox", { name: "每月默认预算", exact: true }).fill("1000");
    await summary.getByRole("button", { name: "保存每月预算", exact: true }).click();
    await page.waitForFunction(() => document.querySelector(".planning-budget-metrics .is-total dd")?.textContent === "CNY 1000.00");
    assert.equal(await summary.locator(".is-remaining dd").textContent(), "CNY 500.00");
    assert.equal(await summary.locator(".is-remaining dt small").textContent(), "50.00%");
    assert.equal(await page.evaluate(() => window.planningFixture.budgetWrites.length), 1);
    assert.ok(await summary.locator(".is-actual dd").textContent() !== "CNY 0.00", "actual spending is a separate metric");
    assert.ok(await page.evaluate(() => {
      const summary = document.querySelector(".planning-budget-summary").getBoundingClientRect();
      const details = document.querySelector(".planning-budget-details").getBoundingClientRect();
      return summary.bottom <= details.top && document.documentElement.scrollWidth <= innerWidth + 1 &&
        [...document.querySelectorAll(".planning-budget-metrics > div")].every(value => value.scrollWidth <= value.clientWidth + 1);
    }));
    await page.screenshot({ path: path.join(output, `budget-${width}-${display}.png`), fullPage: true });
    await page.getByRole("combobox", { name: "预算时间范围", exact: true }).selectOption("custom");
    await page.getByLabel("预算结束日期", { exact: true }).fill("2026-10-15");
    await page.waitForFunction(() => document.querySelector(".planning-budget-metrics .is-total dd")?.textContent === "CNY 483.87");
    assert.equal(await summary.locator(".is-allocated dd").textContent(), "CNY 241.94");
    assert.equal(await summary.locator(".is-remaining dd").textContent(), "CNY 241.93");
    await page.getByRole("combobox", { name: "预算时间范围", exact: true }).selectOption("year");
    await page.getByRole("combobox", { name: "预算年份", exact: true }).selectOption("2026");
    await page.waitForFunction(() => document.querySelector(".planning-budget-metrics .is-total dd")?.textContent === "CNY 12000.00");
    await page.getByRole("button", { name: "筛选预算", exact: true }).click();
    await page.getByRole("searchbox", { name: "搜索预算", exact: true }).fill("通勤");
    await page.locator(".planning-budget-filters").getByRole("button", { name: "筛选", exact: true }).click();
    await page.waitForFunction(() => document.querySelectorAll(".planning-budget-record-list li").length === 1);
    assert.equal(await page.getByRole("searchbox", { name: "搜索预算", exact: true }).count(), 0);
    assert.equal(await page.locator(".planning-budget-record-list strong").first().textContent(), "通勤交通");
    checks.push(`budget_unset_percent_save_range_and_list_${width}_${display}`);
    assert.deepEqual(errors, []);
    await page.close();
  }

  const page = await browser.newPage({ viewport: { width: 320, height: 850 }, reducedMotion: "reduce" });
  await page.goto(`${pathToFileURL(fixture).href}?dataset=edge#finance`);
  await page.getByRole("combobox", { name: "图表时间范围", exact: true }).selectOption("year");
  await page.getByRole("combobox", { name: "图表年份", exact: true }).selectOption("2026");
  assert.equal(await page.getByRole("spinbutton", { name: "图表年份", exact: true }).count(), 0);
  await page.getByRole("button", { name: "盈余趋势", exact: true }).click();
  await page.getByRole("group", { name: "趋势横坐标", exact: true }).getByRole("button", { name: "按日", exact: true }).click();
  await page.waitForFunction(() => window.planningFixture.chart()?.data.labels.length === 365);
  await page.getByRole("button", { name: "分类趋势", exact: true }).click();
  await page.getByRole("combobox", { name: "图表分类", exact: true }).selectOption("餐饮");
  await page.waitForFunction(() => window.planningFixture.chart()?.data.labels.length === 365 && window.planningFixture.chart()?.data.datasets[0]?.data.some(value => value !== null));
  const pixels = await page.locator("canvas").evaluate(canvas => { const data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data; let count = 0; for (let i = 3; i < data.length; i += 4) if (data[i]) count++; return count; });
  assert.ok(pixels > 100);
  await page.getByRole("button", { name: "让 AI 分析当前图表", exact: true }).click();
  await page.waitForFunction(() => window.planningFixture.analysis.length === 1);
  assert.ok(await page.evaluate(() => window.planningFixture.analysis[0].includes('"分组": "日"')));
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  await page.screenshot({ path: path.join(output, "category-daily-320.png"), fullPage: true });
  checks.push("year_select_and_daily_surplus_category_canvas_and_analysis");
  await page.close();
  const report = { passed: true, checks, synthetic_only: true, device_execution: false, domain_arithmetic_proven: false, network_calls: 0, model_calls: 0 };
  await writeFile(path.join(output, "report.json"), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report));
} finally {
  await browser.close();
}
