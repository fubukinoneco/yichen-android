import { Check, Palette, Save, X } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPlanningMutationId, type PlanningRuntimePort } from "./api.js";
import { planningErrorMessage } from "./errors.js";
import { PlanningCurrencyField } from "./finance-fields.js";
import { usePlanningQuery } from "./use-planning-query.js";
import { PlanningResourceMutationFeedback, usePlanningResourceMutation } from "./use-resource-mutation.js";
import { financeRuntime, loadPlanningCategories, planningCategoryColor, planningCategoryTitleValid, type PlanningCategory } from "../../../../../../mobile/finance-runtime.js";
import type { PlanningColorPicker } from "../../../../../../mobile/presentation.js";
import { useAndroidPlanningEditorBack } from "../../../../../../mobile/back-hooks.js";

export function PlanningCategoryBadge({ title, categories }: Readonly<{ title: string | null; categories: ReadonlyArray<PlanningCategory> }>) {
  const color = planningCategoryColor(title, categories);
  return <span className="planning-category-badge" style={{ color, backgroundColor: `${color}1A` }}><i style={{ backgroundColor: color }} />{title ?? "未分类"}</span>;
}

export function PlanningCategoryManager({ runtime, onClose, onPickColor, navigationRequested = false, onNavigationConfirmed, onNavigationCancelled }: Readonly<{
  runtime: PlanningRuntimePort; onClose: () => void; onPickColor?: PlanningColorPicker;
  navigationRequested?: boolean; onNavigationConfirmed?: () => void; onNavigationCancelled?: () => void;
}>) {
  const dialog = useRef<HTMLDialogElement>(null);
  const port = financeRuntime(runtime);
  const categories = usePlanningQuery(runtime, "finance:category-manager", () => loadPlanningCategories(runtime));
  const [attempted, setAttempted] = useState(false);
  const [title, setTitle] = useState("");
  const [color, setColor] = useState<string | null>(null);
  const [original, setOriginal] = useState<PlanningCategory | null>(null);
  const [confirm, setConfirm] = useState<"discard" | "navigate" | "switch" | null>(null);
  const [pendingSelection, setPendingSelection] = useState<PlanningCategory | null>(null);
  const [colorBusy, setColorBusy] = useState(false);
  const [colorError, setColorError] = useState(false);
  const mutation = usePlanningResourceMutation(runtime);
  const dirty = original === null ? title !== "" || color !== null : color !== original.color;
  const close = () => { if (mutation.busy || colorBusy) return; if (dirty || mutation.uncertain) setConfirm("discard"); else onClose(); };
  useAndroidPlanningEditorBack(close);
  useEffect(() => {
    if (!navigationRequested || mutation.busy || colorBusy) return;
    if (dirty || mutation.uncertain) setConfirm("navigate"); else onNavigationConfirmed?.();
  }, [navigationRequested, mutation.busy, mutation.uncertain, colorBusy, dirty, onNavigationConfirmed]);
  useEffect(() => { dialog.current?.showModal(); return () => dialog.current?.close(); }, []);
  const choose = (category: PlanningCategory | null, confirmed = false) => {
    if (mutation.frozen || colorBusy) return;
    if (dirty && !confirmed) { setPendingSelection(category); setConfirm("switch"); return; }
    setTitle(category?.title ?? ""); setColor(category?.color ?? null); setOriginal(category); setConfirm(null); setColorError(false); setAttempted(false); mutation.clearError();
  };
  const save = async (event: FormEvent) => {
    event.preventDefault();
    setAttempted(true);
    const value = original?.title ?? title.trim();
    if (!planningCategoryTitleValid(value) || mutation.frozen) return;
    const request = { mutation_id: createPlanningMutationId(), title: value, color, expected_revision: original?.revision ?? 0 };
    await mutation.execute({ mutationId: request.mutation_id, operation: "category_save", label: "保存收支分类", send: () => port.financeCategorySave(request), lookup: () => port.financeCategoryOperationGet({ mutation_id: request.mutation_id }) }, () => { setTitle(""); setColor(null); setOriginal(null); setAttempted(false); categories.refresh(); });
  };
  const previewColor = color ?? "#7B868C";
  return <dialog ref={dialog} className="planning-editor planning-options-dialog" aria-label="收支分类" onCancel={event => { event.preventDefault(); close(); }}>
    <header className="planning-editor-header"><h2>分类</h2><button type="button" className="planning-icon-button" title="关闭" aria-label="关闭分类" onClick={close}><X size={19} /></button></header>
    <form onSubmit={event => void save(event)}><fieldset className="planning-fields" disabled={mutation.frozen || colorBusy}>
      <label className="planning-field">已有分类<select aria-label="已有分类" value={original?.title ?? ""} disabled={categories.pending || categories.error !== null} onChange={event => choose(categories.data?.find(category => category.title === event.currentTarget.value) ?? null)}><option value="">新增分类</option>{categories.data?.map(category => <option key={category.title} value={category.title}>{category.title}</option>)}</select></label>
      <label className="planning-field">分类名称<input aria-label="分类名称" maxLength={128} value={title} readOnly={original !== null} onChange={event => setTitle(event.currentTarget.value)} /></label>
      {attempted && !planningCategoryTitleValid(original?.title ?? title.trim()) ? <p className="planning-error" role="alert">{title.trim() === "" ? "请填写分类名称。" : "分类名称过长或含有无效字符。"}</p> : null}
      <div className="planning-category-color-row"><span>颜色</span><div className="planning-color-swatch" style={{ backgroundColor: `${previewColor}26`, color: previewColor }}><i style={{ backgroundColor: previewColor }} />{color === null ? "自动配色" : title || "新分类"}</div>
        {onPickColor !== undefined ? <button type="button" className="planning-icon-button" title="自定义颜色" aria-label="自定义分类颜色" onClick={() => { setColorBusy(true); setColorError(false); void onPickColor(previewColor).then(value => { if (value !== null && /^#[0-9A-F]{6}$/i.test(value)) setColor(value); }).catch(() => setColorError(true)).finally(() => setColorBusy(false)); }}><Palette size={18} /></button> : <input aria-label="自定义分类颜色" type="color" value={previewColor} onChange={event => setColor(event.currentTarget.value.toUpperCase())} />}
        <button type="button" className="planning-text-button" onClick={() => setColor(null)}>自动</button></div>
      <div className="planning-actions"><button type="button" className="planning-text-button" onClick={() => choose(null)}>新分类</button><button type="submit" className="planning-button planning-button--primary" disabled={original !== null && color === original.color}><Check size={16} />保存</button></div>
    </fieldset></form>
    <PlanningResourceMutationFeedback state={mutation} />
    {colorError ? <p className="planning-error" role="alert">无法打开取色器，请重试。</p> : null}
    {categories.pending ? <p className="planning-load-status" role="status">正在读取分类</p> : categories.error !== null ? <p className="planning-load-status" role="status">未能读取分类。<button type="button" className="planning-text-button" onClick={categories.refresh}>重试</button></p> : null}
    {confirm !== null ? <div className="planning-confirm" role="alert"><p>{mutation.uncertain ? "保存结果尚未确认，仍然离开分类？" : confirm === "navigate" ? "放弃未保存的分类修改并切换？" : confirm === "switch" ? "放弃当前分类的修改？" : "放弃未保存的分类修改？"}</p><div className="planning-actions"><button type="button" className="planning-button" onClick={() => { if (confirm === "navigate") onNavigationCancelled?.(); setConfirm(null); }}>继续编辑</button><button type="button" className="planning-button" onClick={() => { if (confirm === "switch") choose(pendingSelection, true); else if (confirm === "navigate") onNavigationConfirmed?.(); else onClose(); }}>放弃</button></div></div> : null}
  </dialog>;
}

export function PlanningFinancePreferences({ runtime }: Readonly<{ runtime: PlanningRuntimePort }>) {
  const query = usePlanningQuery(runtime, "finance:settings", () => runtime.financeSettingsGet({}));
  const [currency, setCurrency] = useState("");
  const [revision, setRevision] = useState<number | null>(null);
  const [saved, setSaved] = useState(false);
  const mutation = usePlanningResourceMutation(runtime);
  useEffect(() => { if (revision === null && query.data !== null && !query.pending) { setCurrency(query.data.settings.default_currency); setRevision(query.data.settings.revision); } }, [query.data, query.pending, revision]);
  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (revision === null || mutation.frozen || !/^[A-Z]{3}$/.test(currency)) return;
    const request = { mutation_id: createPlanningMutationId(), expected_revision: revision, default_currency: currency };
    await mutation.execute({ mutationId: request.mutation_id, operation: "settings_update", label: "修改默认币种", send: () => runtime.financeSettingsUpdate(request), lookup: () => runtime.financeOperationGet({ mutation_id: request.mutation_id }) }, () => { setRevision(null); setSaved(true); query.refresh(); });
  };
  return <form className="planning-finance-preferences" onSubmit={event => void save(event)}><PlanningCurrencyField label="默认币种" value={currency} disabled={revision === null || mutation.frozen} onChange={value => { setCurrency(value); setSaved(false); }} /><button type="submit" className="planning-icon-button" title="保存默认币种" aria-label="保存默认币种" disabled={revision === null || mutation.frozen || currency === query.data?.settings.default_currency || !/^[A-Z]{3}$/.test(currency)}><Save size={17} /></button>{saved ? <span role="status" className="planning-muted">已保存</span> : null}<PlanningResourceMutationFeedback state={mutation} />{query.error !== null ? <p className="planning-error" role="alert">{planningErrorMessage(query.error)} <button type="button" className="planning-text-button" onClick={query.refresh}>重试</button></p> : null}</form>;
}
