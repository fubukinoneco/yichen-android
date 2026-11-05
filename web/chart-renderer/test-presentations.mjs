import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const output = path.resolve(process.env.CHART_TEST_OUTPUT || path.join(root, 'evidence/chart-presentations-0173'));
const assets = path.join(root, 'app/src/main/assets/chart_renderer');
const { chromium } = createRequire(process.env.CHART_TOOLKIT_PLAYWRIGHT_PACKAGE || new URL('../package.json', import.meta.url))('playwright');
const browser = await chromium.launch({ headless: true, executablePath: process.env.CHART_TOOLKIT_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 });
const origin = 'https://chart-renderer.yichen.invalid/assets/chart_renderer/';
const allowed = new Set(['index.html', 'renderer.js', 'vega.min.js', 'vega-lite.min.js', 'vega-embed.min.js']);
const report = { platform: 'Host Chromium; not Android device evidence', passed: false, renders: [], rejected: [], externalRequests: [], browserErrors: [] };
await context.route('**/*', async (route) => {
  const url = route.request().url(), file = url.startsWith(origin) ? url.slice(origin.length) : '';
  if (!allowed.has(file)) { report.externalRequests.push(url); await route.abort(); return; }
  await route.fulfill({ status: 200, contentType: file.endsWith('.html') ? 'text/html; charset=utf-8' : 'text/javascript; charset=utf-8', body: await readFile(path.join(assets, file)) });
});
await mkdir(output, { recursive: true });
const page = await context.newPage();
page.on('pageerror', (error) => report.browserErrors.push(error.message));
const sample = async (type) => JSON.parse(await readFile(path.join(root, `app/src/androidTest/assets/charts/examples/${type}.json`), 'utf8'));
const clone = (value) => structuredClone(value);

async function render(name, input, expectedPages = 1) {
  const result = await page.evaluate(async (value) => window.yichenChart.render(value), input);
  assert.equal(result.page_count, expectedPages, name);
  const observedText = [], observedRows = [], sizes = [];
  for (let index = 0; index < result.page_count; index++) {
    const measured = await page.evaluate((index) => {
      const size = window.yichenChart.page(index), root = document.querySelector('#chart-capture'), current = root.querySelector('.presentation-page:not([hidden])');
      const rect = root.getBoundingClientRect(), plot = document.querySelector('#chart-content').getBoundingClientRect();
      return { ...size, x: rect.x, y: rect.y, scrollWidth: root.scrollWidth, scrollHeight: root.scrollHeight,
        source: [...current.querySelectorAll('[data-source-ref]')].map((node) => ({ id: node.dataset.sourceRef, text: node.textContent })),
        locators: [...current.querySelectorAll('.source-locator')].map((node) => ({ kind: node.dataset.locatorKind, text: node.textContent })),
        rows: [...current.querySelectorAll('tbody tr')].map((node) => ({ id: node.dataset.rowId, cells: [...node.children].map((cell) => cell.textContent) })),
        headers: [...current.querySelectorAll('thead th')].map((node) => node.textContent),
        plot: { x: plot.x, y: plot.y, width: plot.width, height: plot.height },
        background: getComputedStyle(current).backgroundColor, images: current.querySelectorAll('img,svg,canvas').length };
    }, index);
    assert.equal(measured.x, 0); assert.equal(measured.y, 0);
    assert.ok(measured.width <= 3200 && measured.height <= 12000 && measured.width * measured.height <= 8_000_000);
    assert.ok(measured.scrollWidth <= measured.width + 1 && measured.scrollHeight <= measured.height + 1);
    assert.equal(measured.background, 'rgb(255, 255, 255)'); assert.equal(measured.images, 0);
    observedText.push(...measured.source); observedRows.push(...measured.rows);
    if (input.type === 'table') assert.equal(measured.headers.length, input.data.columns.length);
    const png = await page.locator('#chart-capture').screenshot({ path: path.join(output, `${name}-${index + 1}.png`), timeout: 20000, animations: 'disabled' });
    const pixels = await page.evaluate(async (base64) => {
      const image = new Image(); image.src = 'data:image/png;base64,' + base64; await image.decode();
      const canvas = document.createElement('canvas'); canvas.width = image.width; canvas.height = image.height;
      const ctx = canvas.getContext('2d', { willReadFrequently: true }); ctx.drawImage(image, 0, 0);
      const data = ctx.getImageData(0, 0, image.width, image.height).data; let ink = 0, count = 0; const colors = new Set();
      for (let n = 0; n < data.length; n += 4 * 11) { count++; if (Math.min(data[n], data[n + 1], data[n + 2]) < 210) ink++; colors.add((data[n] >> 4) + ',' + (data[n + 1] >> 4) + ',' + (data[n + 2] >> 4)); }
      return { width: image.width, height: image.height, inkRatio: ink / count, colors: colors.size };
    }, png.toString('base64'));
    assert.equal(pixels.width, measured.width); assert.equal(pixels.height, measured.height);
    assert.ok(png.length <= 8 * 1024 * 1024 && pixels.inkRatio > .001 && pixels.colors >= 4, `${name}: nonblank readable raster`);
    sizes.push({ width: measured.width, height: measured.height, pngBytes: png.length, pixels, locators: measured.locators });
  }
  if (input.type.startsWith('text_')) assert.deepEqual(observedText, input.data.document.paragraphs.map(({ id, text }) => ({ id, text })), `${name}: every original paragraph exactly once, unchanged, in reading order`);
  if (input.type === 'table') assert.deepEqual(observedRows, input.data.rows.map(({ id, cells }) => ({ id, cells: cells.map((cell) => cell === null ? '' : String(cell)) })), `${name}: exact cells, null stays blank`);
  report.renders.push({ name, pageCount: result.page_count, sizes });
  return sizes;
}

async function reject(name, input, code, minIssues = 0) {
  const result = await page.evaluate(async (value) => {
    try { await window.yichenChart.render(value); return { accepted: true }; }
    catch (error) { return { accepted: false, code: error.code, issues: error.details?.issues ?? [] }; }
  }, input);
  assert.equal(result.accepted, false, name); assert.equal(result.code, code, name); assert.ok(result.issues.length >= minIssues, name);
  assert.equal(await page.locator('#chart-capture').evaluate((node) => node.children.length), 0, 'failed render clears every stale image');
  report.rejected.push({ name, ...result });
}

function longReading(base, count) {
  const value = clone(base); value.data = { locator_kind: 'paragraph', document: { paragraphs: [{ id: 'title', text: '完整长章：按自然段续页' }] }, title_ref: 'title', sections: [{ id: 'long', paragraphs: [] }] };
  for (let index = 0; index < count; index++) {
    const id = 'paragraph_' + index;
    value.data.document.paragraphs.push({ id, text: `原段落 ${index + 1}：` + '这是已经整理的原样论述，保留理由、条件与未知。'.repeat(5), locator: { kind: 'paragraph', start: index + 1, end: index + 1, source_ref: 'synthetic-article:' + (index + 1) } });
    value.data.sections[0].paragraphs.push({ ref: id });
  }
  value.data.sections[0].locator_ref = 'paragraph_0';
  return value;
}

try {
  await page.goto(origin + 'index.html', { waitUntil: 'load' });
  const custom = await sample('text_custom'), reading = await sample('text_reading'), table = await sample('table');
  const small = await render('custom-desktop', custom);
  await render('reading-time', reading); await render('table-exact', table);
  await page.setViewportSize({ width: 390, height: 844 });
  assert.deepEqual((await render('custom-mobile-viewport', custom)).map(({ width, height }) => ({ width, height })), small.map(({ width, height }) => ({ width, height })));
  const article = clone(reading); article.data.locator_kind = 'paragraph';
  article.data.document.paragraphs.forEach((p, index) => { if (p.locator) p.locator = { kind: 'paragraph', start: index + 1, end: index + 2, source_ref: `synthetic-article:${index + 1}-${index + 2}` }; });
  const articleResult = await render('reading-article', article);
  assert.ok(articleResult.flatMap((x) => x.locators).every((x) => x.kind === 'paragraph' && x.text.includes('段') && !x.text.includes(':')));
  const noLocator = clone(reading);
  noLocator.data.document.paragraphs.forEach((p) => delete p.locator); noLocator.data.sections.forEach((s) => delete s.locator_ref);
  assert.deepEqual((await render('reading-no-invented-time', noLocator)).flatMap((x) => x.locators), []);
  await render('reading-one-long-image', longReading(reading, 28));
  await page.evaluate(async (value) => window.yichenChart.render(value), reading);
  const fileSplit = await page.evaluate(() => window.yichenChart.splitForFileLimit());
  assert.equal(fileSplit.page_count, 2, 'Measured PNG overflow has a fixed two-page fallback without a new model call');
  const fileText = [];
  for (let index = 0; index < fileSplit.page_count; index++) fileText.push(...await page.evaluate((index) => {
    window.yichenChart.page(index);
    return [...document.querySelector('.presentation-page:not([hidden])').querySelectorAll('[data-source-ref]')].map((node) => ({ id: node.dataset.sourceRef, text: node.textContent }));
  }, index));
  assert.deepEqual(fileText, reading.data.document.paragraphs.map(({ id, text }) => ({ id, text })));
  report.fileLimitFallback = { pages: fileSplit.page_count, preservesAllText: true, evidence: 'Browser fallback mechanism; a real >8MiB Android text PNG is not fabricated' };
  await render('reading-natural-two-pages', longReading(reading, 75), 2);
  await reject('reading-more-than-two', longReading(reading, 200), 'presentation/page-limit');
  const longTable = clone(table); longTable.data.rows = Array.from({ length: 150 }, (_, index) => ({ id: 'row_' + index, cells: [`原始标识 ${index + 1}`, index === 1 ? null : String(index) + '.00', '单元格内容保持原样；整行换页，不裁字。'] }));
  await render('table-whole-row-two-pages', longTable, 2);
  const tooLongTable = clone(longTable); tooLongTable.data.rows = Array.from({ length: 500 }, (_, index) => ({ ...clone(longTable.data.rows[0]), id: 'row_' + index }));
  await reject('table-more-than-two', tooLongTable, 'presentation/page-limit');
  const overflow = clone(custom); overflow.data.blocks[0].height = 15; overflow.data.blocks[1].height = 15;
  await reject('all-measured-block-overflow', overflow, 'presentation/overflow', 2);
  const invalid = clone(custom); invalid.data.blocks[1].x = 950; invalid.data.blocks[2].y = 0; invalid.data.blocks[3].refs = ['title']; invalid.data.blocks[4].font_size = 4;
  await reject('whole-draft-structural-errors', invalid, 'presentation/invalid', 4);
  const reverse = clone(reading); reverse.data.document.paragraphs[5].locator.start = 0; reverse.data.document.paragraphs[3].locator.start = 10;
  await reject('backwards-time', reverse, 'presentation/invalid');
  const fakeTime = clone(article); fakeTime.data.document.paragraphs[3].locator.kind = 'time';
  await reject('article-time-kind-mismatch', fakeTime, 'presentation/invalid');
  const unsafe = clone(table); unsafe.data.rows[3].cells[1] = 9007199254740993;
  await reject('unsafe-number-needs-string', unsafe, 'presentation/invalid');
  const injection = clone(custom); injection.data.document.paragraphs[3].text = '<img src="https://bad.invalid/x" onerror="window.injected=1">\n符号 * 与 ** 保持原样，不猜格式。';
  await render('literal-markup-and-symbols', injection);
  assert.equal(await page.evaluate(() => window.injected), undefined);
  assert.deepEqual(report.externalRequests, []); assert.deepEqual(report.browserErrors, []);
  report.passed = true;
} catch (error) {
  report.error = { message: error.message, stack: error.stack }; throw error;
} finally {
  await writeFile(path.join(output, 'result.json'), JSON.stringify(report, null, 2) + '\n');
  await context.close(); await browser.close();
}
