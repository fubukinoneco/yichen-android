import assert from "node:assert/strict";
import { build } from "esbuild";
import { mkdir, writeFile, readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { inspirationAliases } from "../components/inspiration/build-config.mjs";

const root = path.dirname(fileURLToPath(import.meta.url));
const output = path.resolve(root, "../evidence/inspiration-portrait-20261016");
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
await mkdir(output, { recursive: true });
const bundle = await build({ absWorkingDir: root, entryPoints: ["tests/inspiration-ui-fixture.tsx"], outfile: "fixture.js",
  bundle: true, platform: "browser", format: "iife", jsx: "automatic", write: false,
  nodePaths: [path.join(root, "node_modules")], plugins: [inspirationAliases()] });
const fixture = path.join(output, "fixture.html");
await writeFile(fixture, `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>html,body,#fixture{margin:0;width:100%;min-height:100%;}body{font-family:system-ui,sans-serif}.fixture-native-header{display:flex;align-items:center;gap:2px;min-height:48px;padding:0 8px;border-bottom:1px solid #d7dde0;box-sizing:border-box}.fixture-native-header h1{margin:0;font-size:17px}.fixture-native-header nav{display:flex;flex:1;min-width:0;overflow-x:auto}.fixture-native-header button{flex-shrink:0;min-width:48px;min-height:48px;border:0;background:transparent;color:#147b67;font-size:14px}.fixture-native-header button[aria-pressed=true]{font-weight:bold;border-bottom:2px solid #147b67}${bundle.outputFiles.find(file => file.path.endsWith(".css")).text}</style><div id="fixture"></div><script>${bundle.outputFiles.find(file => file.path.endsWith(".js")).text.replaceAll("</script", "<\\/script")}</script></html>`);
const url = pathToFileURL(fixture).href;
const browser = await chromium.launch({ channel: "msedge", headless: true });
const checks = [];
const failures = [];
async function layout(page) {
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "whole page must not scroll horizontally");
  const small = await page.locator(".ig-mobile-root :is(button,input:not([type=checkbox]),select,textarea,summary)").evaluateAll(elements => elements.filter(element => {
    const rect = element.getBoundingClientRect();
    return element.checkVisibility() && (rect.width < 47.5 || rect.height < 47.5);
  }).map(element => ({ tag: element.tagName, label: element.getAttribute("aria-label") || element.textContent.slice(0, 30), width: element.getBoundingClientRect().width, height: element.getBoundingClientRect().height })));
  assert.deepEqual(small, [], "visible controls retain 48px touch targets");
}
try {
  for (const [width, display] of process.argv.includes("--interactions") ? [] : [[320, 100], [360, 100], [412, 100], [320, 150]]) {
    const page = await browser.newPage({ viewport: { width, height: 844 }, reducedMotion: "reduce" });
    page.on("pageerror", error => failures.push(String(error)));
    for (const stage of ["setup", "results", "combine"]) {
      await page.goto(`${url}?stage=${stage}&display=${display}&long=true`);
      await page.locator(".ig-shell").waitFor();
      await layout(page);
      assert.equal(await page.getByRole("tabpanel").count(), 1);
      if (stage === "results") {
        assert.equal(await page.locator(".ig-result-entry").count(), 6);
        assert.equal(await page.locator(".ig-result-entry[open] table tbody tr").count(), 13);
        assert.equal(await page.locator(".ig-result-entry[open] table thead th").count(), 2);
        const columns = await page.locator(".ig-result-entry[open] table thead th").evaluateAll(elements => elements.map(element => element.getBoundingClientRect().width));
        assert.ok(columns[0] >= 79 && columns[0] <= 113 && columns[1] > columns[0]);
        assert.match(await page.locator(".ig-result-entry[open] table tbody td").first().textContent(), /长内容测试/);
        assert.equal(await page.locator(".ig-table-scroll").count(), 0);
      }
      if (stage === "combine") {
        assert.equal(await page.locator(".ig-combined-text").count(), 6);
        assert.equal(await page.locator(".ig-combined-item textarea").count(), 0);
        assert.match(await page.locator(".ig-combined-text").first().textContent(), /末尾标记-0-0/);
      }
      await page.screenshot({ path: path.join(output, `${stage}-${width}-${display}.png`), fullPage: stage === "setup" });
    }
    checks.push(`portrait_full_content_two_column_${width}_profile_${display}`);
    await page.close();
  }
  const page = await browser.newPage({ viewport: { width: 360, height: 800 } });
  page.on("pageerror", error => failures.push(String(error)));
  await page.goto(`${url}?stage=setup`);
  await page.getByRole("combobox", { name: "当前模板", exact: true }).waitFor();
  assert.equal(await page.locator(".ig-fields-panel").getAttribute("open"), null);
  await page.getByLabel("模板工具", { exact: true }).click();
  await page.getByRole("button", { name: "复制当前模板", exact: true }).click();
  assert.equal(await page.getByRole("combobox", { name: "当前模板", exact: true }).locator("option").count(), 2);
  await page.getByLabel("模板工具", { exact: true }).click();
  await page.getByRole("button", { name: "删除当前模板", exact: true }).click();
  await page.getByRole("button", { name: "取消", exact: true }).click();
  assert.equal(await page.getByRole("combobox", { name: "当前模板", exact: true }).locator("option").count(), 2);
  await page.getByLabel("模板工具", { exact: true }).click();
  await page.getByRole("button", { name: "保存模板", exact: true }).click();
  assert.equal(await page.evaluate(() => window.inspirationFixture.getViewState().draft.template_revision), 2);
  await page.getByLabel("模板工具", { exact: true }).click();
  await page.getByRole("button", { name: "删除当前模板", exact: true }).click();
  await page.getByRole("button", { name: "确认删除", exact: true }).click();
  assert.equal(await page.getByRole("combobox", { name: "当前模板", exact: true }).locator("option").count(), 1);
  checks.push("template_copy_save_delete_confirm_cancel_real_state");

  await page.goto(`${url}?stage=setup&state=attachment`);
  await page.getByText("旧图片需重新附加后才能提交", { exact: true }).waitFor();
  assert.equal(await page.locator(".ig-fields-panel[open]").count(), 1);
  const attachment = await page.evaluate(() => JSON.stringify(window.inspirationFixture.getViewState().draft.fields[0].explanation));
  await page.getByRole("button", { name: "重新附加图片", exact: true }).click();
  assert.equal(await page.evaluate(() => JSON.stringify(window.inspirationFixture.getViewState().draft.fields[0].explanation)), attachment);
  await layout(page);
  checks.push("invalid_attachment_auto_expand_picker_cancel_keeps_draft");

  await page.goto(`${url}?stage=results&state=empty&host=native`);
  await page.getByText("还没有生成记录", { exact: true }).waitFor();
  assert.equal(await page.getByRole("tablist", { name: "组件页面" }).count(), 0);
  assert.equal(await page.evaluate(() => window.inspirationFixture.presentation.setStage("combine")), false);
  await page.getByRole("button", { name: "模板设置", exact: true }).click();
  await page.getByRole("combobox", { name: "当前模板", exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.inspirationFixture.getViewState().stage), "setup");
  await page.getByRole("button", { name: "生成 1 轮", exact: true }).click();
  await page.waitForFunction(() => window.inspirationFixture.controller.getSnapshot().session?.phase === "completed_with_failures");
  assert.equal(await page.evaluate(() => window.inspirationFixture.getViewState().stage), "results");
  assert.ok(await page.evaluate(() => window.inspirationFixture.calls.some(call => call.operation === "workbench.task.submit")));
  checks.push("native_replica_stage_single_source_empty_combine_guard_real_launch_failure");

  await page.goto(`${url}?stage=results&state=running`);
  await page.getByRole("button", { name: "停止生成", exact: true }).click();
  await page.getByText("还没有生成记录", { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.inspirationFixture.controller.getSnapshot().session), null);
  checks.push("running_status_real_stop_preserves_original_reset_contract");
  await page.goto(`${url}?stage=results&state=error`);
  await page.getByRole("alert").waitFor();
  assert.equal(await page.locator(".status-completed_with_failures").textContent(), "已结束，有失败");
  await layout(page);
  checks.push("validation_error_visible_distinct_status");

  await page.goto(`${url}?stage=results&state=history`);
  await page.getByText("单条历史", { exact: true }).waitFor();
  assert.equal(await page.locator("[data-result-key^='row-history:']").count(), 1);
  await page.getByRole("button", { name: "否决并重生", exact: true }).first().click();
  await page.waitForFunction(() => window.inspirationFixture.controller.getSnapshot().session?.phase === "completed_with_failures");
  assert.ok(await page.evaluate(() => window.inspirationFixture.calls.some(call => call.operation === "workbench.task.submit")));
  checks.push("stable_history_and_real_single_row_regeneration_original_failure_cleanup");
  await page.goto(`${url}?stage=results`);
  await page.getByRole("button", { name: "否决本轮并重生", exact: true }).click();
  await page.waitForFunction(() => window.inspirationFixture.controller.getSnapshot().session?.phase === "completed_with_failures");
  assert.ok(await page.evaluate(() => window.inspirationFixture.calls.some(call => call.operation === "workbench.task.submit")));
  checks.push("real_round_regeneration_original_failure_cleanup");

  await page.goto(`${url}?stage=combine&rounds=9`);
  await page.getByRole("button", { name: "保存 TXT", exact: true }).waitFor();
  assert.equal(await page.locator(".ig-combined-text").count(), 50);
  const before = await page.evaluate(() => JSON.stringify(window.inspirationFixture.controller.getSnapshot()));
  await page.getByRole("button", { name: "保存 TXT", exact: true }).click();
  await page.waitForFunction(() => window.inspirationFixture.calls.some(call => call.operation === "file_export.save_text"));
  assert.equal(await page.evaluate(() => window.inspirationFixture.getExported()), 0);
  assert.equal(await page.evaluate(() => JSON.stringify(window.inspirationFixture.controller.getSnapshot())), before);
  await page.evaluate(() => window.inspirationFixture.setCancelSave(false));
  await page.getByRole("button", { name: "保存 TXT", exact: true }).click();
  await page.getByText("已保存：测试灵感.txt", { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.inspirationFixture.getExported()), 1);
  const exported = await page.evaluate(() => window.inspirationFixture.calls.filter(call => call.operation === "file_export.save_text").at(-1).payload.text);
  assert.match(exported, /末尾标记-8-5/);
  await page.getByRole("button", { name: "下一页", exact: true }).click();
  assert.equal(await page.locator(".ig-combined-text").count(), 4);
  await page.getByRole("button", { name: "复制组合结果", exact: true }).click();
  await page.getByText("已复制组合结果", { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.inspirationFixture.calls.find(call => call.operation === "clipboard.write_text").payload.text), exported);
  checks.push("pagination_54_rows_export_all_cancel_unchanged_copy_all");
  assert.deepEqual(failures, []);
  await page.close();

  const native = await readFile(path.resolve(root, "../app/src/main/java/com/yichen/android/ComponentWebSurface.kt"), "utf8");
  assert.ok(native.indexOf('if (authoredPage != null)', native.indexOf('private fun dispatch')) < native.indexOf('operation == "presentation.header" && module == "inspiration"'));
  assert.match(native, /mode != "page" \|\| host == null \|\| scope == null \|\| !appForeground/);
  assert.match(native, /!view\.isAttachedToWindow \|\| !view\.isShown/);
  assert.match(native, /inspirationHeaderScope == currentScope\(\)/);
  assert.match(native, /yichenComponent\?\.setStage\?\./);
  checks.push("native_source_header_scope_identity_and_authored_page_boundary");
  await writeFile(path.join(output, "report.json"), JSON.stringify({ passed: true, coverage: "browser_real_android_owned_view_and_native_source_contract_not_device_execution", checks }, null, 2));
  console.log(JSON.stringify({ passed: true, checks, evidence: output }, null, 2));
} finally { await browser.close(); }
