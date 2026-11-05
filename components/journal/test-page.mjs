import assert from "node:assert/strict";
import {readFile, mkdir, writeFile} from "node:fs/promises";
import {createRequire} from "node:module";
import {fileURLToPath} from "node:url";
import path from "node:path";

const root = path.dirname(fileURLToPath(import.meta.url));
const project = path.resolve(root, "../..");
const require = createRequire(path.join(project, "web/package.json"));
const {chromium} = require(process.env.PLAYWRIGHT_MODULE ?? "playwright");
const {files} = JSON.parse(await readFile(path.join(root, "dist/materials.json"), "utf8"));
const bridge = await readFile(path.join(project, "app/src/main/assets/components/page-host.js"), "utf8");
const output = path.join(project, "evidence/journal-component-20261016");
await mkdir(output, {recursive:true});
const browser = await chromium.launch({channel:"msedge", headless:true});
const context = await browser.newContext({viewport:{width:360,height:800}});
const errors = [], checks = [];
const origin = "https://journal-a.components.yichen.invalid";
const csp = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'none'; img-src 'none'; font-src 'none'; worker-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
await context.route("**/*", async route => {
  const url = new URL(route.request().url());
  assert.ok(/^journal-[ab]\.components\.yichen\.invalid$/.test(url.host), "no external request");
  const name = url.pathname.replace(/^\/page\//, "");
  const body = url.pathname === "/host/bridge.js" ? bridge : files[name];
  assert.notEqual(body, undefined, `undeclared resource: ${url.pathname}`);
  await route.fulfill({body, contentType:url.pathname.endsWith(".css") ? "text/css" : url.pathname.endsWith(".js") ? "text/javascript" : "text/html", headers:{"Content-Security-Policy":csp}});
});
const page = await context.newPage();
page.on("pageerror", error => errors.push(String(error)));
async function ready(target = page, base = origin) {
  await target.goto(`${base}/page/index.html`);
  await target.waitForFunction(() => !document.getElementById("create").disabled);
}
async function layout(target) {
  assert.ok(await target.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  assert.deepEqual(await target.locator("button,input,textarea").evaluateAll(nodes => nodes.filter(node => node.checkVisibility() && (node.getBoundingClientRect().width < 47.5 || node.getBoundingClientRect().height < 47.5)).map(node => node.id)), []);
}
try {
  await ready();
  await page.locator("#create").click();
  await page.locator("#date").fill("2026-10-16");
  await page.locator("#title").fill("<img src=x onerror=alert(1)>日志标题");
  await page.locator("#body").fill("第一段正文。\n第二段内容，保留换行。");
  await page.locator("#save").click();
  await page.getByText("已保存到当前页面缓存。", {exact:true}).waitFor();
  await ready();
  assert.equal(await page.locator(".entry").count(), 1);
  assert.equal(await page.locator(".entry img").count(), 0);
  await page.locator(".entry").click();
  assert.equal(await page.locator("#body").inputValue(), "第一段正文。\n第二段内容，保留换行。");
  checks.push("real_indexeddb_save_reload_plain_text");
  await page.locator("#body").fill("修改后的日志");
  await page.locator("#back").click();
  await page.locator("#cancel-decision").click();
  assert.equal(await page.locator("#body").inputValue(), "修改后的日志");
  await page.locator("#save").click();
  await page.getByText("已保存到当前页面缓存。", {exact:true}).waitFor();
  await ready(); await page.locator(".entry").click();
  assert.equal(await page.locator("#body").inputValue(), "修改后的日志");
  const isolated = await context.newPage();
  await ready(isolated, "https://journal-b.components.yichen.invalid");
  assert.equal(await isolated.locator(".entry").count(), 0); await isolated.close();
  checks.push("edit_commit_and_origin_isolation");
  await page.evaluate(() => { IDBObjectStore.prototype.put = function() { throw new DOMException("test quota", "QuotaExceededError"); }; });
  await page.locator("#body").fill("保存失败仍保留的正文");
  await page.locator("#save").click();
  await page.locator("#feedback[data-kind=error]").waitFor();
  assert.equal(await page.locator("#body").inputValue(), "保存失败仍保留的正文");
  await ready(); await page.locator(".entry").click();
  assert.equal(await page.locator("#body").inputValue(), "修改后的日志");
  await page.locator("#remove").click(); await page.locator("#cancel-decision").click();
  assert.equal(await page.locator("#editor").isVisible(), true);
  await page.locator("#remove").click(); await page.locator("#confirm-decision").click();
  await page.getByText("日志已删除。", {exact:true}).waitFor();
  await ready(); assert.equal(await page.locator(".entry").count(), 0);
  checks.push("failed_commit_keeps_draft_and_old_record_confirmed_delete");
  await page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => { const r = indexedDB.open("yichen-journal", 1); r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
    await new Promise((resolve, reject) => { const tx = db.transaction("entries", "readwrite"); tx.oncomplete = resolve; tx.onabort = () => reject(tx.error);
      for (let i=0;i<51;i++) tx.objectStore("entries").put({schemaVersion:1,id:`seed-${i}`,date:"2026-10-16",createdAt:i,updatedAt:i,title:"测试记录：" + "长标题".repeat(18),body:"测试正文。".repeat(30)});
    }); db.close();
  });
  await ready(); assert.equal(await page.locator(".entry").count(), 50);
  await page.locator("#more").click();
  await page.waitForFunction(() => document.querySelectorAll(".entry").length === 51);
  assert.equal(await page.locator("#more").isVisible(), false);
  checks.push("bounded_pagination_50_plus_1");
  for (const [width, display] of [[320,100],[360,100],[412,100],[320,150]]) {
    await page.setViewportSize({width,height:844});
    await page.evaluate(value => window.yichenComponent.setDisplayPercent(value), display);
    await page.evaluate(() => window.scrollTo(0,0)); await layout(page);
    await page.screenshot({path:path.join(output, `list-${width}-${display}.png`)});
    await page.locator(".entry").first().click(); await layout(page);
    await page.screenshot({path:path.join(output, `editor-${width}-${display}.png`)});
    await page.locator("#back").click();
  }
  checks.push("portrait_320_360_412_and_150_profile");
  const unavailable = await context.newPage();
  await unavailable.addInitScript(() => { indexedDB.open = () => { throw new DOMException("unavailable", "SecurityError"); }; });
  await unavailable.goto(`${origin}/page/index.html`);
  await unavailable.locator("#feedback[data-kind=error]").waitFor();
  assert.equal(await unavailable.locator("#create").isDisabled(), true);
  await unavailable.close(); checks.push("storage_unavailable_no_false_success");
  assert.deepEqual(errors, []);
  await writeFile(path.join(output, "result.json"), JSON.stringify({checks,errors,evidence:"Browser fixture, not Android device execution"},null,2));
  console.log(JSON.stringify({checks,errors},null,2));
} finally { await context.close(); await browser.close(); }
