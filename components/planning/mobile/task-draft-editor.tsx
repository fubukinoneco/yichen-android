import { ArrowDown, ArrowUp, ChevronDown, ChevronRight, ListPlus, Plus, Save, Trash2, X } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { PlanningRuntimePort } from "../current/apps/yichen-desktop-ui/src/modules/planning/api.js";
import { createPlanningMutationId } from "../current/apps/yichen-desktop-ui/src/modules/planning/api.js";
import type { PlanningEditorTarget } from "../current/apps/yichen-desktop-ui/src/modules/planning/planning-editor.js";
import { planningErrorMessage } from "../current/apps/yichen-desktop-ui/src/modules/planning/errors.js";
import { usePlanningQuery } from "../current/apps/yichen-desktop-ui/src/modules/planning/use-planning-query.js";
import { PlanningResourceMutationFeedback, usePlanningResourceMutation } from "../current/apps/yichen-desktop-ui/src/modules/planning/use-resource-mutation.js";
import { useAndroidPlanningEditorBack } from "./back-hooks.js";
import { MAX_TASK_DRAFT_NODES, moveTaskDraft, newTaskDraftNode, reparentTaskDraft, removeTaskDraftBranch, taskDraftBranchKeys, taskDraftRows, validateTaskDraft, type TaskDraftNode, type TaskTreeCreateRequest } from "./task-draft.js";
import { taskTreeRuntime } from "./task-tree-runtime.js";

export function PlanningTaskDraftEditor({ runtime, target, onClose, navigationRequested = false, onNavigationConfirmed, onNavigationCancelled }: Readonly<{
  runtime: PlanningRuntimePort; target: PlanningEditorTarget; onClose: () => void;
  navigationRequested?: boolean; onNavigationConfirmed?: () => void; onNavigationCancelled?: () => void;
}>) {
  const [nodes, setNodes] = useState<ReadonlyArray<TaskDraftNode>>(() => [newTaskDraftNode("root", null)]);
  const [selected, setSelected] = useState("root");
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<"close" | "navigate" | "remove" | null>(null);
  const [removeKey, setRemoveKey] = useState<string | null>(null);
  const [preparing, setPreparing] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const titleInputs = useRef(new Map<string, HTMLInputElement>());
  const focusNext = useRef<string | null>("root");
  const preparingRef = useRef(false);
  const parentId = "parentTaskId" in target ? target.parentTaskId ?? null : null;
  const parent = usePlanningQuery(runtime, `task-draft-parent:${parentId ?? "none"}`, () => runtime.get({ item_id: parentId ?? "" }), parentId !== null);
  const mutation = usePlanningResourceMutation(runtime);
  const rows = useMemo(() => taskDraftRows(nodes, collapsed), [nodes, collapsed]);
  const node = nodes.find(value => value.key === selected) ?? nodes[0]!;
  const blocked = preparing || mutation.frozen;
  const dirty = nodes.length > 1 || nodes.some(value => value.title !== "" || value.body !== "" || value.notes !== "" || value.task_date !== null);
  const branch = taskDraftBranchKeys(nodes, node.key);
  const parentOptions = rows.filter(row => !branch.has(row.node.key));
  const selectedRow = rows.find(row => row.node.key === node.key)!;
  const parentTitle = nodes.find(value => value.key === node.parent_key)?.title;
  const removeTarget = nodes.find(value => value.key === removeKey);
  const removeCount = removeKey === null ? 0 : taskDraftBranchKeys(nodes, removeKey).size;

  useLayoutEffect(() => {
    const element = dialog.current;
    if (element !== null && !element.open) element.showModal();
    return () => element?.close();
  }, []);
  useLayoutEffect(() => {
    if (focusNext.current === null) return;
    titleInputs.current.get(focusNext.current)?.focus();
    focusNext.current = null;
  }, [nodes.length, selected]);
  useEffect(() => {
    if (!navigationRequested || blocked) return;
    if (dirty) setConfirm("navigate"); else onNavigationConfirmed?.();
  }, [navigationRequested, blocked, dirty, onNavigationConfirmed]);
  const close = () => { if (!blocked) { if (dirty) setConfirm("close"); else onClose(); } };
  useAndroidPlanningEditorBack(close);

  const update = (key: string, patch: Partial<TaskDraftNode>) => {
    if (blocked) return;
    setNodes(previous => previous.map(value => value.key === key ? { ...value, ...patch } : value));
    setError(null); mutation.clearError();
  };
  const add = (parentKey: string | null) => {
    if (blocked || parentKey === null) return;
    if (nodes.length >= MAX_TASK_DRAFT_NODES) { setError("本次新建最多 5000 项任务"); return; }
    const key = createPlanningMutationId();
    setNodes(previous => [...previous, newTaskDraftNode(key, parentKey)]);
    setCollapsed(previous => { const next = new Set(previous); next.delete(parentKey); return next; });
    focusNext.current = key; setSelected(key); setError(null);
  };
  const remove = () => {
    if (removeTarget === undefined || removeTarget.parent_key === null) { setConfirm(null); setRemoveKey(null); return; }
    setNodes(previous => removeTaskDraftBranch(previous, removeTarget.key));
    setSelected(removeTarget.parent_key); setConfirm(null); setRemoveKey(null); setError(null);
  };
  const submit = async () => {
    if (preparingRef.current || mutation.frozen) return;
    const invalid = validateTaskDraft(nodes);
    if (invalid !== null) {
      setError(invalid.message); setSelected(invalid.key);
      setCollapsed(new Set()); focusNext.current = invalid.key;
      return;
    }
    preparingRef.current = true; setPreparing(true); setError(null);
    try {
      if (parentId !== null && (parent.data === null || parent.data.item.kind !== "task" || parent.data.item.effectively_archived)) throw new Error("父任务尚不可用，请重新读取");
      const port = taskTreeRuntime(runtime);
      const request: TaskTreeCreateRequest = {
        mutation_id: createPlanningMutationId(), parent_task_id: parentId,
        expected_parent_revision: parentId === null ? null : parent.data!.item.revision,
        nodes: nodes.map(value => ({ ...value })),
      };
      await mutation.execute({ mutationId: request.mutation_id, operation: "task_tree_create", label: "创建任务树",
        send: () => port.taskTreeCreate(request), lookup: () => port.taskTreeOperationGet({ mutation_id: request.mutation_id }),
      }, () => onClose());
    } catch (failure) { setError(failure instanceof Error && !('code' in failure) ? failure.message : planningErrorMessage(failure)); }
    finally { preparingRef.current = false; setPreparing(false); }
  };

  return <dialog ref={dialog} className="planning-editor planning-task-draft-dialog" aria-label="新建任务" onCancel={event => { event.preventDefault(); close(); }}>
    <header className="planning-editor-header"><div><h2>{parentId === null ? "新建任务" : "新建子任务"}</h2><span className="planning-draft-count">{nodes.length} 项{parent.data ? ` · ${parent.data.item.title}` : ""}</span></div>
      <button type="button" className="planning-icon-button" aria-label="关闭新建任务" title="关闭" disabled={blocked} onClick={close}><X size={20} /></button></header>
    <div className="planning-task-draft-workspace">
      <section className="planning-draft-outline" aria-label="任务层级">
        <ul className="planning-draft-tree" aria-label="待创建任务">
          {rows.filter(row => row.visible).map(row => <li key={row.node.key} data-selected={row.node.key === selected} style={{ paddingInlineStart: Math.min(row.depth, 4) * 12 }}>
            <button type="button" className="planning-icon-button planning-draft-expand" aria-label={`${collapsed.has(row.node.key) ? "展开" : "折叠"}${row.node.title || "任务"}`} title={collapsed.has(row.node.key) ? "展开子任务" : "折叠子任务"} disabled={blocked || !row.hasChildren} onClick={() => setCollapsed(previous => { const next = new Set(previous); if (next.has(row.node.key)) next.delete(row.node.key); else next.add(row.node.key); return next; })}>{row.hasChildren ? collapsed.has(row.node.key) ? <ChevronRight size={17} /> : <ChevronDown size={17} /> : <span className="planning-draft-leaf" />}</button>
            <div className="planning-draft-title"><input ref={element => { if (element) titleInputs.current.set(row.node.key, element); else titleInputs.current.delete(row.node.key); }} aria-label={row.depth === 0 ? "主任务标题" : `子任务标题 ${row.node.key}`} placeholder={row.depth === 0 ? "任务标题" : "子任务标题"} value={row.node.title} disabled={blocked} maxLength={1024} onFocus={() => setSelected(row.node.key)} onChange={event => update(row.node.key, { title: event.currentTarget.value })} />
              {row.node.key !== selected && (row.node.body || row.node.task_date) ? <small onClick={() => setSelected(row.node.key)}>{row.node.task_date ?? ""}{row.node.task_date && row.node.body ? " · " : ""}{row.node.body.slice(0, 64)}</small> : null}
              {row.depth > 4 ? <small>上级：{nodes.find(value => value.key === row.node.parent_key)?.title || "未命名任务"}</small> : null}</div>
            <button type="button" className="planning-icon-button" aria-label={`为${row.node.title || "任务"}添加子任务`} title="添加子任务" disabled={blocked} onClick={() => add(row.node.key)}><Plus size={17} /></button>
          </li>)}
        </ul>
      </section>
      <section className="planning-draft-details" aria-label="选中任务详情">
        <div className="planning-draft-selection"><strong>{node.title || (selectedRow.depth === 0 ? "主任务" : "新子任务")}</strong>{parentTitle ? <small>上级：{parentTitle}</small> : null}</div>
        <div className="planning-draft-node-actions">
          <button type="button" className="planning-icon-button" title="添加子任务" aria-label="添加子任务" disabled={blocked} onClick={() => add(node.key)}><Plus size={18} /></button>
          <button type="button" className="planning-icon-button" title="添加同级任务" aria-label="添加同级任务" disabled={blocked || node.parent_key === null} onClick={() => add(node.parent_key)}><ListPlus size={18} /></button>
          <button type="button" className="planning-icon-button" title="同级上移" aria-label="同级上移" disabled={blocked || moveTaskDraft(nodes, node.key, -1) === nodes} onClick={() => setNodes(previous => moveTaskDraft(previous, node.key, -1))}><ArrowUp size={17} /></button>
          <button type="button" className="planning-icon-button" title="同级下移" aria-label="同级下移" disabled={blocked || moveTaskDraft(nodes, node.key, 1) === nodes} onClick={() => setNodes(previous => moveTaskDraft(previous, node.key, 1))}><ArrowDown size={17} /></button>
          <button type="button" className="planning-icon-button planning-draft-remove" title="移除此分支草稿" aria-label="移除此分支草稿" disabled={blocked || node.parent_key === null} onClick={() => { setRemoveKey(node.key); setConfirm("remove"); }}><Trash2 size={17} /></button>
        </div>
        <fieldset className="planning-fields" disabled={blocked}>
          <label className="planning-field">任务内容<textarea aria-label="任务内容" rows={3} value={node.body} maxLength={16384} onChange={event => update(node.key, { body: event.currentTarget.value })} /></label>
          <label className="planning-field">备注<textarea aria-label="任务备注" rows={2} value={node.notes} maxLength={16384} onChange={event => update(node.key, { notes: event.currentTarget.value })} /></label>
          <div className="planning-draft-meta"><label className="planning-field">预期截止日期<input type="date" aria-label="预期截止日期" value={node.task_date ?? ""} onChange={event => update(node.key, { task_date: event.currentTarget.value || null })} /></label>
            {node.parent_key !== null ? <label className="planning-field">上级任务<select aria-label="上级任务" value={node.parent_key} onChange={event => setNodes(previous => reparentTaskDraft(previous, node.key, event.currentTarget.value))}>{parentOptions.map(row => <option key={row.node.key} value={row.node.key}>{`${row.depth + 1}. ${row.node.title || "未命名任务"}`}</option>)}</select></label> : null}</div>
        </fieldset>
      </section>
    </div>
    <footer className="planning-draft-footer">
      {error !== null ? <p className="planning-error" role="alert">{error}</p> : null}
      {parent.error !== null ? <p className="planning-error" role="alert">{planningErrorMessage(parent.error)} <button type="button" className="planning-text-button" onClick={parent.refresh}>重新读取父任务</button></p> : null}
      <PlanningResourceMutationFeedback state={mutation} />
      {confirm !== null ? <div className="planning-confirm" role="alert"><p>{confirm === "remove" ? `移除“${removeTarget?.title || "未命名任务"}”及其 ${Math.max(0, removeCount - 1)} 项子任务草稿？` : "放弃尚未保存的任务草稿？"}</p><div className="planning-actions"><button type="button" className="planning-button" disabled={blocked} onClick={() => { if (confirm === "navigate") onNavigationCancelled?.(); setConfirm(null); setRemoveKey(null); }}>保留</button><button type="button" className="planning-button" disabled={blocked} onClick={() => confirm === "remove" ? remove() : confirm === "navigate" ? onNavigationConfirmed?.() : onClose()}>{confirm === "remove" ? "移除" : "放弃"}</button></div></div> : null}
      <div className="planning-actions"><button type="button" className="planning-button" disabled={blocked} onClick={close}>取消</button><button type="button" className="planning-button planning-button--primary" disabled={blocked || (parentId !== null && parent.data === null)} onClick={() => void submit()}><Save size={17} />{blocked ? "正在保存" : `创建${nodes.length > 1 ? ` ${nodes.length} 项` : "任务"}`}</button></div>
    </footer>
  </dialog>;
}
