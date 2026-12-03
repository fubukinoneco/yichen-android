import assert from "node:assert/strict";
import test from "node:test";
import { createMobileHostPorts, createMobileRuntime, MAX_PREVIEW_BYTES, selectPromptImages } from "../mobile/host-adapter.js";

test("all five workbench operations preserve original caller DTOs", async () => {
  const calls: Array<[string, object]> = [];
  const host = createMobileHostPorts(async (operation, payload) => { calls.push([operation, payload]); return { unchanged: true }; });
  const operations = ["workbench.task.submit", "workbench.task.get", "workbench.task.cancel", "workbench.terminal_report.pull", "workbench.terminal_report.ack"];
  const methods = [host.workbench.taskSubmit, host.workbench.taskGet, host.workbench.taskCancel, host.workbench.terminalReportPull, host.workbench.terminalReportAck];
  for (let index = 0; index < methods.length; index++) {
    const request = { original: { rows: 64, fields: 32 }, execution_ref: "test-ref" };
    assert.deepEqual(await methods[index](request as never), { unchanged: true });
    assert.deepEqual(calls[index], [operations[index], request]);
    assert.equal(calls[index][1], request);
  }
});

test("runtime gets host-owned instance ID and preserves original CAS error code", async () => {
  let id = "native-instance";
  const calls: Array<[string, object]> = [];
  const runtime = createMobileRuntime(async (operation, payload) => {
    calls.push([operation, payload]);
    if (operation === "instance.status.publish") throw new Error("component.instance_status_revision_conflict");
    return { instance: { instance_id: id, revision: 4 } };
  });
  assert.throws(() => runtime.instanceId, /not_initialized/);
  assert.equal((await runtime.getStatus()).instance.revision, 4);
  assert.equal(runtime.instanceId, "native-instance");
  await assert.rejects(() => runtime.publishStatus(4, { safe_fields: [] }), /component.instance_status_revision_conflict/);
  assert.deepEqual(calls[1], ["instance.status.publish", { expected_revision: 4, draft: { safe_fields: [] } }]);
  id = "other-native-instance";
  await assert.rejects(() => runtime.getStatus(), /instance_scope_changed/);
});

test("ordinary projection handoff is distinct from explicit destruction", async () => {
  const runtime = createMobileRuntime(async () => ({ instance: { instance_id: "native", revision: 1 } }));
  const reasons: string[] = [];
  const unregister = runtime.registerProjectionHandoff(async (context) => { reasons.push(context.reason); });
  await runtime.handoff("suspend");
  await runtime.handoff("projection_transfer");
  await runtime.handoff("instance_destroy");
  unregister();
  await runtime.handoff("suspend");
  assert.deepEqual(reasons, ["suspend", "projection_transfer", "instance_destroy"]);
});

function attachment(preview_base64: unknown = null) {
  return { binding: { asset_id: "native_image", handle: { handle_id: "native_handle", kind: "image", mime_type: "image/png",
    display_name: "original.png", size_bytes: 128, sha256: "a".repeat(64), expires_at_unix_ms: 5000 } },
    preview_base64, preview_mime_type: "image/jpeg" };
}

test("images preserve original binding while optional small preview is separate", async () => {
  const selected = attachment("/9j/AA==");
  const result = await selectPromptImages(async (operation, payload) => {
    assert.equal(operation, "file_picker.select_images"); assert.deepEqual(payload, {});
    return { attachments: [selected, attachment()] };
  });
  assert.equal(result[0].binding, selected.binding);
  assert.deepEqual(Array.from(result[0].previewBytes!), [255, 216, 255, 0]);
  assert.equal(result[1].previewBytes, null);
  assert.equal("preview_base64" in result[0].binding, false);
});

test("picker decodes eight previews at the existing per-image byte limit", async () => {
  const bytes = Buffer.alloc(MAX_PREVIEW_BYTES, 255);
  const attachments = Array.from({ length: 8 }, () => attachment(bytes.toString("base64")));
  const result = await selectPromptImages(async () => ({ attachments }));
  assert.equal(result.length, 8);
  for (const [index, image] of result.entries()) {
    assert.equal(image.binding, attachments[index].binding);
    assert.deepEqual(image.previewBytes, Uint8Array.from(bytes));
  }
});

test("picker cancel is empty, but errors and invalid selection never become fake empty success", async () => {
  assert.deepEqual(await selectPromptImages(async () => ({ attachments: [] })), []);
  await assert.rejects(() => selectPromptImages(async () => { throw new Error("native.picker_failed"); }), /native.picker_failed/);
  await assert.rejects(() => selectPromptImages(async () => ({ attachments: Array.from({ length: 9 }, () => attachment()) })), /invalid_image_selection/);
  await assert.rejects(() => selectPromptImages(async () => ({ attachments: [attachment(Buffer.alloc(MAX_PREVIEW_BYTES + 1).toString("base64"))] })), /invalid_image_preview/);
  await assert.rejects(() => selectPromptImages(async () => ({ attachments: [attachment("bad!")] })), /invalid_image_preview/);
  await assert.rejects(() => selectPromptImages(async () => ({ attachments: [{ ...attachment("AQ=="), preview_mime_type: "text/plain" }] })), /invalid_preview_mime/);
});

test("original disabled exporter cannot create XLSX or silently save", async () => {
  const host = createMobileHostPorts(async () => { throw new Error("No host call expected"); });
  await assert.rejects(() => host.exporter.createXlsx({ sheetName: "test", columns: [], rows: [] }), /xlsx_unavailable/);
  assert.deepEqual(await host.exporter.saveAs({ suggestedName: "test.txt", mimeType: "text/plain", extension: "txt", bytes: new Uint8Array() }),
    { status: "failed", code: "inspiration.desktop_export_unavailable" });
});
