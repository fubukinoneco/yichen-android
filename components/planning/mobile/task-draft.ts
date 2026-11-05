export type TaskDraftNode = Readonly<{
  key: string;
  parent_key: string | null;
  title: string;
  body: string;
  notes: string;
  task_date: string | null;
}>;

export type TaskTreeCreateRequest = Readonly<{
  mutation_id: string;
  parent_task_id: string | null;
  expected_parent_revision: number | null;
  nodes: ReadonlyArray<TaskDraftNode>;
}>;

export type TaskTreeReceipt = Readonly<{
  mutation_id: string;
  action: "task_tree_create";
  root_task_id: string;
  task_ids: Readonly<Record<string, string>>;
  change_cursor: number;
  committed_at_unix_ms: number;
}>;

export type TaskDraftRow = Readonly<{ node: TaskDraftNode; depth: number; hasChildren: boolean; visible: boolean }>;
export const MAX_TASK_DRAFT_NODES = 5000;
export const MAX_TASK_DRAFT_BYTES = 2 * 1024 * 1024;

export function newTaskDraftNode(key: string, parentKey: string | null): TaskDraftNode {
  return { key, parent_key: parentKey, title: "", body: "", notes: "", task_date: null };
}

export function taskDraftRows(nodes: ReadonlyArray<TaskDraftNode>, collapsed: ReadonlySet<string> = new Set()): ReadonlyArray<TaskDraftRow> {
  const children = new Map<string | null, TaskDraftNode[]>();
  const keys = new Set<string>();
  for (const node of nodes) {
    if (keys.has(node.key)) throw new Error("任务标识重复");
    keys.add(node.key);
    const siblings = children.get(node.parent_key) ?? [];
    siblings.push(node);
    children.set(node.parent_key, siblings);
  }
  const roots = children.get(null) ?? [];
  if (roots.length !== 1) throw new Error("任务必须包含一个主任务");
  const stack = [{ node: roots[0]!, depth: 0, visible: true }];
  const rows: TaskDraftRow[] = [];
  while (stack.length > 0) {
    const row = stack.pop()!;
    if (rows.length >= nodes.length) throw new Error("任务层级不能循环");
    const descendants = children.get(row.node.key) ?? [];
    rows.push({ ...row, hasChildren: descendants.length > 0 });
    for (let index = descendants.length - 1; index >= 0; index -= 1) {
      stack.push({ node: descendants[index]!, depth: row.depth + 1, visible: row.visible && !collapsed.has(row.node.key) });
    }
  }
  if (rows.length !== nodes.length) throw new Error("任务层级不完整或存在循环");
  return rows;
}

export function taskDraftBranchKeys(nodes: ReadonlyArray<TaskDraftNode>, key: string): ReadonlySet<string> {
  const rows = taskDraftRows(nodes);
  const start = rows.findIndex(row => row.node.key === key);
  if (start < 0) return new Set();
  const result = new Set([key]);
  for (let index = start + 1; index < rows.length && rows[index]!.depth > rows[start]!.depth; index += 1) result.add(rows[index]!.node.key);
  return result;
}

export function reparentTaskDraft(nodes: ReadonlyArray<TaskDraftNode>, key: string, parentKey: string): ReadonlyArray<TaskDraftNode> {
  const node = nodes.find(value => value.key === key);
  if (node === undefined || node.parent_key === null || !nodes.some(value => value.key === parentKey) || taskDraftBranchKeys(nodes, key).has(parentKey)) return nodes;
  const next = nodes.map(value => value.key === key ? { ...value, parent_key: parentKey } : value);
  taskDraftRows(next);
  return next;
}

export function removeTaskDraftBranch(nodes: ReadonlyArray<TaskDraftNode>, key: string): ReadonlyArray<TaskDraftNode> {
  const node = nodes.find(value => value.key === key);
  if (node === undefined || node.parent_key === null) return nodes;
  const branch = taskDraftBranchKeys(nodes, key);
  return nodes.filter(value => !branch.has(value.key));
}

export function moveTaskDraft(nodes: ReadonlyArray<TaskDraftNode>, key: string, direction: -1 | 1): ReadonlyArray<TaskDraftNode> {
  const index = nodes.findIndex(node => node.key === key);
  if (index < 0) return nodes;
  const siblings = nodes.map((node, position) => ({ node, position })).filter(value => value.node.parent_key === nodes[index]!.parent_key);
  const sibling = siblings.findIndex(value => value.position === index);
  const other = siblings[sibling + direction];
  if (other === undefined) return nodes;
  const next = [...nodes];
  [next[index], next[other.position]] = [next[other.position]!, next[index]!];
  return next;
}

export function validateTaskDraft(nodes: ReadonlyArray<TaskDraftNode>): Readonly<{ key: string; message: string }> | null {
  if (nodes.length === 0 || nodes.length > MAX_TASK_DRAFT_NODES) return { key: nodes[0]?.key ?? "", message: "任务数量须在 1 至 5000 项之间" };
  try { taskDraftRows(nodes); } catch (error) { return { key: nodes[0]!.key, message: (error as Error).message }; }
  const bytes = (value: string) => new TextEncoder().encode(value).byteLength;
  for (const node of nodes) {
    if (node.title.trim() === "") return { key: node.key, message: "请填写任务标题" };
    if (bytes(node.title) > 1024) return { key: node.key, message: "任务标题过长" };
    if (bytes(node.body) > 16384 || bytes(node.notes) > 16384) return { key: node.key, message: "任务内容或备注过长" };
    if (node.task_date !== null && (!/^\d{4}-\d{2}-\d{2}$/.test(node.task_date) || !Number.isFinite(Date.parse(`${node.task_date}T00:00:00Z`)) || new Date(`${node.task_date}T00:00:00Z`).toISOString().slice(0, 10) !== node.task_date)) return { key: node.key, message: "预期截止日期无效" };
  }
  if (bytes(JSON.stringify(nodes)) > MAX_TASK_DRAFT_BYTES - 512) return { key: nodes[0]!.key, message: "这组任务内容过大，请缩小本次新建范围" };
  return null;
}
