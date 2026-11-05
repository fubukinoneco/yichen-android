import assert from "node:assert/strict";
import test from "node:test";
import { InspirationGeneratorController } from "../upstream/components/system/yichen.inspiration_generator/frontend/controller.js";
import { renderRowCombination } from "../upstream/components/system/yichen.inspiration_generator/frontend/combination-parser.js";
import type { ComponentSnapshot, TemplateDefinition } from "../upstream/components/system/yichen.inspiration_generator/frontend/model.js";
import { createMobileHostPorts } from "../mobile/host-adapter.js";
import { combinedTextForExport, copyCombinedText, saveCombinedText, textFileName } from "../mobile/text-export.js";

const template: TemplateDefinition = {
  schema_version: "1", template_id: "mobile.export.test", template_revision: 1,
  name: "完整组合", task_instruction: "Generate every row.", built_in: false,
  row_axis: { axis_id: "topic", label: "主题", entries: Array.from({ length: 32 }, (_, index) => ({
    row_entry_id: `row_${index}`, label: `主题${index}`, description: "", order: index,
  })) },
  fields: [{ field_id: "idea", label: "创意", explanation: { parts: [{ kind: "text", text: "short idea" }] },
    required: true, max_length: 80, order: 0 }],
  combination_pattern: "{{原样}} {主题}\n{创意}",
};

async function generatedCombination() {
  const requests = new Map<string, any>();
  let counter = 0;
  const host = createMobileHostPorts(async (operation, payload) => {
    if (operation === "workbench.task.submit") {
      const ref = `task:${String(++counter).padStart(64, "0")}`;
      requests.set(ref, payload);
      return { admitted: true, execution_ref: ref };
    }
    if (operation === "workbench.task.get") return { disposition: "final", task: { lifecycle_state: "terminal", terminal_disposition: "completed" } };
    if (operation === "workbench.terminal_report.pull") {
      const request = requests.get(String(payload.execution_ref));
      const data = request.context.task_input;
      const result = { schema_version: "1", generation_session_id: data.generation_session_id, round_id: data.round_id,
        round_index: data.round_index, rows: data.row_axis.entries.map((entry: { row_entry_id: string }) => ({
          row_entry_id: entry.row_entry_id, values: { idea: `原文第${data.round_index}轮 \"${entry.row_entry_id}\" 😀` },
        })) };
      return { reports: [{ schema_version: "terminal-report.v1", report_ref: `terminal-report:${String(payload.execution_ref).slice(-64)}`,
        execution_ref: payload.execution_ref, external_task_ref: request.external_task_ref, task_port_ref: "port:component-inspiration",
        result_summary: JSON.stringify(result), terminal_disposition: "completed", finalized_at_unix_ms: 2,
        acceptance_coverage_verified: true, required_evidence_committed: true, structured_self_review_committed: true,
        artifacts: [], artifact_count: 0, artifacts_truncated: false, errors: [], error_count: 0, errors_truncated: false,
        final_record_sha256: "a".repeat(64), report_sha256: "b".repeat(64) }] };
    }
    if (operation === "workbench.terminal_report.ack") return { acknowledged: true };
    throw new Error(`Unexpected test-only operation: ${operation}`);
  });
  const controller = new InspirationGeneratorController({ template, workbench: host.workbench, createRequestId: () => `request-${++counter}`, wait: async () => undefined });
  await controller.generate(2);
  controller.combine();
  return controller.getSnapshot();
}

test("TXT preserves all 64 actual original-parser combinations beyond the 50-row visible page", async () => {
  const snapshot = await generatedCombination();
  assert.equal(snapshot.session?.phase, "combine");
  const rows = snapshot.session!.rounds.flatMap((round) => round.rows);
  assert.equal(rows.length, 64);
  const expected = snapshot.session!.rounds.flatMap((round) => round.rows.map((row) =>
    renderRowCombination(snapshot.session!.template, template.row_axis.entries.find((entry) => entry.row_entry_id === row.row_entry_id)!, row))).join("\n\n");
  assert.equal(combinedTextForExport(snapshot, "combine"), expected);
  const calls: Array<[string, object]> = [];
  const unchanged = JSON.stringify(snapshot);
  const saved = await saveCombinedText(async (operation, payload) => {
    calls.push([operation, payload]); return { saved: true, display_name: "完整组合.txt" };
  }, snapshot, "combine", "完整组合");
  assert.deepEqual(saved, { saved: true, display_name: "完整组合.txt" });
  assert.deepEqual(calls, [["file_export.save_text", { suggested_name: "完整组合.txt", text: expected }]]);
  assert.equal(JSON.stringify(snapshot), unchanged);
});

test("cancelled or failed native save keeps the same original results", async () => {
  const snapshot = await generatedCombination();
  const before = JSON.stringify(snapshot);
  assert.deepEqual(await saveCombinedText(async () => ({ saved: false }), snapshot, "combine", "test"), { saved: false });
  await assert.rejects(() => saveCombinedText(async () => { throw new Error("native.write_failed"); }, snapshot, "combine", "test"), /native.write_failed/);
  assert.equal(JSON.stringify(snapshot), before);
});

test("non-combination stages and empty/rejected output never save or copy", async () => {
  const snapshot = await generatedCombination();
  const forbidden = async () => { throw new Error("Host must not be called"); };
  assert.deepEqual(await saveCombinedText(forbidden, snapshot, "results", "test"), { saved: false });
  assert.equal(await copyCombinedText(forbidden, snapshot, "setup"), false);
  const empty: ComponentSnapshot = { ...snapshot, session: null };
  assert.deepEqual(await saveCombinedText(forbidden, empty, "combine", "test"), { saved: false });
  for (const round of snapshot.session!.rounds) for (const row of round.rows) row.status = "rejected";
  assert.deepEqual(await saveCombinedText(forbidden, snapshot, "combine", "test"), { saved: false });
});

test("explicit write-only copy shares unchanged complete combination text", async () => {
  const snapshot = await generatedCombination();
  const calls: Array<[string, object]> = [];
  assert.equal(await copyCombinedText(async (operation, payload) => { calls.push([operation, payload]); return {}; }, snapshot, "combine"), true);
  assert.deepEqual(calls, [["clipboard.write_text", { text: combinedTextForExport(snapshot, "combine") }]]);
  assert.equal(textFileName(""), "灵感组合.txt");
  assert.equal(textFileName("a/b\\c.txt"), "a b c.txt");
});
