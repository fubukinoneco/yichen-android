import type { PlanningRuntimePort } from "../current/apps/yichen-desktop-ui/src/modules/planning/api.js";
import type { TaskTreeCreateRequest, TaskTreeReceipt } from "./task-draft.js";

export type TaskTreeRuntime = PlanningRuntimePort & Readonly<{
  taskTreeCreate(request: TaskTreeCreateRequest): Promise<Readonly<{ receipt: TaskTreeReceipt; replayed: boolean }>>;
  taskTreeOperationGet(request: Readonly<{ mutation_id: string }>): Promise<Readonly<{ receipt: TaskTreeReceipt | null; change_cursor: number }>>;
}>;

export function attachTaskTreeRuntime(runtime: PlanningRuntimePort, invoke: (command: string, payload: unknown) => Promise<unknown>, receive: (change: Readonly<{ scopeKey: string; changeCursor: number }>) => unknown): TaskTreeRuntime {
  let closed = false;
  const ensureOpen = () => { if (closed) throw Object.assign(new Error("Planning scope closed"), { code: "planning.scope_closed" }); };
  const accept = (receipt: TaskTreeReceipt | null, mutationId: string) => {
    if (receipt === null) return;
    if (receipt.mutation_id !== mutationId || receipt.action !== "task_tree_create" || !Number.isSafeInteger(receipt.change_cursor) || receipt.change_cursor < 0 || typeof receipt.root_task_id !== "string" || receipt.task_ids === null || typeof receipt.task_ids !== "object" || !Object.values(receipt.task_ids).includes(receipt.root_task_id)) throw new Error("Planning task tree receipt mismatch");
    // A committed old-scope write stays committed, but cannot refresh a new view.
    if (!closed) receive({ scopeKey: runtime.scopeKey, changeCursor: receipt.change_cursor });
  };
  const dispose = runtime.dispose;
  return Object.assign(runtime, {
    async taskTreeCreate(request: TaskTreeCreateRequest) {
      ensureOpen();
      const result = await invoke("planning.task.tree.create", request) as Awaited<ReturnType<TaskTreeRuntime["taskTreeCreate"]>>;
      if (result.receipt?.task_ids === null || typeof result.receipt?.task_ids !== "object") throw new Error("Planning task tree receipt is incomplete");
      const ids = request.nodes.map(node => result.receipt.task_ids[node.key]);
      if (Object.keys(result.receipt.task_ids).length !== request.nodes.length || ids.some(id => typeof id !== "string" || id === "") || new Set(ids).size !== ids.length) throw new Error("Planning task tree receipt is incomplete");
      accept(result.receipt, request.mutation_id);
      return result;
    },
    async taskTreeOperationGet(request: Readonly<{ mutation_id: string }>) {
      ensureOpen();
      const result = await invoke("planning.task.tree.operation.get", request) as Awaited<ReturnType<TaskTreeRuntime["taskTreeOperationGet"]>>;
      accept(result.receipt, request.mutation_id);
      return result;
    },
    dispose() { if (closed) return; closed = true; dispose(); },
  });
}

export function taskTreeRuntime(runtime: PlanningRuntimePort): TaskTreeRuntime {
  if (!("taskTreeCreate" in runtime) || typeof runtime.taskTreeCreate !== "function" || !("taskTreeOperationGet" in runtime) || typeof runtime.taskTreeOperationGet !== "function") throw Object.assign(new Error("Task tree creation unavailable"), { code: "planning.storage_unavailable" });
  return runtime as TaskTreeRuntime;
}
