import assert from "node:assert/strict";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

// Adapter contract only: original business/runtime behavior has separate tests.
globalThis.window = {};
const state = globalThis.__planningProjection = { roots: 0, runtimes: 0, renders: [], disposals: 0, unmounts: 0 };
const compiled = await build({
  entryPoints: [fileURLToPath(new URL("../components/planning/mobile/index.tsx", import.meta.url))],
  bundle: true, platform: "node", format: "esm", write: false, jsx: "automatic",
  nodePaths: [fileURLToPath(new URL("node_modules", import.meta.url))],
  plugins: [{ name: "projection-only", setup(build) {
    build.onResolve({ filter: /^(react-dom\/client|react\/jsx-runtime)$/ }, args => ({ path: args.path, namespace: "fixture" }));
    build.onResolve({ filter: /current\/.*\/planning\/index\.js$/ }, () => ({ path: "planning", namespace: "fixture" }));
    build.onLoad({ filter: /.*/, namespace: "fixture" }, args => ({ contents: args.path === "planning"
      ? "export const PlanningPage=()=>null,PlanningSidebar=()=>null;export function createPlanningRuntime(){globalThis.__planningProjection.runtimes++;return {subscribeChanged(){return ()=>{}},dispose(){globalThis.__planningProjection.disposals++}}}"
      : args.path === "react-dom/client"
      ? "export function createRoot(){globalThis.__planningProjection.roots++;return {render(v){globalThis.__planningProjection.renders.push(v)},unmount(){globalThis.__planningProjection.unmounts++}}}"
      : "export const jsx=(type,props)=>({type,props}),jsxs=jsx;", loader: "js" }));
    build.onLoad({ filter: /\.css$/ }, () => ({ contents: "", loader: "js" }));
  } }],
});
const { mount } = await import(`data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString("base64")}`);
const host = { scopeKey: "test-scope", workspaceId: "test-workspace", invoke: async () => { throw new Error("unexpected business mutation"); }, timeZone: "UTC" };
const page = mount({}, host);
const first = state.renders[0].props.children;
page.open({ view: "tasks", itemId: "test-task" });
page.setTimeZone("Asia/Hong_Kong");
const current = state.renders.at(-1).props.children;
assert.equal(current.type, first.type);
assert.equal(current.props.runtime, first.props.runtime);
assert.equal(current.props.timeZone, "Asia/Hong_Kong");
assert.deepEqual(current.props.initialTarget, { view: "tasks", itemId: "test-task" });
assert.equal(state.roots, 1);
assert.equal(state.runtimes, 1);
const before = state.renders.length;
page.setTimeZone("Asia/Hong_Kong");
assert.equal(state.renders.length, before);
assert.throws(() => page.setTimeZone("invalid-zone"));
assert.equal(state.renders.length, before);
page.dispose(); page.dispose();
assert.equal(state.disposals, 1);
assert.equal(state.unmounts, 1);
assert.throws(() => page.setTimeZone("UTC"), /scope_closed/);
console.log(JSON.stringify({ passed: true, contract: "same_root_runtime_and_component_with_new_timezone_no_business_write", device_timezone_change: "not_tested", model_calls: 0 }));
