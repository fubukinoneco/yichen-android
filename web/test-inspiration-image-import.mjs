// F1 host-only: exercise the real web entry and transport with a test picker reply.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { inspirationAliases } from "../components/inspiration/build-config.mjs";

const root = path.dirname(fileURLToPath(import.meta.url));
const attachments = JSON.parse(readFileSync(0, "utf8"));
assert.equal(attachments.length, 8);
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE ??
  "playwright");
const bundle = await build({ absWorkingDir: root, stdin: {
  contents: 'import { start } from "./src/inspiration.ts"; window.yichenComponentForeground = true; start(document.getElementById("component"), new URLSearchParams(), 100);',
  resolveDir: root, sourcefile: "image-import-fixture.ts", loader: "ts",
}, outfile: "image-import-fixture.js", bundle: true, platform: "browser", format: "iife",
jsx: "automatic", write: false, nodePaths: [path.join(root, "node_modules")], plugins: [inspirationAliases()] });
const origin = "https://inspiration-image-fixture.invalid";
const files = new Map(bundle.outputFiles.map(file => ["/" + path.basename(file.path), file.text]));
const browser = await chromium.launch({ channel: "msedge", headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 360, height: 800 } });
  page.setDefaultTimeout(10_000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route(/^https?:\/\//, route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === "/") return route.fulfill({
      contentType: "text/html; charset=utf-8",
      headers: { "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; connect-src 'none'" },
      body: '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="icon" href="data:,"><link rel="stylesheet" href="/image-import-fixture.css"><main id="component"></main><script src="/image-import-fixture.js"></script>',
    });
    if (!files.has(url.pathname)) return route.abort();
    return route.fulfill({ body: files.get(url.pathname),
      contentType: url.pathname.endsWith(".css") ? "text/css" : "text/javascript" });
  });
  await page.addInitScript(attachments => {
    let revision = 0;
    const fixture = { pending: null, picks: 0, notices: [], unexpected: [] };
    function respond(id, result) {
      queueMicrotask(() => port.onmessage({ data: JSON.stringify({ id, ok: true, result }) }));
    }
    const port = {
      onmessage: null,
      postMessage(message) {
        const { id, operation, payload } = JSON.parse(message);
        if (operation === "file_picker.select_images") {
          if (fixture.pending !== null || Object.keys(payload).length) throw new Error("unexpected picker request");
          fixture.picks++;
          fixture.pending = id;
        } else if (operation === "scene.status.get" || operation === "scene.status.publish") {
          if (operation === "scene.status.publish") revision++;
          respond(id, { instance: { instance_id: "f1-browser-fixture", revision } });
        } else if (operation === "notification.publish") {
          fixture.notices.push(payload.message);
          respond(id, {});
        } else if (["presentation.header", "presentation.busy"].includes(operation)) {
          respond(id, {});
        } else {
          fixture.unexpected.push(operation);
          throw new Error("unexpected fixture operation");
        }
      },
    };
    window.YichenComponentHost = port;
    window.imageImportFixture = Object.assign(fixture, {
      reply(overflow) {
        if (fixture.pending === null) throw new Error("missing picker request");
        const id = fixture.pending;
        fixture.pending = null;
        respond(id, { attachments: overflow ? [...attachments, attachments[0]] : attachments });
      },
    });
  }, attachments);

  await page.goto(origin);
  const label = "\u989d\u5916\u63d0\u793a\u8bcd\uff08\u53ef\u9009\uff09";
  const editor = page.locator(".ig-rich-editor").filter({ has: page.getByText(label, { exact: true }) });
  const add = editor.getByRole("button", { name: "\u63d2\u5165\u56fe\u7247", exact: true });
  const chips = editor.locator(".ig-media-chip");
  await add.click();
  await page.waitForFunction(() => window.imageImportFixture.pending !== null);
  assert.equal(await add.getAttribute("aria-busy"), "true");
  assert.equal(await chips.count(), 0);
  await page.evaluate(() => window.imageImportFixture.reply(false));
  await page.waitForFunction(label => {
    const editor = [...document.querySelectorAll(".ig-rich-editor")].find(element =>
      element.querySelector(".ig-editor-label")?.textContent.trim() === label);
    const images = [...(editor?.querySelectorAll(".ig-media-chip img") ?? [])];
    return images.length === 8 && new Set(images.map(image => image.currentSrc)).size === 8 && images.every(image =>
      image.complete && image.currentSrc.startsWith("blob:") && image.naturalWidth === 500 && image.naturalHeight === 375 &&
      image.parentElement.dataset.state === "ready" && image.getBoundingClientRect().width > 0);
  }, label);
  const names = attachments.map(item => item.binding.handle.display_name);
  const labels = () => chips.evaluateAll(elements => elements.map(chip =>
    chip.querySelector('button[title="\u79fb\u9664\u56fe\u7247"]').getAttribute("aria-label")));
  const expected = names.map(name => "\u79fb\u9664" + name);
  assert.deepEqual(await labels(), expected);

  await add.click();
  await page.waitForFunction(() => window.imageImportFixture.pending !== null);
  await page.evaluate(() => window.imageImportFixture.reply(true));
  await page.waitForFunction(() => window.imageImportFixture.notices.includes("inspiration.invalid_image_selection"));
  assert.deepEqual(await labels(), expected);
  assert.deepEqual(errors, []);
  const fixture = await page.evaluate(() => ({ picks: window.imageImportFixture.picks,
    unexpected: window.imageImportFixture.unexpected }));
  assert.deepEqual(fixture, { picks: 2, unexpected: [] });
  console.log(JSON.stringify({ decoded: 8, overflow_rejected: true, picker_dispatches: fixture.picks }));
} finally { await browser.close(); }
