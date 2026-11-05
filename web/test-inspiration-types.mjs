import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const root = path.dirname(fileURLToPath(import.meta.url));
const android = path.dirname(root);
const targets = ["components/inspiration/mobile/view.tsx", "components/inspiration/mobile/entry.tsx",
  "components/inspiration/mobile/presentation.ts", "components/inspiration/mobile/text-save.tsx",
  "web/src/inspiration.ts", "web/tests/inspiration-ui-fixture.tsx", "web/tests/inspiration-style-imports.d.ts"].map(name => path.join(android, name));
const options = { strict: true, noEmit: true, skipLibCheck: true, target: ts.ScriptTarget.ES2022,
  module: ts.ModuleKind.ESNext, moduleResolution: ts.ModuleResolutionKind.Bundler,
  jsx: ts.JsxEmit.ReactJSX, allowSyntheticDefaultImports: true };
const host = ts.createCompilerHost(options);
const upstream = path.join(android, "components/inspiration/upstream/apps/yichen-desktop-ui");
const desktop = process.env.YICHEN_DESKTOP_UI_SOURCE || upstream;
host.resolveModuleNames = (names, containing) => names.map(name => {
  const normal = ts.resolveModuleName(name, containing, options, host).resolvedModule;
  if (normal) return normal;
  const dependency = ts.resolveModuleName(name, path.join(root, "package.json"), options, host).resolvedModule;
  if (dependency) return dependency;
  const absolute = path.resolve(path.dirname(containing), name);
  if (absolute.startsWith(upstream + path.sep)) {
    // Immutable snapshot omits desktop host types. Read authoritative sources only;
    // do not typecheck unrelated desktop implementation or write to its tree.
    const fallback = path.join(desktop, path.relative(upstream, absolute));
    return ts.resolveModuleName(fallback, containing, options, host).resolvedModule;
  }
  return undefined;
});
const program = ts.createProgram(targets, options, host);
const diagnostics = [...program.getOptionsDiagnostics(), ...program.getSyntacticDiagnostics(),
  ...targets.flatMap(name => program.getSemanticDiagnostics(program.getSourceFile(name)))];
if (diagnostics.length) console.error(ts.formatDiagnosticsWithColorAndContext(diagnostics, {
  getCurrentDirectory: () => android, getCanonicalFileName: name => name, getNewLine: () => "\n",
}));
assert.equal(diagnostics.length, 0, "Strict Android inspiration UI types must pass without emit");
console.log(`Strict inspiration UI contracts passed (${targets.length} affected source files; no emit).`);
