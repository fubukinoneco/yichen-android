import { Check, ChevronLeft, ChevronRight, ListFilter, Pencil, X } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import type { PlanningFinanceFilter } from "../../../../../.tmp/yichen-contracts/index.js";
import { financeRuntime, planningCategoryColor } from "../../../../../../mobile/finance-runtime.js";
import { createPlanningMutationId, type PlanningRuntimePort } from "./api.js";
import { addPlanningDays } from "./calendar/dates.js";
import { planningErrorMessage } from "./errors.js";
import { PLANNING_CURRENCIES } from "./finance-fields.js";
import { planningFinanceRange, planningFinanceRangeDraft } from "./finance-projection-model.js";
import { PlanningCategoryField } from "./planning-category-field.js";
import type { PlanningFinanceEditorTarget } from "./planning-finance-editor.js";
import { PlanningCategoryBadge } from "./planning-finance-options.js";
import { usePlanningQuery } from "./use-planning-query.js";
import { PlanningResourceMutationFeedback, usePlanningResourceMutation } from "./use-resource-mutation.js";

export function PlanningBudgetPanel({ runtime, today, timeZone, onEdit }: Readonly<{
  runtime: PlanningRuntimePort; today: string; timeZone: string;
  onEdit: (target: PlanningFinanceEditorTarget) => void;
}>) {
  const port = financeRuntime(runtime);
  const [rangeDraft, setRangeDraft] = useState(() => planningFinanceRangeDraft(today));
  const [currency, setCurrency] = useState("CNY");
  const currencyChosen = useRef(false);
  const financeSettings = usePlanningQuery(runtime, "finance:budget-currency", () => runtime.financeSettingsGet({}));
  useEffect(() => {
    if (!currencyChosen.current && financeSettings.data !== null && !financeSettings.pending) {
      currencyChosen.current = true; setCurrency(financeSettings.data.settings.default_currency);
    }
  }, [financeSettings.data, financeSettings.pending]);
  const [pages, setPages] = useState<ReadonlyArray<string | null>>([null]);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [category, setCategory] = useState("");
  const [search, setSearch] = useState("");
  const [archive, setArchive] = useState<PlanningFinanceFilter["archive"]>("active");
  const [filterDraft, setFilterDraft] = useState({ category: "", search: "", archive: "active" as PlanningFinanceFilter["archive"] });
  const [editingDefault, setEditingDefault] = useState(false);
  const [monthlyDraft, setMonthlyDraft] = useState("");
  const [attempted, setAttempted] = useState(false);
  const editedRevision = useRef<number | null>(null);
  const mutation = usePlanningResourceMutation(runtime);
  const range = planningFinanceRange(rangeDraft, today, timeZone);
  const filter: PlanningFinanceFilter = { range: range ?? { start_date: "", end_date: "", time_zone: timeZone },
    archive, effective_currency: currency, category: category || null, search: search || null,
    direction: null, min_amount: null, max_amount: null };
  const request = { filter, records_page: { cursor: null, limit: 1 }, budgets_page: { cursor: pages.at(-1) ?? null, limit: 50 } };
  const query = usePlanningQuery(runtime, `finance:budget-allocation:${JSON.stringify(request)}`, () => port.mobileFinanceProjection(request), range !== null);
  const defaults = usePlanningQuery(runtime, `finance:budget-defaults:${currency}`, () => port.budgetDefaultsGet({ currency }));
  const current = !query.pending && query.error === null ? query.data : null;
  const summary = current?.budget_overview?.totals.find(value => value.currency === currency);
  const hasBudget = summary !== undefined && /[1-9]/.test(summary.monthly_amount);
  const categories = current?.budget_overview?.categories.filter(value => value.currency === currency) ?? [];
  const monthlyValid = /^\d+(?:\.\d{1,4})?$/.test(monthlyDraft) && monthlyDraft.length <= 40;
  const year = Number(rangeDraft.year);
  const yearStart = Math.max(1000, Math.min(9899, Math.floor(year / 100) * 100));
  const years = Array.from({ length: Math.min(100, 9999 - yearStart) }, (_, index) => String(yearStart + index));
  const changeRange = (patch: Partial<typeof rangeDraft>) => { setRangeDraft(value => ({ ...value, ...patch })); setPages([null]); };
  const money = (amount: string) => `${currency} ${amount}`;
  const openDefault = () => {
    if (defaults.pending || defaults.error !== null || defaults.data === null || mutation.frozen) return;
    setMonthlyDraft(defaults.data.defaults.monthly_amount); editedRevision.current = defaults.data.defaults.revision;
    setAttempted(false); setEditingDefault(true); mutation.clearError();
  };
  const saveDefault = async (event: FormEvent) => {
    event.preventDefault(); setAttempted(true);
    if (!monthlyValid || editedRevision.current === null || mutation.frozen) return;
    const request = { mutation_id: createPlanningMutationId(), currency, monthly_amount: monthlyDraft, expected_revision: editedRevision.current };
    await mutation.execute({ mutationId: request.mutation_id, operation: "budget_defaults_save", label: "设置每月总预算",
      send: () => port.budgetDefaultsSave(request), lookup: () => port.budgetDefaultsOperationGet({ mutation_id: request.mutation_id }) }, () => {
        setEditingDefault(false); editedRevision.current = null; defaults.refresh(); query.refresh();
      });
  };
  return <div className="planning-budget-page">
    <section className="planning-budget-summary" aria-label="预算分配汇总" aria-busy={query.pending}>
      <div className="planning-budget-period">
        <select aria-label="预算时间范围" value={rangeDraft.mode} onChange={event => changeRange({ mode: event.currentTarget.value as "month" | "year" | "custom" })} disabled={mutation.frozen || editingDefault}><option value="month">按月</option><option value="year">按年</option><option value="custom">自选日期</option></select>
        {rangeDraft.mode === "month" ? <input aria-label="预算月份" type="month" value={rangeDraft.startMonth} onChange={event => changeRange({ startMonth: event.currentTarget.value })} /> : null}
        {rangeDraft.mode === "year" ? <div className="planning-budget-year"><button type="button" className="planning-icon-button" aria-label="前一百年" disabled={yearStart <= 1000} onClick={() => changeRange({ year: String(Math.max(1000, year - 100)) })}><ChevronLeft size={16} /></button><select aria-label="预算年份" value={rangeDraft.year} onChange={event => changeRange({ year: event.currentTarget.value })}>{years.map(value => <option key={value} value={value}>{value}年</option>)}</select><button type="button" className="planning-icon-button" aria-label="后一百年" disabled={yearStart >= 9899} onClick={() => changeRange({ year: String(Math.min(9998, year + 100)) })}><ChevronRight size={16} /></button></div> : null}
        {rangeDraft.mode === "custom" ? <div className="planning-budget-date-range"><input aria-label="预算开始日期" type="date" value={rangeDraft.startDate} max={rangeDraft.endDate} onChange={event => changeRange({ startDate: event.currentTarget.value })} /><span>至</span><input aria-label="预算结束日期" type="date" value={rangeDraft.endDate} min={rangeDraft.startDate} onChange={event => changeRange({ endDate: event.currentTarget.value })} /></div> : null}
        <select aria-label="预算币种" value={currency} disabled={editingDefault || mutation.frozen} onChange={event => { currencyChosen.current = true; setCurrency(event.currentTarget.value); setPages([null]); }}>{[...new Set([...PLANNING_CURRENCIES, currency, ...(current?.budget_overview?.totals.map(value => value.currency) ?? [])])].map(value => <option key={value} value={value}>{value}</option>)}</select>
      </div>
      <div className="planning-budget-summary-heading"><h3>预算分配</h3><button type="button" className="planning-text-button" disabled={defaults.pending || defaults.error !== null || mutation.frozen || editingDefault} onClick={openDefault}><Pencil size={14} />每月总预算</button></div>
      {editingDefault ? <form className="planning-budget-default-editor" onSubmit={event => void saveDefault(event)}><label>每月默认预算 · {currency}<input aria-label="每月默认预算" inputMode="decimal" value={monthlyDraft} disabled={mutation.frozen} onChange={event => setMonthlyDraft(event.currentTarget.value)} /></label><button type="submit" className="planning-icon-button" title="保存每月预算" aria-label="保存每月预算" disabled={mutation.frozen}><Check size={18} /></button><button type="button" className="planning-icon-button" title="取消修改" aria-label="取消修改每月预算" disabled={mutation.frozen} onClick={() => { setEditingDefault(false); mutation.clearError(); }}><X size={18} /></button>{attempted && !monthlyValid ? <p className="planning-error" role="alert">请输入非负金额，最多四位小数。</p> : null}</form> : null}
      <PlanningResourceMutationFeedback state={mutation} />
      {defaults.error !== null ? <p className="planning-error" role="alert">{planningErrorMessage(defaults.error)} <button type="button" className="planning-text-button" onClick={defaults.refresh}>重试预算设置</button></p> : null}
      {range === null ? <p className="planning-error" role="alert">请检查预算起止日期。</p> : null}
      {query.pending ? <p className="planning-loading" role="status">正在计算预算</p> : null}
      {query.error !== null ? <p className="planning-error" role="alert">{planningErrorMessage(query.error)} <button type="button" className="planning-text-button" onClick={query.refresh}>重试</button></p> : null}
      {summary !== undefined ? <>
        <dl className="planning-budget-metrics">
          <div className="is-total"><dt>预算</dt><dd>{!hasBudget ? <span className="planning-budget-unset">未设置总预算</span> : money(summary.period_budget)}</dd></div>
          <div className="is-allocated"><dt>已分配{summary.allocated_percent !== null ? <small>{summary.allocated_percent}%</small> : null}</dt><dd>{money(summary.allocated)}</dd></div>
          <div className={`is-remaining${summary.remaining.startsWith("-") && hasBudget ? " is-over" : ""}`}><dt>结余{summary.remaining_percent !== null ? <small>{summary.remaining_percent}%</small> : null}</dt><dd>{!hasBudget ? "—" : money(summary.remaining)}</dd></div>
          <div className="is-actual"><dt>实际支出</dt><dd>{money(summary.actual_expense)}</dd></div>
        </dl>
        {summary.remaining_percent !== null ? <div className="planning-budget-meter" role="meter" aria-label="预算已分配比例" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, Math.max(0, Number(summary.allocated_percent)))} aria-valuetext={`${summary.allocated_percent}%`}><span style={{ width: `${Math.min(100, Math.max(0, Number(summary.allocated_percent)))}%` }} /></div> : null}
        {range !== null ? <p className="planning-budget-period-note">{range.start_date} 至 {addPlanningDays(range.end_date, -1)} · 月均 {money(summary.monthly_amount)}{category || search || archive !== "active" ? " · 已筛选" : ""}</p> : null}
      </> : current !== null ? <p className="planning-error" role="status">预算汇总暂不可用</p> : null}
    </section>
    {categories.length > 0 && current !== null ? <section className="planning-budget-categories" aria-label="分类预算分配"><h3>分类分配</h3><ul>{categories.map(value => <li key={value.category ?? "uncategorized"}><PlanningCategoryBadge title={value.category} categories={current.category_metadata} /><strong>{money(value.allocated)}</strong>{value.percent !== null ? <span>{value.percent}%</span> : null}</li>)}</ul></section> : null}
    <section className="planning-budget-details" aria-label="预算明细">
      <div className="planning-section-header"><h3>预算明细{current !== null ? <small> {current.budget_count}项</small> : null}</h3><button type="button" className="planning-filter-trigger" aria-label="筛选预算" aria-expanded={filtersOpen} onClick={() => { if (!filtersOpen) setFilterDraft({ category, search, archive }); setFiltersOpen(value => !value); }}><ListFilter size={17} />筛选{category || search || archive !== "active" ? " · 已应用" : ""}</button></div>
      {filtersOpen ? <form className="planning-budget-filters" onSubmit={event => { event.preventDefault(); setCategory(filterDraft.category); setSearch(filterDraft.search.trim()); setArchive(filterDraft.archive); setPages([null]); setFiltersOpen(false); }}><PlanningCategoryField runtime={runtime} value={filterDraft.category} label="预算分类" onChange={value => setFilterDraft(draft => ({ ...draft, category: value }))} /><label>搜索<input aria-label="搜索预算" type="search" maxLength={256} value={filterDraft.search} onChange={event => setFilterDraft(draft => ({ ...draft, search: event.currentTarget.value }))} /></label><label>记录范围<select aria-label="预算归档范围" value={filterDraft.archive} onChange={event => setFilterDraft(draft => ({ ...draft, archive: event.currentTarget.value as PlanningFinanceFilter["archive"] }))}><option value="active">当前预算</option><option value="archived">已归档</option><option value="all">全部</option></select></label><button type="submit" className="planning-button planning-button--primary">筛选</button></form> : null}
      <ul className="planning-record-list planning-budget-record-list">{current?.budgets.budgets.map(status => <li key={status.budget.budget_id}><button type="button" className="planning-record planning-budget-record" style={{ backgroundColor: `${planningCategoryColor(status.budget.category, current.category_metadata)}14` }} onClick={() => onEdit({ kind: "budget", entityId: status.budget.budget_id })}><span className="planning-record-main"><strong>{status.budget.title}</strong><span className="planning-record-meta"><time>{status.budget.period_start_date} 至 {addPlanningDays(status.budget.period_end_date, -1)}</time>{status.budget.category !== status.budget.title ? <PlanningCategoryBadge title={status.budget.category} categories={current.category_metadata} /> : null}</span></span><span className="planning-money"><strong>{money(status.allocated_in_range)}</strong>{status.allocation_percent !== null ? <small>占总预算 {status.allocation_percent}%</small> : null}</span></button></li>)}</ul>
      {current?.budget_count === 0 ? <p className="planning-empty">当前日期范围暂无分类预算</p> : null}
      {current !== null && (pages.length > 1 || current.budgets.next_cursor !== null) ? <nav className="planning-finance-pagination" aria-label="预算明细分页"><button type="button" className="planning-icon-button" aria-label="上一页预算" disabled={pages.length <= 1} onClick={() => setPages(value => value.slice(0, -1))}><ChevronLeft size={16} /></button><span>第 {pages.length} 页</span><button type="button" className="planning-icon-button" aria-label="下一页预算" disabled={current.budgets.next_cursor === null} onClick={() => { if (current.budgets.next_cursor !== null) setPages(value => [...value, current.budgets.next_cursor]); }}><ChevronRight size={16} /></button></nav> : null}
    </section>
  </div>;
}
