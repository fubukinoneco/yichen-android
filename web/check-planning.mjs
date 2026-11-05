import ts from "typescript";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.dirname(fileURLToPath(import.meta.url));
const dependency = (name) => path.join(root, "node_modules", name).replaceAll("\\", "/");
const program = ts.createProgram([
  path.join(root, "../components/planning/mobile/index.tsx"),
  path.join(root, "src/planning-sidebar.tsx"),
  path.join(root, "src/planning-page.ts"),
  path.join(root, "src/planning-assets.d.ts"),
  path.join(root, "src/page-host.ts"),
], {
  target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext,
  moduleResolution: ts.ModuleResolutionKind.Bundler, jsx: ts.JsxEmit.ReactJSX,
  strict: true, noEmit: true, skipLibCheck: true, types: [],
  lib: ["lib.es2022.d.ts", "lib.dom.d.ts", "lib.dom.iterable.d.ts"],
  paths: {
    react: [dependency("@types/react/index.d.ts")],
    "react/*": [dependency("@types/react/*")],
    "react-dom/*": [dependency("@types/react-dom/*")],
    "lucide-react": [dependency("lucide-react/dist/lucide-react.d.ts")],
    "chart.js": [dependency("chart.js/dist/types.d.ts")],
  },
});
const diagnostics = ts.getPreEmitDiagnostics(program);
if (diagnostics.length) {
  console.error(ts.formatDiagnosticsWithColorAndContext(diagnostics, {
    getCurrentDirectory: () => root, getCanonicalFileName: (name) => name, getNewLine: () => "\n",
  }));
  process.exitCode = 1;
} else console.log(JSON.stringify({ passed: true, contract: "planning_and_page_host_strict_types", files: program.getSourceFiles().length }));
