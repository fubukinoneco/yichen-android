import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const assets = path.join(root, 'app/src/main/assets/chart_renderer');
const fixtures = path.join(root, 'third_party/data_chart_design/prototype/fixtures-v2');
const output = path.resolve(process.env.CHART_TEST_OUTPUT || path.join(root, 'evidence/chart-browser-20261027'));
const packagePath = process.env.CHART_TOOLKIT_PLAYWRIGHT_PACKAGE || new URL('../package.json', import.meta.url);
const { chromium } = createRequire(packagePath)('playwright');
const types = (process.env.CHART_TEST_TYPES || 'architecture,workflow,sequence,dataflow,lifecycle,erd,class,tree,timeline,waterfall,mindmap,line,bar,pie').split(',');
const browser = await chromium.launch({ headless: true, executablePath: process.env.CHART_TOOLKIT_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
const context = await browser.newContext({ viewport: { width: 3200, height: 1200 }, deviceScaleFactor: 1, colorScheme: 'light', reducedMotion: 'reduce' });
const unexpected = [], browserErrors = [], consoleErrors = [];
const origin = 'https://chart-renderer.yichen.invalid/assets/chart_renderer/';
const allowed = new Set(['index.html', 'renderer.js', 'vega.min.js', 'vega-lite.min.js', 'vega-embed.min.js']);
await context.route('**/*', async (route) => {
  const url = route.request().url();
  const filename = url.startsWith(origin) ? url.slice(origin.length) : '';
  if (!allowed.has(filename)) { unexpected.push(url); await route.abort(); return; }
  await route.fulfill({ status: 200, contentType: filename.endsWith('.html') ? 'text/html; charset=utf-8' : 'text/javascript; charset=utf-8', body: await readFile(path.join(assets, filename)) });
});
const page = await context.newPage();
page.on('pageerror', (error) => browserErrors.push(error.message));
page.on('console', (message) => { if (message.type() === 'error') consoleErrors.push(message.text()); });
const report = { schema_version: 1, platform: 'host Chromium only; not Android device evidence', passed: false, renders: [], negative: [], externalRequests: unexpected, browserErrors, consoleErrors };
const fixture = async (type) => JSON.parse(await readFile(path.join(fixtures, `${type}.json`), 'utf8'));
await mkdir(output, { recursive: true });

async function reject(name, input, expected) {
  const result = await page.evaluate(async (registration) => {
    try { await window.yichenChart.render(registration); return { ok: true }; }
    catch (error) { return { ok: false, code: error.code || '', message: error.message, diagnostics: error.archifyDiagnostics || error.details?.diagnostics || [] }; }
  }, input);
  assert.equal(result.ok, false, `${name} must reject`);
  if (expected) assert.match([result.code, result.message, ...result.diagnostics.map((entry) => entry.code)].join(' '), expected, name);
  const empty = await page.locator('#chart-capture').evaluate((element) => element.children.length === 0);
  assert.equal(empty, true, `${name} must not leave a stale successful image`);
  report.negative.push({ name, ...result });
}

try {
  await page.goto(origin + 'index.html', { waitUntil: 'load' });
  await page.waitForFunction(() => typeof window.yichenChart?.render === 'function');
  for (const type of types) {
    const input = await fixture(type);
    const result = await page.evaluate(async (registration) => {
      const size = await window.yichenChart.render(registration);
      const capture = document.querySelector('#chart-capture');
      const article = document.querySelector('#static-artifact');
      const plot = document.querySelector('#chart-content');
      const bounds = capture.getBoundingClientRect();
      const p = plot.getBoundingClientRect();
      return { ...size, x: bounds.x, y: bounds.y, text: article.innerText, svgCount: plot.querySelectorAll('svg').length, shapes: plot.querySelectorAll('svg path,svg rect,svg circle,svg line').length, cards: plot.querySelectorAll('.card').length, plot: { x: p.x, y: p.y, width: p.width, height: p.height } };
    }, input);
    for (const text of [input.title, input.prototype, input.purpose, input.limits]) assert.ok(result.text.includes(text), `${type} missing required caption`);
    assert.equal(result.x, 0); assert.equal(result.y, 0);
    assert.ok(result.width <= 3200 && result.height <= 12000 && result.width * result.height <= 8_000_000);
    if (['line', 'bar', 'pie'].includes(type)) {
      assert.ok(result.text.includes(input.data.source));
      assert.ok(result.text.includes(input.data.unit));
    }
    if (type === 'mindmap') assert.ok(result.text.includes(input.data.basis.logic));
    const png = await page.locator('#chart-capture').screenshot({ path: path.join(output, `${type}.png`), animations: 'disabled', timeout: 20000 });
    const pixels = await page.evaluate(async ({ base64, plot }) => {
      const image = new Image(); image.src = 'data:image/png;base64,' + base64; await image.decode();
      const canvas = document.createElement('canvas'); canvas.width = image.width; canvas.height = image.height;
      const ctx = canvas.getContext('2d', { willReadFrequently: true }); ctx.drawImage(image, 0, 0);
      const data = ctx.getImageData(0, 0, image.width, image.height).data;
      let sampled = 0, ink = 0; const colors = new Set();
      for (let y = Math.ceil(plot.y); y < Math.min(image.height, plot.y + plot.height); y += 4) for (let x = Math.ceil(plot.x); x < Math.min(image.width, plot.x + plot.width); x += 4) {
        const n = (y * image.width + x) * 4; sampled++;
        if (Math.min(data[n], data[n + 1], data[n + 2]) < 220) { ink++; colors.add((data[n] >> 4) + ',' + (data[n + 1] >> 4) + ',' + (data[n + 2] >> 4)); }
      }
      return { width: image.width, height: image.height, inkRatio: ink / sampled, quantizedColors: colors.size };
    }, { base64: png.toString('base64'), plot: result.plot });
    assert.equal(pixels.width, result.width); assert.equal(pixels.height, result.height);
    assert.ok(pixels.inkRatio > 0.001 && pixels.quantizedColors >= 3, `${type} chart raster must be nonblank`);
    const { text, ...geometry } = result;
    report.renders.push({ type, ...geometry, pngBytes: png.length, pixels });
    console.log(`${type}: ${result.width}x${result.height}, PNG ${png.length} bytes, ink ${pixels.inkRatio.toFixed(4)}`);
  }
  if (!process.env.CHART_TEST_SKIP_NEGATIVE) {
    report.repeatedRender = [];
    await page.setViewportSize({ width: 1280, height: 1000 });
    for (const type of types) {
      const repeat = await fixture(type);
      repeat.title += ' REPEATED';
      if (repeat.data.meta) repeat.data.meta.title = repeat.title;
      const result = await page.evaluate(async (input) => { const size = await window.yichenChart.render(input); return { size, text: document.querySelector('#chart-capture').innerText }; }, repeat);
      assert.ok(result.text.includes('REPEATED'), `${type} must execute afresh`);
      const original = report.renders.find((entry) => entry.type === type);
      assert.equal(result.size.width, original.width, `${type} must not depend on the initial host viewport`);
      report.repeatedRender.push(type);
    }
    const schema = await fixture('architecture'); schema.data.unapproved = true; await reject('schema', schema, /schema/);
    const refs = await fixture('workflow'); refs.data.edges[0].to = 'missing'; await reject('reference', refs, /reference|missing|Unknown|unknown|not found/);
    const duplicate = await fixture('workflow'); duplicate.data.edges[0].id = 'duplicate'; duplicate.data.edges[1].id = 'duplicate'; await reject('relationship-identity', duplicate, /duplicate/);
    const brand = await fixture('architecture'); brand.data.components[0].brand = 'https://example.com'; await reject('brand-disabled', brand, /brand-disabled/);
    const sources = await fixture('architecture'); sources.data.components[0].sources = [{ path: 'main.py' }]; await reject('repository-unavailable', sources, /repository-evidence\/unavailable/);
    const profile = await fixture('architecture'); profile.data.meta.engineering_profile = 'deployment-ownership'; await reject('engineering-profile', profile, /engineering/);
    const pie = await fixture('pie'); pie.data.denominator.value += 1; await reject('pie-denominator', pie, /pie-total/);
    const noBasis = await fixture('mindmap'); delete noBasis.data.basis; await reject('mindmap-basis', noBasis, /object|basis/);
    const cycle = await fixture('tree'); cycle.data.nodes[0].parent = cycle.data.nodes.at(-1).id; await reject('tree-cycle', cycle, /cycle|root/);
    const date = await fixture('line'); date.data.values[0].x = '2026-02-30'; await reject('invalid-calendar-date', date, /date/);
    const outputPath = await fixture('architecture'); outputPath.data.meta.output = '../../private.html'; await reject('fixed-output', outputPath, /fixed-path|schema/);
    const size = await fixture('bar'); size.prototype = 'x'.repeat(513 * 1024); await reject('request-budget', size, /input\/size/);
    await reject('unsupported-type', { ...(await fixture('bar')), type: 'vega-script' }, /input\/type/);
    const url = await fixture('bar'); url.data.url = 'https://bad.invalid/data.json'; await reject('vega-url', url, /fixed-specification/);
    const specification = await fixture('line'); specification.data.spec = { signals: [{ name: 'x', update: 'evil()' }] }; await reject('vega-specification', specification, /fixed-specification/);
    const oversized = await fixture('architecture'); oversized.data.components[0].pos = { x: 20000, y: 20000 }; await reject('oversized-layout', oversized, /size|layout|canvas|pos|schema/);
    const injection = await fixture('bar'); injection.title = '<img src="https://bad.invalid/x" onerror="window.chartInjected=1">'; injection.data.values[0].x = '<script>window.chartInjected=1</script>';
    const inert = await page.evaluate(async (input) => { await window.yichenChart.render(input); return { flag: window.chartInjected, image: document.querySelector('#chart-capture img') !== null, title: document.querySelector('h1').textContent }; }, injection);
    assert.equal(inert.flag, undefined); assert.equal(inert.image, false); assert.equal(inert.title, injection.title); report.inertMarkup = true;
  }
  assert.deepEqual(unexpected, []); assert.deepEqual(browserErrors, []); assert.deepEqual(consoleErrors, []);
  report.passed = true;
} catch (error) {
  report.error = { message: error.message, stack: error.stack };
  throw error;
} finally {
  await writeFile(path.join(output, 'result.json'), JSON.stringify(report, null, 2) + '\n', 'utf8');
  await context.close(); await browser.close();
}
