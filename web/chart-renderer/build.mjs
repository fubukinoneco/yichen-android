import { build } from '../node_modules/esbuild/lib/main.js';
import ts from '../node_modules/typescript/lib/typescript.js';
import { copyFile, mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '../..');
const source = path.join(root, 'third_party/data_chart_design');
const archify = path.join(source, 'upstream/archify');
const output = path.join(root, 'app/src/main/assets/chart_renderer');
const nativeTypes = ['architecture', 'workflow', 'sequence', 'dataflow', 'lifecycle', 'erd', 'class', 'tree', 'timeline', 'waterfall'];
const read = (file) => readFile(file, 'utf8');

function parse(text, filename = 'input.mjs') {
  return ts.createSourceFile(filename, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
}

function statementName(statement) {
  if (ts.isFunctionDeclaration(statement)) return statement.name?.text;
  if (ts.isVariableStatement(statement)) return statement.declarationList.declarations[0]?.name?.text;
  return undefined;
}

function selectStatements(text, names) {
  const ast = parse(text);
  const selected = ast.statements.filter((statement) => names.includes(statementName(statement)));
  for (const name of names) {
    if (!selected.some((statement) => statementName(statement) === name)) throw new Error(`Pinned source statement changed: ${name}`);
  }
  return selected.map((statement) => statement.getText(ast)).join('\n');
}

function replaceStatement(text, name, replacement) {
  const ast = parse(text);
  const statement = ast.statements.find((node) => statementName(node) === name);
  if (!statement) throw new Error(`Pinned source statement changed: ${name}`);
  return text.slice(0, statement.getStart(ast)) + replacement + text.slice(statement.end);
}

function replaceModuleUrl(text, filename) {
  const ast = parse(text, filename);
  const edits = [];
  function visit(node) {
    if (ts.isPropertyAccessExpression(node) && node.name.text === 'url' && ts.isMetaProperty(node.expression)) {
      const relative = path.relative(archify, filename).replaceAll('\\', '/');
      edits.push([node.getStart(ast), node.end, JSON.stringify(`file:///archify/${relative}`)]);
    }
    ts.forEachChild(node, visit);
  }
  visit(ast);
  for (const [start, end, value] of edits.reverse()) text = text.slice(0, start) + value + text.slice(end);
  return text;
}

const resources = {};
for (const name of ['LICENSE', 'LICENSE-MIT', 'NOTICE', 'THIRD_PARTY_NOTICES.md', 'assets/template.html']) {
  resources[`/archify/${name}`] = await read(path.join(archify, name));
}
for (const name of await readdir(path.join(archify, 'locales'))) {
  if (name.endsWith('.json')) resources[`/archify/locales/${name}`] = await read(path.join(archify, 'locales', name));
}

const toolkitProjection = await read(path.join(source, 'prototype/toolkit-render.mjs'));
const projection = selectStatements(toolkitProjection, ['escape', 'labels', 'css', 'header', 'table', 'specFor', 'basisNotes']);
const sharedCli = await read(path.join(archify, 'renderers/shared/cli.mjs'));
const cliPure = selectStatements(sharedCli, ['applyLocaleTranslations', 'SEMANTIC_COLLECTIONS', 'RELATIONSHIP_COLLECTIONS', 'validateRelationshipIds', 'validateCrossCollectionContracts', 'svgRootAttrs', 'svgAccessibleText', 'animateAttr', 'focusNodeAttrs', 'focusNodeTitle', 'focusEdgeAttrs']);
const mindmapHtml = await read(path.join(source, 'upstream/mece-decompose/template.html'));
const scripts = [...mindmapHtml.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)];
if (scripts.length !== 1) throw new Error('Pinned MECE template must contain exactly one fixed script');
const mindmapScript = replaceStatement(scripts[0][1], 'DATA', '');

const virtual = {
  'chart:resources': `export default ${JSON.stringify(resources)};`,
  'chart:projection': `${projection}\nexport { css, header, table, specFor, basisNotes };`,
  'chart:mece': `export const template=${JSON.stringify(mindmapHtml.replace(scripts[0][0], ''))};\nexport function runMindmap(DATA, document) { const window={addEventListener(){}}; const setTimeout=()=>0; const clearTimeout=()=>{};\n${mindmapScript}\nreturn {tree:treeEl, expand:()=>setAll(true), redraw:redrawLinks};\n}`,
  'chart:cli': `${await read(path.join(here, 'cli.mjs'))}\n${cliPure}`,
};

const nativeImports = nativeTypes.map((type) => `import { run as render_${type} } from ${JSON.stringify(pathToFileURL(path.join(archify, `renderers/${type}/render-${type}.mjs`)).href)};`).join('\n');
virtual['chart:native'] = `${nativeImports}\nexport default {${nativeTypes.map((type) => `${type}:render_${type}`).join(',')}};`;

const plugin = {
  name: 'android-fixed-chart-boundary',
  setup(builder) {
    builder.onResolve({ filter: /^chart:/ }, ({ path: name }) => ({ path: name, namespace: 'chart' }));
    builder.onLoad({ filter: /.*/, namespace: 'chart' }, ({ path: name }) => {
      if (!(name in virtual)) throw new Error(`Unknown fixed chart module: ${name}`);
      return { contents: virtual[name], loader: 'js', resolveDir: here };
    });
    builder.onResolve({ filter: /^file:/ }, ({ path: url }) => ({ path: fileURLToPath(url) }));
    builder.onResolve({ filter: /^node:/ }, ({ path: name }) => {
      const allowed = { 'node:path': 'path.mjs', 'node:url': 'url.mjs', 'node:fs': 'fs.mjs' };
      if (!allowed[name]) throw new Error(`Unapproved Node dependency reached browser: ${name}`);
      return { path: path.join(here, 'shims', allowed[name]) };
    });
    builder.onResolve({ filter: /\/shared\/cli\.mjs$|^\.\/cli\.mjs$|^\.\.\/shared\/cli\.mjs$/ }, () => ({ path: 'chart:cli', namespace: 'chart' }));
    builder.onResolve({ filter: /brand-marks\.mjs$/ }, () => ({ path: path.join(here, 'brand-marks.mjs') }));
    builder.onLoad({ filter: /toolkit-validation\.mjs$/ }, async ({ path: filename }) => {
      let contents = await read(filename);
      contents = replaceStatement(contents, 'ROOT', "export const ROOT='/prototype';");
      contents = replaceStatement(contents, 'VENDOR', "export const VENDOR='/archify';");
      contents = replaceStatement(contents, 'ASSETS', "export const ASSETS='/upstream';");
      contents = replaceStatement(contents, 'nativeSchema', `async function nativeSchema(type,data,audit) { if(audit)audit.adapterNativeSchemaChecks++; try { validateSchema(type,data); } catch(error) { fail('native/schema',error.message,{diagnostics:error.archifyDiagnostics??[]}); } }`);
      contents = `import {validateSchema} from ${JSON.stringify(pathToFileURL(path.join(archify, 'renderers/shared/validator.mjs')).href)};\n${contents}`;
      return { contents, loader: 'js', resolveDir: path.dirname(filename) };
    });
    builder.onLoad({ filter: /\.mjs$/ }, async ({ path: filename }) => {
      if (!filename.startsWith(archify + path.sep)) return undefined;
      let contents = replaceModuleUrl(await read(filename), filename);
      if (filename.endsWith(`${path.sep}diagnostics.mjs`)) {
        // Keep classification/recording; Node's stderr/process exception boundary is not a browser contract.
        const ast = parse(contents);
        const boundary = ast.statements.find((node) => statementName(node) === 'readerSignal');
        if (!boundary) throw new Error('Pinned diagnostic boundary changed');
        contents = contents.slice(0, boundary.getStart(ast)) + '\nexport function installRendererDiagnosticBoundary() {}\nexport function resetDiagnostics() { recorded=[];recordedKeys=new Set();recordedByMessage=new Map();recordingSuppressionDepth=0; }';
      }
      if (filename.endsWith(`${path.sep}i18n.mjs`)) contents += '\nexport function resetDocumentCatalogs(){DOCUMENT_CATALOGS.clear();}\n';
      if (nativeTypes.some((type) => filename.endsWith(`${path.sep}${type}${path.sep}render-${type}.mjs`))) {
        // Imports remain shared and immutable. Every renderer-owned top-level binding executes afresh per request.
        const ast = parse(contents, filename);
        const imports = ast.statements.filter(ts.isImportDeclaration).map((node) => node.getText(ast));
        const body = ast.statements.filter((node) => !ts.isImportDeclaration(node)).map((node) => node.getText(ast));
        contents = `${imports.join('\n')}\nexport async function run(){\n${body.join('\n')}\n}`;
      }
      return { contents, loader: 'js', resolveDir: path.dirname(filename) };
    });
  },
};

await mkdir(output, { recursive: true });
await build({
  absWorkingDir: root, entryPoints: [path.join(here, 'renderer.mjs')], outfile: path.join(output, 'renderer.js'),
  bundle: true, platform: 'browser', format: 'iife', target: 'chrome112', minify: true,
  sourcemap: false, legalComments: 'eof', plugins: [plugin], inject: [path.join(here, 'shims/environment.mjs')],
});
await copyFile(path.join(here, 'index.html'), path.join(output, 'index.html'));
for (const name of ['vega', 'vega-lite', 'vega-embed']) {
  await copyFile(path.join(source, `upstream/charts/${name}.min.js`), path.join(output, `${name}.min.js`));
}
// Android owns its catalog/forms. Building browser assets must not restore the
// upstream prototype catalog over newer Android-only presentation branches.
const notices = [
  ...['LICENSE', 'LICENSE-MIT', 'NOTICE', 'THIRD_PARTY_NOTICES.md', 'assets/JetBrainsMono-OFL.txt'].map((name) => [name, path.join(archify, name)]),
  ['MECE-LICENSE', path.join(source, 'upstream/mece-decompose/LICENSE')],
  ...['vega', 'vega-lite', 'vega-embed'].map((name) => [`${name}-LICENSE`, path.join(source, `upstream/charts/${name}-LICENSE`)]),
];
await writeFile(path.join(output, 'THIRD_PARTY_NOTICES.txt'), (await Promise.all(notices.map(async ([name, file]) => `===== ${name} =====\n${await read(file)}`))).join('\n\n'), 'utf8');
console.log(`Built fixed offline chart assets: ${output}`);
