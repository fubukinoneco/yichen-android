import assert from "node:assert/strict";
import { build } from "esbuild";
import test from "node:test";
import { fileURLToPath } from "node:url";

const compiled = await build({
  entryPoints: [fileURLToPath(new URL("../src/native-host.ts", import.meta.url))],
  bundle: true, platform: "node", format: "cjs", write: false,
});

function host() {
  const timers = new Map();
  let id = 0;
  const sent = [];
  const bridge = { onmessage: null, postMessage: (message) => sent.push(JSON.parse(message)) };
  const module = { exports: {} };
  new Function("window", "setTimeout", "clearTimeout", "module", "exports", compiled.outputFiles[0].text)(
    { YichenComponentHost: bridge }, (callback) => { timers.set(++id, callback); return id; },
    (timer) => timers.delete(timer), module, module.exports);
  return { ...module.exports, bridge, timers, sent };
}

test("component and planning host errors retain bounded codes and unknown semantics", async () => {
  for (const code of ["component.page.workbench_activation_pending", "component.page.publication_superseded",
    "component.page.commit_unknown", "planning.revision_conflict"]) {
    const h = host();
    const pending = h.invokeHost("workbench.task.get", { execution_ref: "test-only" });
    h.bridge.onmessage({ data: JSON.stringify({ id: h.sent[0].id, ok: true, result: {
      _host_error: { code, outcome_unknown: true, retryable: true, retryability: "safe" },
    } }) });
    await assert.rejects(pending, (error) => error.code === code && error.outcome_unknown === true &&
      error.retryable === false && error.retryability === "never");
    assert.equal(h.timers.size, 0);
  }
});

test("invalid host error codes are not exposed as arbitrary content", async () => {
  const h = host();
  const pending = h.invokeHost("workbench.task.get");
  h.bridge.onmessage({ data: JSON.stringify({ id: h.sent[0].id, ok: true,
    result: { _host_error: { code: "<script>invalid</script>" } } }) });
  await assert.rejects(pending, (error) => error.code === "component.host.operation_failed");
});

test("timeout and closing an in-flight host call are unknown, never retry permission", async () => {
  for (const action of ["timeout", "close"]) {
    const h = host();
    const pending = h.invokeHost("workbench.task.submit");
    if (action === "timeout") [...h.timers.values()][0]();
    else h.closeHost();
    await assert.rejects(pending, (error) => error.outcome_unknown === true && error.retryable === false);
  }
});
