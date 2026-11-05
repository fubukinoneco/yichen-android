import { ChevronLeft, ChevronRight, ListFilter, Plus, Tags } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import type { PlanningFinanceFilter } from "../../../../../.tmp/yichen-contracts/index.js";
import type { PlanningRuntimePort } from "./api.js";
import { addPlanningDays } from "./calendar/dates.js";
import { planningErrorMessage } from "./errors.js";
import { planningFinanceAmountRangeValid, planningFinanceRange, planningFinanceRangeDraft } from "./finance-projection-model.js";
import { planningMoneyLabel } from "./finance-fields.js";
import { PlanningFinanceCharts } from "./planning-finance-charts.js";
import type { PlanningFinanceEditorTarget } from "./planning-finance-editor.js";
import { EMPTY_FINANCE_FILTER, PlanningFinanceFilters, type PlanningFinanceFilterDraft } from "./planning-finance-filters.js";
import { PlanningCategoryBadge, PlanningFinancePreferences } from "./planning-finance-options.js";
import { usePlanningQuery } from "./use-planning-query.js";
import { financeRuntime, planningCategoryColor } from "../../../../../../mobile/finance-runtime.js";
import { PlanningBudgetPanel } from "./planning-budget-panel.js";

export type PlanningFinanceSection = "records" | "budgets" | "overview";
export function PlanningFinancePanel({ runtime, today, timeZone, initialDateRange, initialSection = "records", onEdit, onSectionChange, onSendAnalysis, onCategories }: Readonly<{
  runtime: PlanningRuntimePort; today: string; timeZone: string;
  initialDateRange?: Readonly<{ startDate: string; endDate: string }>;
  initialSection?: PlanningFinanceSection; onEdit: (target: PlanningFinanceEditorTarget) => void;
  onSectionChange?: (section: PlanningFinanceSection) => void; onSendAnalysis?: (text: string) => Promise<boolean>; onCategories: () => void;
}>) {
  const [rangeDraft, setRange] = useState(() => planningFinanceRangeDraft(today, initialDateRange));
  const [filterDraft, setFilter] = useState<PlanningFinanceFilterDraft>(EMPTY_FINANCE_FILTER);
  const [editingRange, setEditingRange] = useState(rangeDraft);
  const [editingFilter, setEditingFilter] = useState(filterDraft);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [filterError, setFilterError] = useState("");
  const [section, setSection] = useState<PlanningFinanceSection>(initialSection === "budgets" ? "budgets" : "records");
  const [recordPages, setRecordPages] = useState<ReadonlyArray<string | null>>([null]);
  useEffect(() => setSection(initialSection === "budgets" ? "budgets" : "records"), [initialSection]);
  const range = planningFinanceRange(rangeDraft, today, timeZone);
  const filter: PlanningFinanceFilter = {
    range: range ?? { start_date: "", end_date: "", time_zone: timeZone }, archive: filterDraft.archive,
    direction: filterDraft.direction || null, effective_currency: filterDraft.currency || null,
    category: filterDraft.category.trim() || null, search: filterDraft.search.trim() || null,
    min_amount: filterDraft.minAmount || null, max_amount: filterDraft.maxAmount || null,
  };
  const request = { filter, records_page: { cursor: recordPages.at(-1) ?? null, limit: 50 }, budgets_page: { cursor: null, limit: 1 } };
  const projection = usePlanningQuery(runtime, `finance:projection:${JSON.stringify(request)}`, () => financeRuntime(runtime).mobileFinanceProjection(request), range !== null && section !== "budgets");
  const current = !projection.pending && projection.error === null ? projection.data : null;
  const applyFilters = (event: FormEvent) => {
    event.preventDefault();
    if (planningFinanceRange(editingRange, today, timeZone) === null || !planningFinanceAmountRangeValid(editingFilter.minAmount, editingFilter.maxAmount) || editingFilter.currency !== "" && !/^[A-Z]{3}$/.test(editingFilter.currency)) { setFilterError("请检查日期、币种和金额范围。"); return; }
    setRange(editingRange); setFilter(editingFilter); setRecordPages([null]); setFiltersOpen(false); setFilterError("");
  };
  const chooseSection = (value: PlanningFinanceSection) => { setSection(value); onSectionChange?.(value); };
  const pages = recordPages;
  const nextCursor = current?.records.next_cursor;
  const count = current?.record_count;
  const narrowed = filterDraft !== EMPTY_FINANCE_FILTER && Object.entries(filterDraft).some(([key, value]) => value !== EMPTY_FINANCE_FILTER[key as keyof PlanningFinanceFilterDraft]) || rangeDraft.mode !== "month" || rangeDraft.startMonth !== today.slice(0, 7);
  if (section === "budgets") return <section className="planning-finance-panel" aria-label="收支与预算"><header className="planning-finance-topline"><fieldset className="planning-view-segment" aria-label="财务视图"><button type="button" aria-pressed={false} onClick={() => chooseSection("records")}>明细</button><button type="button" aria-pressed={true}>预算</button></fieldset><button type="button" className="planning-category-add" title="添加分类" aria-label="添加分类" onClick={onCategories}><Tags size={16} /><span>分类</span><Plus size={14} /></button></header><PlanningBudgetPanel runtime={runtime} today={today} timeZone={timeZone} onEdit={onEdit} /></section>;
  return <section className="planning-finance-panel" aria-label="收支与预算">
    <header className="planning-finance-topline">
      <fieldset className="planning-view-segment" aria-label="财务视图">{([ ["records", "明细"], ["budgets", "预算"] ] as const).map(([value, label]) => <button type="button" key={value} aria-pressed={section === value} onClick={() => chooseSection(value)}>{label}</button>)}</fieldset>
      <div className="planning-finance-quick-actions"><button type="button" className={`planning-filter-trigger${narrowed ? " is-filtered" : ""}`} title="搜索与日期筛选" aria-label="筛选收支" aria-expanded={filtersOpen} onClick={() => { if (!filtersOpen) { setEditingRange(rangeDraft); setEditingFilter(filterDraft); setFilterError(""); } setFiltersOpen(value => !value); }}><ListFilter size={18} /><span>筛选{narrowed ? " · 已应用" : ""}</span></button>
        <button type="button" className="planning-category-add" title="添加分类" aria-label="添加分类" onClick={onCategories}><Tags size={16} /><span>分类</span><Plus size={14} /></button></div>
    </header>
    {filtersOpen ? <div className="planning-finance-filter-panel"><form onSubmit={applyFilters}>
      <PlanningFinanceFilters runtime={runtime} range={editingRange} filter={editingFilter} onRange={setEditingRange} onFilter={setEditingFilter} />
      {filterError ? <p className="planning-error" role="alert">{filterError}</p> : null}
      <div className="planning-actions planning-filter-submit"><button type="button" className="planning-text-button" onClick={() => { setEditingRange(planningFinanceRangeDraft(today)); setEditingFilter(EMPTY_FINANCE_FILTER); setFilterError(""); }}>清除条件</button><button type="button" className="planning-button" onClick={() => setFiltersOpen(false)}>取消</button><button type="submit" className="planning-button planning-button--primary">筛选</button></div>
      </form>
      <details className="planning-finance-more-options"><summary>收支选项</summary><PlanningFinancePreferences runtime={runtime} /></details>
    </div> : null}
    {range !== null ? <p className="planning-finance-range-label">{range.start_date} 至 {addPlanningDays(range.end_date, -1)}{[filterDraft.search ? `搜索：${filterDraft.search}` : null, filterDraft.category, filterDraft.currency, filterDraft.direction === "income" ? "收入" : filterDraft.direction === "expense" ? "支出" : null, filterDraft.archive === "all" ? null : filterDraft.archive === "archived" ? "已归档" : "未归档"].filter(Boolean).map(value => ` · ${value}`).join("")}</p> : null}
    {projection.error !== null ? <div className="planning-error" role="alert">{planningErrorMessage(projection.error)} <button type="button" className="planning-text-button" onClick={projection.refresh}>重试读取</button></div> : null}
    {projection.pending ? <p className="planning-loading" role="status">正在读取收支</p> : null}
    {current !== null ? <section className="planning-finance-totals" aria-label="筛选财务汇总">{current.totals.map(total => <div className="planning-currency-summary" key={total.currency}><strong>{total.currency}</strong><span>收入 <b>{total.income}</b></span><span>支出 <b>{total.expense}</b></span><span>结余 <b>{total.net}</b></span></div>)}{current.totals.length === 0 ? <p className="planning-muted">当前范围暂无收支</p> : null}</section> : null}
    <div className="planning-finance-content is-records">
      <PlanningFinanceCharts runtime={runtime} today={today} timeZone={timeZone} filter={filter} onSendAnalysis={onSendAnalysis} />
      {current !== null ? <section className="planning-finance-rows" aria-label="收支列表">
        <div className="planning-section-header"><h3>收支明细</h3><span className="planning-muted">共 {count} 条</span></div>
        <ul className="planning-record-list">
          {current.records.records.map(record => <li key={record.record_id}><button type="button" className="planning-record" style={{ backgroundColor: `${planningCategoryColor(record.category, current.category_metadata)}1A` }} onClick={() => onEdit({ kind: "record", entityId: record.record_id })}>
            <span className="planning-record-main"><strong>{record.title || (record.direction === "expense" ? "支出" : "收入")}</strong><span className="planning-record-meta"><time>{record.date}</time><PlanningCategoryBadge title={record.category} categories={current.category_metadata} /></span></span>
            <span className={`planning-money${record.direction === "income" ? " is-income" : ""}`}><strong>{record.direction === "expense" ? "-" : "+"}{planningMoneyLabel(record.manual_conversion ?? record.money)}</strong>{record.manual_conversion !== null ? <small>原币 {planningMoneyLabel(record.money)}</small> : null}</span>
          </button></li>)}
        </ul>
        {current.records.records.length === 0 ? <p className="planning-empty">当前范围暂无记录</p> : null}
        <nav className="planning-finance-pagination" aria-label="财务列表分页"><button type="button" className="planning-icon-button" title="上一页" aria-label="上一页" disabled={pages.length <= 1} onClick={() => setRecordPages(pages.slice(0, -1))}><ChevronLeft size={16} /></button><span>第 {pages.length} 页</span><button type="button" className="planning-icon-button" title="下一页" aria-label="下一页" disabled={nextCursor == null} onClick={() => { if (nextCursor != null) setRecordPages([...pages, nextCursor]); }}><ChevronRight size={16} /></button></nav>
      </section> : null}
    </div>
  </section>;
}
