import ts from "typescript";
import path from "node:path";
import { readFile } from "node:fs/promises";

export const PLANNING_BACK_ENTRIES = Object.freeze([
  ["planning-page.tsx", "PlanningPageContent", "page"],
  ["planning-editor.tsx", "PlanningBasicEditor", "editor"],
  ["planning-task-tree-editor.tsx", "PlanningExistingTaskTreeEditor", "editor"],
  ["planning-finance-editor.tsx", "PlanningFinanceEditor", "editor"],
  ["planning-occurrence-editor.tsx", "PlanningOccurrenceEditor", "editor"],
]);

function fail(file) { throw new Error(`planning.android_back_overlay_shape:${file}`); }

export function transformPlanningBack(source, file) {
  const entry = PLANNING_BACK_ENTRIES.find(([name]) => name === path.basename(file));
  if (!entry) fail(file);
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  if (tree.parseDiagnostics.length || source.includes("__yichenPlanningBack")) fail(file);
  const functions = tree.statements.filter((node) => ts.isFunctionDeclaration(node) && node.name?.text === entry[1]);
  if (functions.length !== 1 || !functions[0].body) fail(file);
  const target = functions[0];
  const body = [...target.body.statements];
  const anchors = [];
  for (let index = 0; index < body.length; index += 1) {
    const statement = body[index];
    if (!ts.isVariableStatement(statement)) continue;
    for (const declaration of statement.declarationList.declarations) {
      if (entry[2] === "page" && ts.isArrayBindingPattern(declaration.name)) {
        const name = declaration.name.elements[0]?.name;
        if (name && ts.isIdentifier(name) && ["editor", "auxiliary"].includes(name.text)) {
          if (!declaration.initializer || !ts.isCallExpression(declaration.initializer) ||
              !ts.isIdentifier(declaration.initializer.expression) || declaration.initializer.expression.text !== "useState") fail(file);
          anchors.push([name.text, index]);
        }
      } else if (entry[2] === "editor" && ts.isIdentifier(declaration.name) && declaration.name.text === "close") {
        if (!declaration.initializer || !ts.isArrowFunction(declaration.initializer) ||
            !ts.isBlock(declaration.initializer.body)) fail(file);
        anchors.push(["close", index]);
      }
    }
  }
  const expected = entry[2] === "page" ? ["auxiliary", "editor"] : ["close"];
  if (anchors.length !== expected.length || anchors.map(([name]) => name).sort().join() !== expected.join()) fail(file);
  const hook = entry[2] === "page" ? "useAndroidPlanningPageBack" : "useAndroidPlanningEditorBack";
  const argument = entry[2] === "page"
    ? ts.factory.createBinaryExpression(
        ts.factory.createBinaryExpression(ts.factory.createIdentifier("editor"), ts.SyntaxKind.ExclamationEqualsEqualsToken, ts.factory.createNull()),
        ts.SyntaxKind.BarBarToken,
        ts.factory.createBinaryExpression(ts.factory.createIdentifier("auxiliary"), ts.SyntaxKind.ExclamationEqualsEqualsToken, ts.factory.createNull()))
    : ts.factory.createIdentifier("close");
  body.splice(Math.max(...anchors.map(([, index]) => index)) + 1, 0,
    ts.factory.createExpressionStatement(ts.factory.createCallExpression(ts.factory.createIdentifier("__yichenPlanningBack"), undefined, [argument])));
  const updated = ts.factory.updateFunctionDeclaration(target, target.modifiers, target.asteriskToken, target.name,
    target.typeParameters, target.parameters, target.type, ts.factory.updateBlock(target.body, body));
  const importHook = ts.factory.createImportDeclaration(undefined,
    ts.factory.createImportClause(false, undefined, ts.factory.createNamedImports([
      ts.factory.createImportSpecifier(false, ts.factory.createIdentifier(hook), ts.factory.createIdentifier("__yichenPlanningBack")),
    ])), ts.factory.createStringLiteral("yichen-android-planning-back"));
  const result = ts.factory.updateSourceFile(tree, [importHook, ...tree.statements.map((node) => node === target ? updated : node)]);
  return ts.createPrinter().printFile(result);
}

export function planningBackOverlay(root) {
  const directory = path.resolve(root, "../components/planning/current/apps/yichen-desktop-ui/src/modules/planning");
  const files = new Set(PLANNING_BACK_ENTRIES.map(([name]) => path.join(directory, name)));
  const seen = new Set();
  return { name: "android-planning-original-back", setup(builder) {
    builder.onStart(() => { seen.clear(); });
    builder.onResolve({ filter: /^yichen-android-planning-back$/ }, (args) => {
      if (!files.has(args.importer)) return { errors: [{ text: "planning.android_back_overlay_importer" }] };
      return { path: path.resolve(root, "../components/planning/mobile/back-hooks.tsx") };
    });
    builder.onLoad({ filter: /planning-(?:page|editor|task-tree-editor|finance-editor|occurrence-editor)\.tsx$/ }, async (args) => {
      if (!files.has(args.path)) return;
      const contents = transformPlanningBack(await readFile(args.path, "utf8"), args.path);
      seen.add(args.path);
      return { contents, loader: "tsx", resolveDir: directory };
    });
    builder.onEnd((result) => {
      if (!result.errors.length && seen.size !== files.size)
        return { errors: [{ text: "planning.android_back_overlay_incomplete" }] };
    });
  } };
}
