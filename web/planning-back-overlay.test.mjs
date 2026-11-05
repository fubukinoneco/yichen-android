import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { PLANNING_BACK_ENTRIES, transformPlanningBack, planningBackOverlay } from "./planning-back-overlay.mjs";

const root = path.dirname(fileURLToPath(import.meta.url));
const directory = path.resolve(root, "../components/planning/current/apps/yichen-desktop-ui/src/modules/planning");
const sources = new Map(await Promise.all(PLANNING_BACK_ENTRIES.map(async ([name]) =>
  [name, await readFile(path.join(directory, name), "utf8")])));
const portSource = await readFile(path.resolve(root, "../components/planning/mobile/back-port.ts"), "utf8");
const moduleCode = ts.transpileModule(portSource, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 } }).outputText;
const { createPlanningBackPort } = await import(`data:text/javascript;base64,${Buffer.from(moduleCode).toString("base64")}`);

function findFunction(source, file, name) {
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  return tree.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === name);
}
function closeDeclaration(fn) {
  return fn.body.statements.filter(ts.isVariableStatement).flatMap((node) => [...node.declarationList.declarations])
    .find((node) => ts.isIdentifier(node.name) && node.name.text === "close");
}
const print = (node) => ts.createPrinter().printNode(ts.EmitHint.Unspecified, node, node.getSourceFile());
function tokens(node) {
  const scanner = ts.createScanner(ts.ScriptTarget.Latest, true, ts.LanguageVariant.JSX, print(node));
  const result = [];
  while (scanner.scan() !== ts.SyntaxKind.EndOfFileToken) result.push(scanner.getTokenText());
  return result;
}

test("five exact current source entries only add committed hooks, preserving cancellation", () => {
  for (const [file, name, kind] of PLANNING_BACK_ENTRIES) {
    const before = findFunction(sources.get(file), file, name);
    const output = transformPlanningBack(sources.get(file), file);
    const after = findFunction(output, file, name);
    const importLine = output.split("\n")[0];
    assert.match(importLine, /from "yichen-android-planning-back"/);
    assert.equal(after.body.statements.length, before.body.statements.length + 1);
    if (kind === "editor") assert.deepEqual(tokens(closeDeclaration(before)), tokens(closeDeclaration(after)));
    else assert.match(output, /__yichenPlanningBack\(editor !== null \|\| auxiliary !== null\)/);
  }
});

test("source drift, duplicate anchors and already-overlaid input fail rather than guessing", () => {
  const editor = sources.get("planning-editor.tsx");
  assert.throws(() => transformPlanningBack(editor.replace("const close =", "const renamedClose ="), "planning-editor.tsx"), /overlay_shape/);
  assert.throws(() => transformPlanningBack(editor.replace("const close =", "const close = () => {}; const close ="), "planning-editor.tsx"), /overlay_shape/);
  assert.throws(() => transformPlanningBack(transformPlanningBack(editor, "planning-editor.tsx"), "planning-editor.tsx"), /overlay_shape/);
  assert.throws(() => transformPlanningBack(editor, "other-editor.tsx"), /overlay_shape/);
  const page = sources.get("planning-page.tsx");
  assert.throws(() => transformPlanningBack(page.replace("[auxiliary, setAuxiliary]", "[changed, setAuxiliary]"), "planning-page.tsx"), /overlay_shape/);
});

test("unknown and ambiguous committed state cannot masquerade as no layer", () => {
  const port = createPlanningBackPort();
  assert.throws(() => port.handleBack(), /back_state_unavailable/);
  const clear = port.registerPage(false);
  assert.equal(port.handleBack(), false);
  clear();
  port.registerPage(true);
  assert.throws(() => port.handleBack(), /back_state_unavailable/);
  const one = port.registerEditor(() => assert.fail("ambiguous callback executed"));
  const two = port.registerEditor(() => assert.fail("ambiguous callback executed"));
  assert.throws(() => port.handleBack(), /back_state_unavailable/);
  one(); two(); port.dispose();
  assert.throws(() => port.handleBack(), /back_state_unavailable/);
});

test("committed owner cleanup cannot unregister a newer page or another editor", () => {
  const port = createPlanningBackPort();
  const old = port.registerPage(false);
  port.registerPage(true); old();
  let count = 0;
  const clear = port.registerEditor(() => { count += 1; });
  assert.equal(port.handleBack(), true); assert.equal(count, 1);
  clear(); assert.throws(() => port.handleBack(), /back_state_unavailable/);
  port.registerPage(false); assert.equal(port.handleBack(), false);
});

for (const [file, name, kind] of PLANNING_BACK_ENTRIES.filter((entry) => entry[2] === "editor")) {
  test(`${name}: Back delegates real clean/dirty/unknown/busy cancellation body`, () => {
    const declaration = closeDeclaration(findFunction(sources.get(file), file, name));
    const body = ts.transpileModule(`const cancel = ${print(declaration.initializer)};`, {
      compilerOptions: { target: ts.ScriptTarget.ES2022 },
    }).outputText;
    function invoke(values) {
      let closed = 0; let confirmation = null;
      const state = { dirty: false, unsafe: false, uncertain: false, busy: false, repeatState: { busy: false, uncertain: false },
        mutation: { busy: false, uncertain: false }, settlement: null, working: { current: false }, ...values };
      const factory = new Function(...Object.keys(state), "onClose", "setConfirm", `${body}; return cancel;`);
      const cancel = factory(...Object.values(state), () => { closed += 1; }, (value) => { confirmation = value; });
      const port = createPlanningBackPort(); port.registerPage(true); port.registerEditor(cancel);
      assert.equal(port.handleBack(), true);
      return { closed, confirmation };
    }
    assert.deepEqual(invoke({}), { closed: 1, confirmation: null });
    const taskTree = file === "planning-task-tree-editor.tsx";
    assert.deepEqual(invoke(taskTree ? { unsafe: true } : { dirty: true }), { closed: 0, confirmation: taskTree ? "close" : "discard" });
    assert.deepEqual(invoke(taskTree ? { unsafe: true } : file === "planning-editor.tsx" ? { uncertain: true } : { mutation: { busy: false, uncertain: true } }),
      { closed: 0, confirmation: taskTree ? "close" : "discard" });
    assert.deepEqual(invoke(file === "planning-editor.tsx" || taskTree ? { busy: true } : { mutation: { busy: true, uncertain: false } }),
      { closed: 0, confirmation: null });
  });
}

test("build plugin transforms exactly the five approved files and checks complete coverage", async () => {
  const callbacks = {};
  planningBackOverlay(root).setup({
    onStart(fn) { callbacks.start = fn; }, onEnd(fn) { callbacks.end = fn; },
    onResolve(_options, fn) { callbacks.resolve = fn; }, onLoad(_options, fn) { callbacks.load = fn; },
  });
  callbacks.start();
  assert.equal(callbacks.end({ errors: [] }).errors[0].text, "planning.android_back_overlay_incomplete");
  assert.ok(callbacks.resolve({ importer: path.join(directory, "unapproved.tsx") }).errors);
  for (const [file] of PLANNING_BACK_ENTRIES) {
    const loaded = await callbacks.load({ path: path.join(directory, file) });
    assert.equal(loaded.loader, "tsx"); assert.equal(loaded.resolveDir, directory);
    assert.match(callbacks.resolve({ importer: path.join(directory, file) }).path, /back-hooks\.tsx$/);
  }
  assert.equal(callbacks.end({ errors: [] }), undefined);
  assert.equal(await callbacks.load({ path: path.join(root, "planning-page.tsx") }), undefined);
});

test("wrappers never register a second editor and the unsaved draft owns its own hook", async () => {
  const basic = transformPlanningBack(sources.get("planning-editor.tsx"), "planning-editor.tsx");
  const task = transformPlanningBack(sources.get("planning-task-tree-editor.tsx"), "planning-task-tree-editor.tsx");
  assert.doesNotMatch(print(findFunction(basic, "planning-editor.tsx", "PlanningEditor")), /__yichenPlanningBack/);
  assert.doesNotMatch(print(findFunction(task, "planning-task-tree-editor.tsx", "PlanningTaskTreeEditor")), /__yichenPlanningBack/);
  const draft = await readFile(path.resolve(root, "../components/planning/mobile/task-draft-editor.tsx"), "utf8");
  assert.match(draft, /useAndroidPlanningEditorBack\(close\)/);
});
