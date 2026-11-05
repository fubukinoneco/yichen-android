import assert from "node:assert/strict";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

// Real page adapter body with labelled mount/transport ports, never native weather or location.
globalThis.window = {};
const state = globalThis.__weatherBridge = { calls: [], pending: [], weather: [], disposed: false };
const compiled = await build({ entryPoints: [fileURLToPath(new URL("src/planning-page.ts", import.meta.url))], bundle: true, platform: "node", format: "esm", write: false,
  plugins: [{ name: "weather-bridge-ports", setup(builder) {
    builder.onResolve({ filter: /mobile\/index\.js$/ }, () => ({ path: "mount", namespace: "fixture" }));
    builder.onResolve({ filter: /native-host\.js$/ }, () => ({ path: "host", namespace: "fixture" }));
    builder.onLoad({ filter: /.*/, namespace: "fixture" }, args => ({ loader: "js", contents: args.path === "host"
      ? `export function invokeHost(operation,payload){const s=globalThis.__weatherBridge;s.calls.push({operation,payload});if(operation==="presentation.weather_snapshot"&&!payload.from)return Promise.resolve({status:"off"});return new Promise(resolve=>s.pending.push(resolve));}`
      : `export function mount(element,host){const s=globalThis.__weatherBridge;s.host=host;return {setWeather(value){s.weather.push(value)},setForeground(){},setDisplayPercent(){},setTimeZone(){},dispose(){s.disposed=true},refresh(){},handleBack(){return false},open(){},createPlanningItem(){},planningChanged(){}}}` }));
  } }],
});
const { mountNativePlanningPage } = await import(`data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString("base64")}`);
await mountNativePlanningPage({ dataset: {} }, "fixture-scope", "fixture-workspace", undefined, 100);
assert.deepEqual(state.calls, [{ operation: "presentation.weather_snapshot", payload: {} }]);
const range = { from: "2026-09-28", through: "2026-11-08" };
state.host.onCalendarOpen(range);
assert.equal(state.calls.at(-1).operation, "presentation.weather_calendar_open");
window.yichenComponent.setWeather({ status: "ready", updatedAt: "fresh" });
state.pending.shift()({ status: "loading", updatedAt: "older" });
await new Promise(resolve => setImmediate(resolve));
assert.deepEqual(state.weather, [{ status: "ready", updatedAt: "fresh" }]);
state.host.onWeatherRange(range);
assert.deepEqual(state.calls.at(-1), { operation: "presentation.weather_snapshot", payload: range });
state.pending.shift()({ status: "ready", updatedAt: "range" });
await new Promise(resolve => setImmediate(resolve));
assert.equal(state.weather.at(-1).updatedAt, "range");
const before = state.calls.length;
window.yichenComponent.setForeground(true);
assert.equal(state.calls.length, before);
state.host.onRefreshWeather(range);
assert.equal(state.calls.at(-1).operation, "presentation.weather_refresh");
window.yichenComponent.dispose();
state.pending.shift()({ status: "ready", updatedAt: "disposed" });
await new Promise(resolve => setImmediate(resolve));
assert.equal(state.weather.at(-1).updatedAt, "range");
assert.equal(state.disposed, true);
console.log(JSON.stringify({ passed: true, contract: "weather_snapshot_is_read_only_entry_and_explicit_refresh_are_distinct_new_push_wins_late_reply_and_dispose", synthetic_ports: true, location_or_network_attempts: 0 }));
