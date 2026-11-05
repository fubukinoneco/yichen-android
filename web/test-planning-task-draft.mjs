import assert from "node:assert/strict";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

async function compile(relative) {
  const output = await build({ entryPoints: [fileURLToPath(new URL(relative, import.meta.url))], bundle: true, platform: "node", format: "esm", write: false });
  return import(`data:text/javascript;base64,${Buffer.from(output.outputFiles[0].text).toString("base64")}`);
}
const draft = await compile("../components/planning/mobile/task-draft.ts");
const { attachTaskTreeRuntime } = await compile("../components/planning/mobile/task-tree-runtime.ts");
const resources = await compile("../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/resource-operations.ts");
const checks = [];
async function check(name, run) { await run(); checks.push(name); }
const node = (key, parent = null) => ({ ...draft.newTaskDraftNode(key, parent), title: key });
const nodes = [node("root"), node("a", "root"), node("b", "root"), node("a1", "a"), node("a2", "a"), node("deep", "a1")];

await check("unsaved_grandchildren_preorder", () => assert.deepEqual(draft.taskDraftRows(nodes).map(row => [row.node.key, row.depth]), [["root", 0], ["a", 1], ["a1", 2], ["deep", 3], ["a2", 2], ["b", 1]]));
await check("collapse_keeps_all_drafts", () => { const rows = draft.taskDraftRows(nodes, new Set(["a"])); assert.equal(rows.length, 6); assert.deepEqual(rows.filter(row => row.visible).map(row => row.node.key), ["root", "a", "b"]); });
await check("move_sibling_preserves_subtree", () => assert.deepEqual(draft.taskDraftRows(draft.moveTaskDraft(nodes, "b", -1)).map(row => row.node.key), ["root", "b", "a", "a1", "deep", "a2"]));
await check("reparent_rejects_self_and_descendant", () => { assert.equal(draft.reparentTaskDraft(nodes, "a", "deep"), nodes); assert.equal(draft.reparentTaskDraft(nodes, "a", "a"), nodes); assert.equal(draft.reparentTaskDraft(nodes, "root", "a"), nodes); });
await check("reparent_keeps_descendants_and_content", () => { const rows = draft.taskDraftRows(draft.reparentTaskDraft(nodes, "a1", "b")); assert.equal(rows.find(row => row.node.key === "deep").depth, 3); assert.equal(rows.find(row => row.node.key === "a1").node.parent_key, "b"); });
await check("remove_branch_scope", () => assert.deepEqual([...draft.taskDraftBranchKeys(nodes, "a")], ["a", "a1", "deep", "a2"]));
await check("remove_never_discards_root_or_other_branch", () => { assert.equal(draft.removeTaskDraftBranch(nodes, "root"), nodes); assert.equal(draft.removeTaskDraftBranch(nodes, "missing"), nodes); assert.deepEqual(draft.removeTaskDraftBranch(nodes, "a").map(value => value.key), ["root", "b"]); });
await check("orphan_duplicate_and_disconnected_cycle_rejected", () => { assert.throws(() => draft.taskDraftRows([node("root"), node("lost", "missing")])); assert.throws(() => draft.taskDraftRows([node("root"), node("root", "root")])); assert.throws(() => draft.taskDraftRows([node("root"), node("a", "b"), node("b", "a")])); });
await check("depth5000_no_recursion", () => { const tree = Array.from({ length: 5000 }, (_, i) => node(String(i), i === 0 ? null : String(i - 1))); const rows = draft.taskDraftRows(tree); assert.equal(rows.at(-1).depth, 4999); assert.equal(draft.validateTaskDraft(tree), null); });
await check("field_bytes_and_dates", () => { assert.ok(draft.validateTaskDraft([{ ...node("root"), title: "汉".repeat(342) }])); assert.ok(draft.validateTaskDraft([{ ...node("root"), body: "汉".repeat(5462) }])); assert.ok(draft.validateTaskDraft([{ ...node("root"), task_date: "2026-02-29" }])); assert.equal(draft.validateTaskDraft([{ ...node("root"), task_date: "2028-02-29" }]), null); assert.ok(draft.validateTaskDraft([{ ...node("root"), title: " " }])); });

const request = { mutation_id: "tree-once", parent_task_id: null, expected_parent_revision: null, nodes };
const receipt = { mutation_id: "tree-once", action: "task_tree_create", root_task_id: "saved-root", task_ids: Object.fromEntries(nodes.map(value => [value.key, `saved-${value.key}`])), change_cursor: 4, committed_at_unix_ms: 1792000000000 };
await check("same_runtime_and_scope_cursor", async () => { const changes = []; let disposed = 0; const base = { scopeKey: "owner:1", dispose() { disposed += 1; } }; const runtime = attachTaskTreeRuntime(base, async () => ({ receipt, replayed: false }), change => changes.push(change)); assert.equal(runtime, base); assert.equal((await runtime.taskTreeCreate(request)).receipt, receipt); assert.deepEqual(changes, [{ scopeKey: "owner:1", changeCursor: 4 }]); runtime.dispose(); runtime.dispose(); assert.equal(disposed, 1); await assert.rejects(runtime.taskTreeCreate(request)); });
await check("late_scope_result_never_publishes_or_relabels_commit", async () => { let finish; let published = 0; const runtime = attachTaskTreeRuntime({ scopeKey: "old", dispose() {} }, () => new Promise(resolve => { finish = resolve; }), () => published++); const pending = runtime.taskTreeCreate(request); runtime.dispose(); finish({ receipt }); assert.equal((await pending).receipt, receipt); assert.equal(published, 0); });
await check("receipt_mismatch_not_success", async () => { let published = false; const runtime = attachTaskTreeRuntime({ scopeKey: "owner", dispose() {} }, async () => ({ receipt: { ...receipt, mutation_id: "other" } }), () => { published = true; }); await assert.rejects(runtime.taskTreeCreate(request)); assert.equal(published, false); });
await check("unknown_effect_recovers_by_same_receipt", async () => { const runtime = { scopeKey: "owner" }; let sent = 0; let looked = 0; const result = await resources.executePlanningResourceMutation(runtime, { mutationId: "tree-once", operation: "task_tree_create", label: "test", send: async () => { sent++; throw new Error("lost response"); }, lookup: async () => { looked++; return { receipt }; } }); assert.equal(result, receipt); assert.equal(sent, 1); assert.equal(looked, 1); assert.equal(resources.planningResourceOperations(runtime).length, 0); });
await check("unknown_retains_exact_submission_without_auto_retry", async () => { const runtime = { scopeKey: "owner" }; let sent = 0; const submission = { mutationId: "tree-once", operation: "task_tree_create", label: "test", send: async () => { sent++; throw new Error("lost"); }, lookup: async () => ({ receipt: null }) }; await assert.rejects(resources.executePlanningResourceMutation(runtime, submission)); assert.equal(sent, 1); const pending = resources.planningResourceOperations(runtime); assert.equal(pending.length, 1); assert.equal(pending[0].mutationId, "tree-once"); assert.equal(pending[0].status, "uncertain"); assert.equal(pending[0].send, submission.send); resources.clearPlanningResourceOperations(runtime); });
console.log(JSON.stringify({ passed: true, checks, model_calls: 0, user_data_written: false }, null, 2));
