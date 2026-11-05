import { prepareEnvelope, NATIVE_TYPES, ToolkitError } from '../../third_party/data_chart_design/prototype/toolkit-validation.mjs';
import nativeRenderers from 'chart:native';
import { beginNative, finishNative, clearNative } from 'chart:cli';
import { resetDiagnostics } from '../../third_party/data_chart_design/upstream/archify/renderers/shared/diagnostics.mjs';
import { resetDocumentCatalogs } from '../../third_party/data_chart_design/upstream/archify/renderers/shared/i18n.mjs';
import { css, header, table, specFor, basisNotes } from 'chart:projection';
import { template as meceTemplate, runMindmap } from 'chart:mece';
import { PRESENTATION_TYPES, renderPresentation, activatePresentationPage, splitPresentationForFileLimit, clearPresentation } from './presentation.mjs';

const MAX_PIXELS = 8_000_000;
const MAX_REQUEST_BYTES = 512 * 1024;
const fail = (code, message, details = {}) => { throw new ToolkitError(code, message, details); };
let active = false;
let vegaView = null;

function style(content) {
  const element = document.createElement('style');
  element.dataset.chartEngine = '';
  element.textContent = content;
  document.head.append(element);
}

function reset() {
  vegaView?.finalize();
  vegaView = null;
  document.querySelectorAll('style[data-chart-engine]').forEach((element) => element.remove());
  document.documentElement.removeAttribute('style');
  document.documentElement.dataset.theme = 'light';
  document.documentElement.dataset.motion = 'still';
  document.body.className = '';
  document.body.replaceChildren(Object.assign(document.createElement('main'), { id: 'chart-capture' }));
  resetDiagnostics();
  resetDocumentCatalogs();
  clearNative();
  clearPresentation();
}

function artifact(input, footer) {
  const article = document.createElement('article');
  article.id = 'static-artifact';
  article.innerHTML = header(input) + '<figure id="chart-content"></figure>' + footer;
  document.querySelector('#chart-capture').replaceChildren(article);
  return article;
}

async function archify(input) {
  beginNative(input.data);
  await nativeRenderers[input.type]();
  const parsed = new DOMParser().parseFromString(finishNative(), 'text/html');
  parsed.querySelectorAll('script').forEach((element) => element.remove());
  for (const element of parsed.querySelectorAll('style')) style(element.textContent);
  const svg = parsed.querySelector('.diagram-container > svg');
  if (!svg) fail('native/empty', 'The fixed renderer produced no primary SVG');
  const vb = svg.viewBox.baseVal;
  if (!Number.isFinite(vb.width) || !Number.isFinite(vb.height) || vb.width <= 0 || vb.height <= 0 || vb.width > 3120 || vb.height > 10000) fail('render/size', 'Native SVG exceeds the fixed geometry budget');
  const article = artifact(input, '<p class="receipt-foot">\u56fa\u5b9a\u7248 Archify \u6e32\u67d3\u7ed3\u679c\u7684\u9759\u6001\u6295\u5f71\u3002\u56fe\u4e2d\u4e8b\u5b9e\u4e0e\u4f5c\u8005\u58f0\u660e\u4ecd\u9700\u4eba\u5de5\u6838\u67e5\u3002</p>');
  svg.classList.add('chart-svg');
  svg.style.width = vb.width + 'px';
  svg.style.height = vb.height + 'px';
  article.querySelector('#chart-content').append(svg);
  return { width: Math.max(1280, Math.ceil(vb.width) + 80) };
}

function scopeDocument() {
  return {
    body: document.body, documentElement: document.documentElement,
    getElementById: document.getElementById.bind(document), createElement: document.createElement.bind(document),
    querySelectorAll: document.querySelectorAll.bind(document), addEventListener() {},
  };
}

function mindmap(input) {
  const parsed = new DOMParser().parseFromString(meceTemplate, 'text/html');
  for (const element of parsed.querySelectorAll('style')) style(element.textContent);
  document.body.replaceChildren(...[...parsed.body.childNodes].map((element) => document.importNode(element, true)));
  const mece = runMindmap(input.data, scopeDocument());
  mece.expand();
  const tree = mece.tree;
  const capture = Object.assign(document.createElement('main'), { id: 'chart-capture' });
  document.body.append(capture);
  const article = artifact(input, basisNotes(input.data) + '<p class="receipt-foot">\u56fa\u5b9a\u7248 MECE \u6a21\u677f\u7684\u9759\u6001\u6295\u5f71\u3002\u5206\u7c7b\u6811\u4e0d\u662f\u8bc1\u660e\u56fe\u3002</p>');
  article.querySelector('#chart-content').append(tree);
  document.body.replaceChildren(capture);
  style('.card-intro{display:block!important;overflow:visible!important;-webkit-line-clamp:unset!important}.toggle{display:none!important}#tree{padding-right:0!important;transform:none!important;transition:none!important}.card{border-radius:6px!important;box-shadow:none!important}');
  mece.redraw();
  const width = Math.max(1280, tree.scrollWidth + 80);
  return { width, redraw: mece.redraw };
}

async function statistic(input) {
  const article = artifact(input, table(input.type, input.data) + '<p class="receipt-foot">\u7ed8\u56fe\u5f15\u64ce\uff1aVega-Lite 6.5.0 / Vega 6.4.0 / Vega-Embed 7.3.0\u3002\u6765\u6e90\u53ef\u9760\u6027\u4e0e\u7c7b\u522b\u542b\u4e49\u9700\u4eba\u5de5\u6838\u67e5\u3002</p>');
  const plot = Object.assign(document.createElement('div'), { id: 'plot' });
  article.querySelector('#chart-content').append(plot);
  const result = await window.vegaEmbed(plot, specFor(input.type, input.data), { actions: false, renderer: 'svg', loader: { load: () => Promise.reject(new Error('External Vega data is disabled')), sanitize: () => Promise.reject(new Error('External Vega URLs are disabled')) } });
  vegaView = result.view;
  return { width: 1280 };
}

function geometry(input) {
  const capture = document.querySelector('#chart-capture');
  const article = document.querySelector('#static-artifact');
  const plot = document.querySelector('#chart-content');
  const bounds = article.getBoundingClientRect();
  const width = Math.ceil(bounds.width), height = Math.ceil(bounds.height);
  const invalid = [...plot.querySelectorAll('[x],[y],[width],[height],[d],[points],[transform]')].some((element) => [...element.attributes].some((attribute) => /^(x|y|width|height|d|points|transform)$/.test(attribute.name) && /\b(?:NaN|Infinity)\b/.test(attribute.value)));
  if (width > 3200 || height > 12000 || width * height > MAX_PIXELS || width <= 0 || height <= 0) fail('render/size', 'Artifact exceeds the Android bitmap budget', { width, height, maxPixels: MAX_PIXELS });
  if (invalid || article.scrollWidth > bounds.width + 1 || !plot.querySelector('svg') || !plot.querySelector('svg path,svg rect,svg circle,svg line') || (!plot.querySelector('svg text') && !plot.querySelector('.card'))) fail('render/geometry', 'Artifact is empty, non-finite or overflowing');
  if (input.type === 'line') {
    const expected = input.data.values.reduce((total, row, index, rows) => total + (row.y !== null && (index === 0 || rows[index - 1].y === null) ? 1 : 0), 0);
    const observed = [...plot.querySelectorAll('.mark-line path')].reduce((total, node) => total + (node.getAttribute('d')?.match(/M/g)?.length ?? 0), 0);
    if (observed < expected) fail('chart/line-gap', 'Rendered line connects across missing data', { expected, observed });
  }
  capture.style.width = width + 'px';
  capture.style.height = height + 'px';
  return { width, height };
}

function fixedStatisticSurface(registration) {
  if (!['line', 'bar', 'pie'].includes(registration.type)) return;
  const common = ['source', 'unit', 'values', 'xLabel', 'yLabel'];
  const keys = registration.type === 'pie' ? [...common, 'denominator', 'exhaustive', 'mutuallyExclusive'] : [...common, ...(registration.type === 'line' ? ['xType'] : [])];
  const unknown = Object.keys(registration.data || {}).filter((key) => !keys.includes(key));
  if (unknown.length) fail('safety/fixed-specification', 'Only fixed statistical data fields are accepted; Vega specifications, expressions and URLs are not input', { fields: unknown });
  for (const row of registration.data?.values || []) {
    if (row && typeof row === 'object' && Object.keys(row).some((key) => !['x', 'y'].includes(key))) fail('safety/fixed-specification', 'Statistical rows accept only x and y');
  }
}

async function render(registration) {
  if (active) fail('render/busy', 'A chart render is already active');
  active = true;
  try {
    reset();
    if (!registration || typeof registration !== 'object' || Array.isArray(registration)) fail('input/object', 'Registration must be an object');
    let serialized;
    try { serialized = JSON.stringify(registration); } catch { fail('input/json', 'Registration must be JSON'); }
    if (new TextEncoder().encode(serialized).length > MAX_REQUEST_BYTES) fail('input/size', 'Registration exceeds 512 KiB');
    if (PRESENTATION_TYPES.has(registration.type)) return await renderPresentation(registration, style);
    fixedStatisticSurface(registration);
    const { input } = await prepareEnvelope(registration);
    const layout = NATIVE_TYPES.includes(input.type) ? await archify(input) : input.type === 'mindmap' ? mindmap(input) : await statistic(input);
    style(css + '\nhtml,body{padding:0!important;width:auto!important;max-width:none!important}*{animation:none!important;transition:none!important}#chart-capture{display:block!important;margin:0!important;padding:0!important;background:#fff!important}');
    document.querySelector('#static-artifact').style.width = layout.width + 'px';
    await document.fonts.ready;
    layout.redraw?.();
    // Force synchronous layout: detached Android WebViews need not receive animation frames.
    document.querySelector('#static-artifact').getBoundingClientRect();
    return geometry(input);
  } catch (error) {
    reset();
    throw error;
  } finally {
    clearNative();
    active = false;
  }
}

Object.defineProperty(window, 'yichenChart', { value: Object.freeze({ render, page: activatePresentationPage, splitForFileLimit: splitPresentationForFileLimit }), writable: false, configurable: false });
