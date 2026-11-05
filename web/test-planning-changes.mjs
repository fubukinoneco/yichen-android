import assert from "node:assert/strict";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

// Original PlanningRuntime is real; only React rendering and the native boundary are scripted.
globalThis.window = {};
const state = globalThis.__planningChangeView = { roots: 0, renders: [], unmounts: 0 };
const runtimePath = fileURLToPath(new URL("../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/api.ts", import.meta.url));
const compiled = await build({
  entryPoints: [fileURLToPath(new URL("../components/planning/mobile/index.tsx", import.meta.url))],
  bundle: true, platform: "node", format: "esm", write: false, jsx: "automatic",
  nodePaths: [fileURLToPath(new URL("node_modules", import.meta.url))],
  plugins: [{ name: "actual-runtime-scripted-render", setup(builder) {
    builder.onResolve({ filter: /^(react-dom\/client|react\/jsx-runtime)$/ }, args => ({ path: args.path, namespace: "fixture" }));
    builder.onResolve({ filter: /current\/.*\/planning\/index\.js$/ }, () => ({ path: "planning", namespace: "fixture" }));
    builder.onLoad({ filter: /.*/, namespace: "fixture" }, args => ({ contents: args.path === "planning"
      ? `export {createPlanningRuntime} from ${JSON.stringify(runtimePath)}; export const PlanningPage=()=>null,PlanningSidebar=()=>null;`
      : args.path === "react-dom/client"
      ? "export function createRoot(){globalThis.__planningChangeView.roots++;return {render(value){globalThis.__planningChangeView.renders.push(value)},unmount(){globalThis.__planningChangeView.unmounts++}}}"
      : "export const jsx=(type,props)=>({type,props}),jsxs=jsx;", loader: "js", resolveDir: fileURLToPath(new URL("..", import.meta.url)) }));
    builder.onLoad({ filter: /\.css$/ }, () => ({ contents: "", loader: "js" }));
  } }],
});
const { mount } = await import(`data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString("base64")}`);
let cursor = 0;
let reads = 0;
let mutations = 0;
let snapshots = 0;
let resolveSnapshot;
const page = mount({}, { scopeKey: "scope:1", workspaceId: "workspace", timeZone: "UTC", invoke: async (command) => {
  if (command === "presentation.change_snapshot") {
    snapshots += 1;
    return await new Promise(resolve => { resolveSnapshot = resolve; });
  }
  if (command === "planning.items.list") { reads += 1; return { items: [], change_cursor: cursor }; }
  if (command === "planning.task.create") { mutations += 1; cursor += 1; return { receipt: { change_cursor: cursor } }; }
  throw new Error(`unexpected command ${command}`);
} });
const first = state.renders[0].props.children;
const runtime = first.props.runtime;
const refreshed = [];
const observed = [];
runtime.subscribeChanged(change => { observed.push(change.changeCursor); refreshed.push(runtime.itemsList({})); });
await runtime.itemsList({});
assert.equal(reads, 1);
assert.equal(page.planningChanged({ scopeKey: "scope:1", changeCursor: 0 }), false);
cursor = 1;
assert.equal(page.planningChanged({ scopeKey: "scope:1", changeCursor: 1 }), true);
await Promise.all(refreshed);
assert.equal(reads, 2);
assert.equal(page.planningChanged({ scopeKey: "scope:1", changeCursor: 1 }), false);
assert.equal(page.planningChanged({ scopeKey: "old:1", changeCursor: 900 }), false);
assert.equal(page.planningChanged({ scopeKey: "scope:1", changeCursor: 1.5 }), false);
assert.equal(reads, 2);
await runtime.taskCreate({});
assert.equal(mutations, 1);
page.planningChanged({ scopeKey: "scope:1", changeCursor: cursor });
await Promise.all(refreshed);
assert.deepEqual(observed, [1, 2]);
assert.equal(reads, 3, "a write receipt and its native signal must invalidate only once");
page.open({ view: "tasks", itemId: "editor-item" });
page.setTimeZone("Asia/Hong_Kong");
assert.equal(state.roots, 1);
assert.equal(state.renders.at(-1).props.children.props.runtime, runtime);
assert.deepEqual(state.renders.at(-1).props.children.props.initialTarget, { view: "tasks", itemId: "editor-item" });
const beforeResume = reads;
const pending = page.refresh();
assert.equal(page.refresh(), pending);
assert.equal(snapshots, 1);
page.setForeground(false);
cursor = 3;
resolveSnapshot({ scope_key: "scope:1", change_cursor: 3 });
assert.equal(await pending, false);
assert.equal(page.planningChanged({ scopeKey: "scope:1", changeCursor: 3 }), false);
assert.equal(reads, beforeResume);
page.setForeground(true);
const resume = page.refresh();
resolveSnapshot({ scope_key: "scope:1", change_cursor: 3 });
assert.equal(await resume, true);
await Promise.all(refreshed);
assert.equal(reads, beforeResume + 1);
const unchanged = page.refresh();
resolveSnapshot({ scope_key: "scope:1", change_cursor: 3 });
assert.equal(await unchanged, false);
assert.equal(reads, beforeResume + 1);
const foreign = page.refresh();
resolveSnapshot({ scope_key: "other:9", change_cursor: 100 });
assert.equal(await foreign, false);
const malformed = page.refresh();
resolveSnapshot({ scope_key: "scope:1", change_cursor: 100, renderer_authorized: true });
assert.equal(await malformed, false);
assert.equal(reads, beforeResume + 1);
const closed = page.refresh();
page.dispose();
resolveSnapshot({ scope_key: "scope:1", change_cursor: 100 });
assert.equal(await closed, false);
assert.equal(state.unmounts, 1);
assert.equal(page.planningChanged({ scopeKey: "scope:1", changeCursor: 100 }), false);
await assert.rejects(runtime.itemsList({}), /scope has closed/);
console.log(JSON.stringify({ passed: true, original_runtime: true, scripted_renderer_and_native_boundary: true,
  same_root_runtime_target: true, cursor_scope_foreground_and_late_reply: true, write_signal_deduplicated: true, model_calls: 0 }));
