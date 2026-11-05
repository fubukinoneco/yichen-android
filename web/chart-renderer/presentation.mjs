import { ToolkitError } from '../../third_party/data_chart_design/prototype/toolkit-validation.mjs';

export const PRESENTATION_TYPES = new Set(['text_custom', 'text_reading', 'table']);
const MAX_PIXELS = 8_000_000;
const ROLES = new Set(['title', 'heading', 'subheading', 'body', 'bullet', 'emphasis', 'note']);
const FONTS = { title: 42, heading: 30, subheading: 25, body: 24, bullet: 24, emphasis: 28, note: 20 };
const fail = (code, message, details = {}) => { throw new ToolkitError(code, message, details); };
let pages = [];
let presentation = null;

const CSS = `
html,body{margin:0!important;padding:0!important;background:#fff!important;max-width:none!important;width:auto!important}
*{box-sizing:border-box;letter-spacing:0;animation:none!important;transition:none!important}
#chart-capture{margin:0!important;padding:0!important;display:block!important;background:#fff;color:#20272d;font-family:"Noto Sans CJK SC","Microsoft YaHei",sans-serif}
#static-artifact{margin:0;position:relative;background:#fff;overflow:visible}
#chart-content{margin:0;position:relative;overflow:visible}
.presentation-page{position:relative;background:#fff;overflow:visible}
.presentation-page p,.presentation-page h1,.presentation-page h2,.presentation-page h3{margin:0;font:inherit}
.source-text{white-space:pre-wrap;overflow-wrap:anywhere;word-break:normal}
.text-block{position:absolute;line-height:1.65;overflow:visible}
.text-block p+p{margin-top:.35em}
.role-title,.role-heading,.role-subheading,.role-emphasis{font-weight:700}
.role-note{color:#5d6972}
.role-bullet{padding-left:1em;position:relative}
.role-bullet:before{content:"\\2022";position:absolute;left:.1em;color:#377891}
.role-emphasis{color:#285c75}
.reading-page{width:960px;padding:36px 44px 32px;font-size:24px;line-height:1.72}
.reading-title{font-size:38px!important;line-height:1.38!important;font-weight:700!important;margin-bottom:20px!important;padding-bottom:18px;border-bottom:3px solid #3978a7}
.reading-overview{margin-bottom:14px}
.reading-unit{padding:0 0 12px 20px;border-left:3px solid var(--section-accent,#3978a7)}
.reading-unit.section-start{margin-top:16px;padding-top:0}
.reading-unit h2{font-size:28px!important;line-height:1.5!important;font-weight:700!important;margin-bottom:7px!important}
.section-number{font-size:22px;color:var(--section-accent);margin-right:12px;font-variant-numeric:tabular-nums}
.source-locator{display:block;font-size:19px;line-height:1.5;color:#5d6972;margin-bottom:6px;font-variant-numeric:tabular-nums}
.reading-unit .role-subheading{font-size:24px;margin-top:7px;color:#315f73}
.reading-unit .role-note,.reading-footer{font-size:20px;color:#5d6972}
.reading-conclusion{border-top:1px solid #dce3e7;margin-top:14px;padding-top:14px;font-weight:600}
.reading-footer{border-top:1px solid #dce3e7;margin-top:14px;padding-top:12px}
.table-page{padding:32px 36px;font-size:24px;line-height:1.6}
.table-title{font-size:34px!important;line-height:1.4!important;font-weight:700!important;margin-bottom:18px!important}
.standard-table{width:100%;table-layout:fixed;border-collapse:collapse;font:inherit}
.standard-table th,.standard-table td{vertical-align:top;border-bottom:1px solid #dce3e7;padding:12px 14px;overflow-wrap:anywhere;white-space:pre-wrap;font-weight:400}
.standard-table th{font-weight:700;background:#f1f5f6;border-top:2px solid #3978a7;border-bottom:2px solid #bccbd3}
.column-unit{display:block;font-size:20px;font-weight:400;color:#5d6972}
.standard-table td{font-variant-numeric:tabular-nums}
.table-notes{margin-top:16px;font-size:20px;color:#5d6972}
.table-notes p+p{margin-top:6px}
`;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function validate(kind, raw) {
  const issues = [];
  const issue = (path, rule) => issues.push({ path: `request.registration.data.${path}`, rule });
  const object = (value, fields, path) => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) { issue(path, 'Expected a data object; no HTML, scripts or images.'); return {}; }
    if (Object.keys(value).some((key) => !fields.includes(key))) issue(path, 'Unknown fields; follow the disclosed form.');
    return value;
  };
  const array = (value, path, min = 0, max = 512) => {
    if (!Array.isArray(value) || value.length < min || value.length > max) { issue(path, `Expected ${min}..${max} entries.`); return []; }
    return value;
  };
  const text = (value, path, max = 32000) => { if (typeof value !== 'string' || !value.trim() || [...value].length > max) issue(path, 'Expected unchanged nonempty authored text.'); };
  const id = (value, path) => { if (typeof value !== 'string' || !/^[a-z][a-z0-9_-]{0,63}$/.test(value)) issue(path, 'Expected a lowercase unique identifier.'); };
  const number = (value, path, low, high, integer = false) => {
    const valid = typeof value === 'number' && Number.isFinite(value) && value >= low && value <= high && (!integer || Number.isInteger(value));
    if (!valid) issue(path, `Expected a finite ${integer ? 'integer' : 'number'} in ${low}..${high}.`);
    return valid;
  };
  const data = object(raw, kind === 'table' ? ['width', 'columns', 'rows', 'notes'] : kind === 'text_custom' ? ['document', 'canvas', 'blocks'] : ['document', 'locator_kind', 'title_ref', 'overview_refs', 'sections', 'conclusion_refs', 'footer_refs'], '');
  if (kind === 'table') {
    number(data.width ?? 960, 'width', 480, 3200, true);
    const columns = array(data.columns, 'columns', 1, 16), columnIds = new Set(), rowIds = new Set();
    columns.forEach((rawColumn, index) => {
      const p = `columns[${index}]`, column = object(rawColumn, ['id', 'label', 'width', 'align', 'unit'], p);
      id(column.id, p + '.id'); text(column.label, p + '.label', 800);
      if (columnIds.has(column.id)) issue(p + '.id', 'Duplicate column.'); columnIds.add(column.id);
      if ('width' in column) number(column.width, p + '.width', .1, 100);
      if (!['left', 'center', 'right'].includes(column.align ?? 'left')) issue(p + '.align', 'Use left, center or right.');
      if ('unit' in column) text(column.unit, p + '.unit', 200);
    });
    array(data.rows, 'rows', 1, 1000).forEach((rawRow, index) => {
      const p = `rows[${index}]`, row = object(rawRow, ['id', 'cells'], p);
      id(row.id, p + '.id');
      if (rowIds.has(row.id)) issue(p + '.id', 'Duplicate row.'); rowIds.add(row.id);
      array(row.cells, p + '.cells', columns.length, columns.length).forEach((cell, index) => {
        if (!(cell === null || typeof cell === 'string' && [...cell].length <= 32000 || typeof cell === 'number' && Number.isFinite(cell) && (!Number.isInteger(cell) || Number.isSafeInteger(cell)))) issue(p + `.cells[${index}]`, 'Cell must be an exact string, finite safe number or null; use strings for large exact values. Null remains blank.');
      });
    });
    array(data.notes ?? [], 'notes', 0, 64).forEach((note, index) => text(note, `notes[${index}]`));
  } else {
    const source = object(data.document, ['paragraphs'], 'document'), byId = new Map(), expected = [], used = [];
    array(source.paragraphs, 'document.paragraphs', 1).forEach((rawParagraph, index) => {
      const p = `document.paragraphs[${index}]`, paragraph = object(rawParagraph, ['id', 'text', 'locator'], p);
      id(paragraph.id, p + '.id'); text(paragraph.text, p + '.text');
      if (byId.has(paragraph.id)) issue(p + '.id', 'Duplicate original paragraph.');
      byId.set(paragraph.id, paragraph); expected.push(paragraph.id);
      if ('locator' in paragraph) {
        const locator = object(paragraph.locator, ['kind', 'start', 'end', 'source_ref'], p + '.locator');
        if (!['time', 'paragraph'].includes(locator.kind)) issue(p + '.locator.kind', 'Use evidenced time or original paragraph indices.');
        const low = locator.kind === 'paragraph' ? 1 : 0;
        const start = number(locator.start, p + '.locator.start', low, 1e9, locator.kind === 'paragraph');
        const end = number(locator.end, p + '.locator.end', low, 1e9, locator.kind === 'paragraph');
        if (start && end && locator.end < locator.start) issue(p + '.locator.end', 'Range ends before its start.');
        text(locator.source_ref, p + '.locator.source_ref', 800);
        if (kind === 'text_reading' && locator.kind !== data.locator_kind) issue(p + '.locator.kind', 'Locator kind mismatch; do not fabricate article times.');
      }
    });
    const reference = (ref, path) => { if (!byId.has(ref)) issue(path, 'Reference an original paragraph, not replacement text.'); else used.push(ref); };
    const references = (refs, path, min = 0) => array(refs, path, min).forEach((ref, index) => reference(ref, `${path}[${index}]`));
    if (kind === 'text_custom') {
      const canvas = object(data.canvas, ['width', 'height'], 'canvas');
      const w = number(canvas.width, 'canvas.width', 480, 3200, true), h = number(canvas.height, 'canvas.height', 1, 12000, true);
      if (w && h && canvas.width * canvas.height > MAX_PIXELS) issue('canvas', 'Existing 8,000,000-pixel budget exceeded; no shrinking.');
      const boxes = [], ids = new Set();
      array(data.blocks, 'blocks', 1).forEach((rawBlock, index) => {
        const p = `blocks[${index}]`, block = object(rawBlock, ['id', 'order', 'refs', 'x', 'y', 'width', 'height', 'role', 'font_size', 'align'], p);
        id(block.id, p + '.id');
        if (ids.has(block.id)) issue(p + '.id', 'Duplicate block.'); ids.add(block.id);
        if (block.order !== index + 1) issue(p + '.order', 'Submit the complete draft in reading order numbered 1..block count.');
        references(block.refs, p + '.refs', 1);
        if (!ROLES.has(block.role)) issue(p + '.role', 'Unknown text style role.');
        if ('font_size' in block) number(block.font_size, p + '.font_size', 18, 72);
        if (!['left', 'center', 'right'].includes(block.align ?? 'left')) issue(p + '.align', 'Use left, center or right.');
        const valid = ['x', 'y', 'width', 'height'].map((key) => number(block[key], p + '.' + key, ['x', 'y'].includes(key) ? 0 : 1, 12000));
        if (valid.every(Boolean)) {
          if (w && block.x + block.width > canvas.width || h && block.y + block.height > canvas.height) issue(p, 'Block exceeds canvas bounds.');
          if (boxes.some((box) => block.x < box.x + box.width && box.x < block.x + block.width && block.y < box.y + box.height && box.y < block.y + block.height)) issue(p, 'Block overlaps an earlier block.');
          boxes.push(block);
        }
      });
    } else {
      if (!['time', 'paragraph'].includes(data.locator_kind)) issue('locator_kind', 'Use time for media or paragraph for articles.');
      if ('title_ref' in data) reference(data.title_ref, 'title_ref');
      references(data.overview_refs ?? [], 'overview_refs');
      const ids = new Set(); let previous = -Infinity;
      array(data.sections, 'sections', 1, 128).forEach((rawSection, index) => {
        const p = `sections[${index}]`, section = object(rawSection, ['id', 'title_ref', 'paragraphs', 'locator_ref'], p), refs = [];
        id(section.id, p + '.id');
        if (ids.has(section.id)) issue(p + '.id', 'Duplicate section.'); ids.add(section.id);
        if ('title_ref' in section) { reference(section.title_ref, p + '.title_ref'); refs.push(section.title_ref); }
        const items = array(section.paragraphs, p + '.paragraphs', 1);
        items.forEach((rawItem, index) => {
          const itemPath = p + `.paragraphs[${index}]`, item = object(rawItem, ['ref', 'role'], itemPath);
          reference(item.ref, itemPath + '.ref'); refs.push(item.ref);
          if (!['body', 'bullet', 'emphasis', 'subheading', 'note'].includes(item.role ?? 'body')) issue(itemPath + '.role', 'Unknown reading text style role.');
          if (item.role === 'subheading' && index === items.length - 1) issue(itemPath + '.role', 'A subheading needs its following original paragraph; do not leave headings orphaned or invent body text.');
        });
        if ('locator_ref' in section) {
          const locator = byId.get(section.locator_ref)?.locator;
          if (!refs.includes(section.locator_ref) || !locator) issue(p + '.locator_ref', 'Locator must reference source evidence in this section.');
          else { if (locator.start < previous) issue(p + '.locator_ref', 'Displayed positions run backwards.'); previous = locator.start; }
        }
      });
      references(data.conclusion_refs ?? [], 'conclusion_refs'); references(data.footer_refs ?? [], 'footer_refs');
    }
    if (JSON.stringify(used) !== JSON.stringify(expected)) issue('document', 'Every original paragraph must appear once in original order: no omission, duplication, replacement or reordering.');
  }
  if (issues.length) fail('presentation/invalid', 'The complete text/table draft needs correction; no text was changed.', { issues });
  return data;
}

function sourceText(paragraph, role = 'body') {
  const node = element('p', `source-text role-${role}`, paragraph.text);
  node.dataset.sourceRef = paragraph.id;
  return node;
}

function locatorLabel(locator) {
  if (locator.kind === 'paragraph') return locator.start === locator.end ? `第 ${locator.start} 段` : `第 ${locator.start}–${locator.end} 段`;
  const time = (seconds) => {
    const whole = Math.floor(seconds), hours = Math.floor(whole / 3600), minutes = Math.floor(whole / 60) % 60;
    const tail = (seconds - whole).toFixed(3).slice(1).replace(/0+$/, '').replace(/^\.$/, '');
    return (hours ? `${hours}:` : '') + String(hours ? minutes : Math.floor(whole / 60)).padStart(2, '0') + ':' + String(whole % 60).padStart(2, '0') + tail;
  };
  return locator.start === locator.end ? time(locator.start) : `${time(locator.start)}–${time(locator.end)}`;
}

function reading(data) {
  const byId = new Map(data.document.paragraphs.map((p) => [p.id, p])), page = element('div', 'presentation-page reading-page');
  page.dataset.locatorKind = data.locator_kind;
  const units = [];
  if (data.title_ref) {
    const title = sourceText(byId.get(data.title_ref), 'title'); title.className += ' reading-title';
    units.push(title);
  }
  for (const ref of data.overview_refs ?? []) { const node = sourceText(byId.get(ref)); node.className += ' reading-overview'; units.push(node); }
  const accents = ['#3978a7', '#16836d', '#975b72', '#826d35'];
  data.sections.forEach((section, index) => {
    let pending = null;
    section.paragraphs.forEach((item, itemIndex) => {
      if (!pending) {
        pending = element('section', 'reading-unit' + (itemIndex === 0 ? ' section-start' : ''));
        pending.style.setProperty('--section-accent', accents[index % accents.length]); pending.dataset.sectionId = section.id;
        if (itemIndex === 0) {
          if (section.title_ref) {
            const heading = element('h2'), title = element('span', 'source-text', byId.get(section.title_ref).text);
            title.dataset.sourceRef = section.title_ref;
            heading.append(element('span', 'section-number', String(index + 1).padStart(2, '0')), title); pending.append(heading);
          }
          if (section.locator_ref) {
            const locator = byId.get(section.locator_ref).locator;
            const label = element('span', 'source-locator', locatorLabel(locator));
            label.dataset.locatorKind = locator.kind; label.dataset.sourceEvidence = locator.source_ref; pending.append(label);
          }
        }
      }
      pending.append(sourceText(byId.get(item.ref), item.role ?? 'body'));
      if (item.role !== 'subheading') { units.push(pending); pending = null; }
    });
  });
  for (const [refs, className] of [[data.conclusion_refs ?? [], 'reading-conclusion'], [data.footer_refs ?? [], 'reading-footer']]) {
    refs.forEach((ref, index) => { const node = sourceText(byId.get(ref)); if (index === 0) node.className += ' ' + className; units.push(node); });
  }
  page.append(...units);
  return { page, units, width: 960 };
}

function custom(data) {
  const page = element('div', 'presentation-page custom-page'), byId = new Map(data.document.paragraphs.map((p) => [p.id, p]));
  page.style.width = data.canvas.width + 'px'; page.style.height = data.canvas.height + 'px';
  data.blocks.forEach((block) => {
    const node = element('div', 'text-block'); node.dataset.blockId = block.id;
    Object.assign(node.style, { left: block.x + 'px', top: block.y + 'px', width: block.width + 'px', height: block.height + 'px', fontSize: (block.font_size ?? FONTS[block.role]) + 'px', textAlign: block.align ?? 'left' });
    for (const ref of block.refs) node.append(sourceText(byId.get(ref), block.role));
    page.append(node);
  });
  return { page, width: data.canvas.width, height: data.canvas.height };
}

function standardTable(data, title) {
  const page = element('div', 'presentation-page table-page'), table = element('table', 'standard-table'), head = element('thead'), row = element('tr'), columns = element('colgroup');
  page.style.width = (data.width ?? 960) + 'px';
  if (title) page.append(element('h1', 'table-title source-text', title));
  const total = data.columns.reduce((sum, c) => sum + (c.width ?? 1), 0);
  for (const column of data.columns) {
    const col = element('col'); col.style.width = ((column.width ?? 1) / total * 100) + '%'; columns.append(col);
    const cell = element('th', '', column.label); cell.scope = 'col'; cell.style.textAlign = column.align ?? 'left';
    if (column.unit) cell.append(element('span', 'column-unit', column.unit)); row.append(cell);
  }
  head.append(row); const body = element('tbody');
  const rows = data.rows.map((raw) => {
    const row = element('tr'); row.dataset.rowId = raw.id;
    raw.cells.forEach((value, index) => { const cell = element('td', '', value === null ? '' : String(value)); cell.style.textAlign = data.columns[index].align ?? 'left'; cell.dataset.cellIndex = String(index); row.append(cell); });
    body.append(row); return row;
  });
  table.append(columns, head, body); page.append(table);
  let notes;
  if (data.notes?.length) { notes = element('div', 'table-notes'); notes.append(...data.notes.map((note) => element('p', 'source-text', note))); page.append(notes); }
  return { page, rows, notes, width: data.width ?? 960 };
}

function budget(width) { return Math.min(12000, Math.floor(MAX_PIXELS / width)); }
function height(node) { return Math.ceil(node.getBoundingClientRect().height); }

function checkTextGeometry(page, customLayout = false) {
  const bounds = page.getBoundingClientRect(), issues = [];
  for (const node of page.querySelectorAll('.source-text,th,td')) {
    const rect = node.getBoundingClientRect();
    const parent = customLayout ? node.closest('.text-block') : page;
    const box = parent.getBoundingClientRect();
    if (node.scrollWidth > node.clientWidth + 1 || rect.left < bounds.left - .5 || rect.right > bounds.right + .5 || rect.bottom > box.bottom + .5 || rect.top < box.top - .5 || node.scrollHeight > (customLayout ? box.height : node.clientHeight) + 1) issues.push({ path: node.dataset.sourceRef ? `source.${node.dataset.sourceRef}` : 'table.cell', rule: 'Measured text exceeds its allocated readable bounds; enlarge the complete layout, do not edit or shrink the text.' });
  }
  for (const node of page.querySelectorAll('.text-block')) {
    if (node.scrollHeight > node.clientHeight + 1 || node.scrollWidth > node.clientWidth + 1) issues.push({ path: `blocks.${node.dataset.blockId}`, rule: 'Measured block overflows; increase its width/height and update non-overlapping positions.' });
  }
  if (page.scrollWidth > bounds.width + 1 || page.scrollHeight > bounds.height + 1) issues.push({ path: 'page', rule: 'Measured page exceeds its bounds.' });
  if (issues.length) fail('presentation/overflow', 'Text/table geometry was rejected without altering or clipping the content.', { issues });
}

function paginateReading(layout, plot, fileLimit = false) {
  const { page, units, width } = layout, maximum = budget(width);
  if (!fileLimit && height(page) <= maximum) return [page];
  const target = fileLimit ? Math.ceil(height(page) / 2) + 32 : maximum;
  // Titles and leading context remain with the first content unit; section headings live inside their first paragraph unit.
  const firstSection = units.findIndex((unit) => unit.classList.contains('reading-unit'));
  let split = -1;
  for (let index = Math.max(1, firstSection + 1); index < units.length; index++) {
    if (units[index].offsetTop - page.offsetTop + 32 <= target) split = index;
    else break;
  }
  if (split < 1) fail('presentation/page-limit', 'A full paragraph or the heading plus first paragraph cannot fit the unchanged readable page. Text delivery remains available; more than two images requires permission.');
  const second = element('div', page.className); second.dataset.locatorKind = page.dataset.locatorKind;
  second.append(...units.slice(split)); plot.append(second);
  if (height(page) > maximum || height(second) > maximum) fail('presentation/page-limit', 'The complete authored text exceeds two images at the existing readable size and bitmap budget. Nothing was truncated; retain text delivery and request more pages or a separately authored shorter draft.');
  return [page, second];
}

function paginateTable(layout, plot, fileLimit = false) {
  const { page, rows, notes, width } = layout, maximum = budget(width);
  if (!fileLimit && height(page) <= maximum) return [page];
  const target = fileLimit ? Math.ceil(height(page) / 2) : maximum;
  const second = page.cloneNode(true), secondBody = second.querySelector('tbody');
  secondBody.replaceChildren(); second.querySelector('.table-notes')?.remove(); plot.append(second);
  // Move whole rows only, preserving column headers and the caller's identifying cells on each page.
  if (notes) second.append(notes);
  if (notes && height(page) <= target && rows.length > 1) secondBody.prepend(rows.pop());
  while (height(page) > target && rows.length > 1) secondBody.prepend(rows.pop());
  if (height(page) > maximum || height(second) > maximum || !secondBody.children.length) fail('presentation/page-limit', 'The complete table exceeds two images or a whole row cannot fit. No rows/cells were clipped, omitted or replaced; request fewer columns/rows or permission for more pages.');
  return [page, second];
}

export function activatePresentationPage(index) {
  if (!Number.isInteger(index) || index < 0 || index >= pages.length) fail('presentation/page', 'Unknown fixed page');
  for (let n = 0; n < pages.length; n++) pages[n].hidden = n !== index;
  const page = pages[index], width = Math.ceil(page.getBoundingClientRect().width), pageHeight = height(page);
  const capture = document.querySelector('#chart-capture'), article = document.querySelector('#static-artifact');
  capture.style.width = article.style.width = width + 'px'; capture.style.height = article.style.height = pageHeight + 'px';
  if (width < 1 || width > 3200 || pageHeight < 1 || pageHeight > 12000 || width * pageHeight > MAX_PIXELS) fail('render/size', 'Page exceeds the existing bitmap budget');
  checkTextGeometry(page, page.classList.contains('custom-page'));
  return { width, height: pageHeight };
}

export function clearPresentation() { pages = []; presentation = null; }

function pageSizes() {
  const sizes = pages.map((_, index) => activatePresentationPage(index)); activatePresentationPage(0);
  return { ...sizes[0], page_count: sizes.length, pages: sizes };
}

export function splitPresentationForFileLimit() {
  if (pages.length !== 1 || !presentation || !['text_reading', 'table'].includes(presentation.kind)) fail('presentation/page-limit', 'The measured PNG cannot be split into more than two readable pages. Keep text delivery; do not truncate.');
  const { kind, layout, plot } = presentation;
  pages = kind === 'text_reading' ? paginateReading(layout, plot, true) : paginateTable(layout, plot, true);
  return pageSizes();
}

export async function renderPresentation(input, addStyle) {
  const data = validate(input.type, input.data);
  addStyle(CSS);
  const capture = document.querySelector('#chart-capture'), article = element('article'), plot = element('div');
  article.id = 'static-artifact'; plot.id = 'chart-content'; article.append(plot); capture.replaceChildren(article);
  const layout = input.type === 'text_custom' ? custom(data) : input.type === 'text_reading' ? reading(data) : standardTable(data, input.title);
  article.style.width = layout.width + 'px'; plot.append(layout.page);
  await document.fonts.ready;
  checkTextGeometry(layout.page, input.type === 'text_custom');
  pages = input.type === 'text_custom' ? [layout.page] : input.type === 'text_reading' ? paginateReading(layout, plot) : paginateTable(layout, plot);
  presentation = { kind: input.type, layout, plot };
  return pageSizes();
}
