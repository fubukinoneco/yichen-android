import { ChevronLeft, ChevronRight, MessageSquare } from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import type { PlanningFinanceFilter } from "../../../../../.tmp/yichen-contracts/index.js";
import type { PlanningRuntimePort } from "./api.js";
import { planningErrorMessage } from "./errors.js";
import { usePlanningQuery } from "./use-planning-query.js";
import { PlanningCategoryField } from "./planning-category-field.js";
import { PlanningChartYearField } from "./planning-chart-year-field.js";
import { financeRuntime } from "../../../../../../mobile/finance-runtime.js";
import { planningChartFilter, planningChartGranularity, planningChartInitialSelection, planningChartMonth, planningChartPeriod, planningChartRange, planningChartTitle, planningCurrentChartAnalysis, planningSemanticChartData, type PlanningChartSelection } from "../../../../../../mobile/finance-chart-model.js";

const FinanceChart = lazy(() => import("./planning-finance-chart.js"));

export function PlanningFinanceCharts({ runtime, today, timeZone, filter: baseFilter, onSendAnalysis }: Readonly<{
  runtime: PlanningRuntimePort; today: string; timeZone: string; filter: PlanningFinanceFilter;
  onSendAnalysis?: (text: string) => Promise<boolean>;
}>) {
  const [selection, setSelection] = useState(() => planningChartInitialSelection(today));
  const [analysisBusy, setAnalysisBusy] = useState(false);
  const analysisRunning = useRef(false);
  const [feedback, setFeedback] = useState("");
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const period = planningChartPeriod(selection);
  const granularity = planningChartGranularity(selection);
  const range = planningChartRange(selection, timeZone);
  const filter = planningChartFilter(baseFilter, selection, timeZone);
  const request = { filter, records_page: { cursor: null, limit: 1 }, budgets_page: { cursor: null, limit: 1 }, chart_granularity: granularity };
  const query = usePlanningQuery(runtime, `finance:semantic-chart:${JSON.stringify(request)}`, () => financeRuntime(runtime).mobileFinanceProjection(request), range !== null && (selection.meaning !== "category" || selection.category !== ""));
  const projection = !query.pending && query.error === null ? query.data : null;
  const currencies = projection?.totals.map(value => value.currency) ?? [];
  const currency = selection.currency || baseFilter.effective_currency || currencies[0] || "";
  const currencyOptions = [...new Set([...(currency ? [currency] : []), ...currencies])];
  const data = useMemo(() => projection === null ? null : planningSemanticChartData(projection, selection, currency), [projection, selection, currency]);
  const title = planningChartTitle(selection);
  const hasData = projection !== null && projection.record_count > 0 && (data?.series.some(series => series.amounts.some(amount => amount !== null)) ?? false) && currencies.includes(currency);
  const observed = data?.labels.flatMap((label, index) => data.series[0]?.amounts[index] == null ? [] : [{ label, amount: data.series[0]!.amounts[index]! }]) ?? [];
  const analysis = projection === null || data === null ? null : planningCurrentChartAnalysis(projection, filter, selection, currency, data);
  const change = (patch: Partial<PlanningChartSelection>) => { setSelection(value => ({ ...value, ...patch })); setFeedback(""); };
  const send = async () => {
    if (analysis === null || analysisRunning.current || onSendAnalysis === undefined) return;
    analysisRunning.current = true; setAnalysisBusy(true); setFeedback("");
    try { const accepted = await onSendAnalysis(analysis); if (active.current) setFeedback(accepted ? "已在新对话中提交图表分析" : "当前无法创建分析对话，请处理待确认交互后重试。"); }
    catch { if (active.current) setFeedback("未能确认分析是否受理，请先查看对话列表。"); }
    finally { analysisRunning.current = false; if (active.current) setAnalysisBusy(false); }
  };
  return <section className="planning-finance-chart-region planning-semantic-charts" aria-label="收支图表">
    <nav className="planning-chart-meaning-tabs" aria-label="收支图表内容">{([ ["composition", "分类构成"], ["surplus", "盈余趋势"], ["category", "分类趋势"] ] as const).map(([meaning, label]) => <button type="button" key={meaning} aria-pressed={selection.meaning === meaning} onClick={() => change({ meaning })}>{label}</button>)}</nav>
    <div className="planning-chart-time-controls">
      <div className={period === "year" ? "planning-chart-options planning-chart-options--year" : "planning-chart-options"}>
        <select aria-label="图表时间范围" value={period} onChange={event => change({ period: event.currentTarget.value as PlanningChartSelection["period"], granularity: null })}><option value="month">月</option><option value="year">年</option>{selection.meaning === "composition" ? <option value="day">日</option> : null}</select>
        {period === "year" ? <PlanningChartYearField value={selection.year} onChange={year => change({ year })} /> : period === "month" ? <input aria-label="图表月份" type="month" value={planningChartMonth(selection)} onChange={event => change({ period: "month", month: event.currentTarget.value, granularity: null })} /> : <input aria-label="图表日期" type="date" value={selection.date} onChange={event => change({ date: event.currentTarget.value })} />}
        <select aria-label="图表币种" value={currency} disabled={currencyOptions.length === 0} onChange={event => change({ currency: event.currentTarget.value })}>{currencyOptions.length ? currencyOptions.map(value => <option key={value} value={value}>{value}</option>) : <option value="">币种</option>}</select>
      </div>
      {selection.meaning !== "composition" ? <div className="planning-chart-granularity"><span>横坐标</span><fieldset className="planning-view-segment" aria-label="趋势横坐标"><button type="button" aria-pressed={granularity === "day"} onClick={() => change({ granularity: "day" })}>按日</button><button type="button" aria-pressed={granularity === "month"} disabled={period !== "year"} title={period !== "year" ? "年范围可按月汇总" : undefined} onClick={() => change({ granularity: "month" })}>按月</button></fieldset></div> : null}
    </div>
    {selection.meaning === "category" ? <div className="planning-chart-category-options"><PlanningCategoryField runtime={runtime} value={selection.category} label="图表分类" emptyLabel="选择分类" onChange={category => change({ category })} /><fieldset className="planning-view-segment" aria-label="分类图表方向"><button type="button" aria-pressed={selection.direction === "expense"} onClick={() => change({ direction: "expense" })}>支出</button><button type="button" aria-pressed={selection.direction === "income"} onClick={() => change({ direction: "income" })}>收入</button></fieldset></div> : null}
    <header className="planning-chart-title"><h3>{title}</h3>{selection.meaning === "composition" ? <div className="planning-chart-direction"><button type="button" className="planning-icon-button" title={selection.direction === "expense" ? "切换收入" : "切换支出"} aria-label={selection.direction === "expense" ? "切换收入构成" : "切换支出构成"} onClick={() => change({ direction: selection.direction === "expense" ? "income" : "expense" })}><ChevronLeft size={17} /></button><fieldset className="planning-view-segment" aria-label="构成图表方向"><button type="button" aria-pressed={selection.direction === "expense"} onClick={() => change({ direction: "expense" })}>支出</button><button type="button" aria-pressed={selection.direction === "income"} onClick={() => change({ direction: "income" })}>收入</button></fieldset><button type="button" className="planning-icon-button" title={selection.direction === "expense" ? "切换收入" : "切换支出"} aria-label={selection.direction === "expense" ? "下一张收入构成" : "下一张支出构成"} onClick={() => change({ direction: selection.direction === "expense" ? "income" : "expense" })}><ChevronRight size={17} /></button></div> : <span className="planning-chart-axis-label">{granularity === "day" ? "按日" : "按月"}</span>}</header>
    {range === null ? <p className="planning-error" role="alert">请选择有效的图表日期。</p> : null}
    <p className="planning-chart-scope">{[currency, filter.archive === "all" ? "全部记录" : filter.archive === "archived" ? "已归档" : "未归档", filter.search ? `搜索：${filter.search}` : null, filter.min_amount ? `最低 ${filter.min_amount}` : null, filter.max_amount ? `最高 ${filter.max_amount}` : null].filter(Boolean).join(" · ")}</p>
    {query.pending ? <p className="planning-loading" role="status">正在读取图表</p> : query.error !== null ? <p className="planning-error" role="alert">{planningErrorMessage(query.error)} <button type="button" className="planning-text-button" onClick={query.refresh}>重试</button></p> : data === null || currency === "" || !hasData ? <p className="planning-chart-empty">{selection.meaning === "category" && selection.category === "" ? "选择一个分类查看变化" : `当前${currency ? ` ${currency}` : ""}范围暂无${selection.meaning === "composition" || selection.meaning === "category" ? selection.direction === "expense" ? "支出" : "收入" : "收支"}记录`}</p> : <Suspense fallback={<p className="planning-loading">正在读取图表</p>}><FinanceChart kind={selection.meaning === "composition" ? "pie" : selection.meaning === "surplus" ? "bar" : "line"} currency={currency} data={data} title={selection.meaning === "composition" ? title : `${title} · ${granularity === "day" ? "按日" : "按月"}`} /></Suspense>}
    {selection.meaning === "composition" && data !== null ? <ul className="planning-chart-legend">{data.labels.map((label, index) => <li key={`${label}:${index}`}><span style={{ backgroundColor: data.colors?.[index] }} /><span>{label}</span><b>{currency} {data.series[0]?.amounts[index]}</b></li>)}</ul> : hasData ? <details className="planning-chart-values"><summary>数据 · {currency}</summary><dl>{observed.map(value => <div key={value.label}><dt>{value.label}</dt><dd>{currency} {value.amount}</dd></div>)}</dl></details> : null}
    {onSendAnalysis !== undefined ? <div className="planning-analysis-actions"><button type="button" className="planning-button" disabled={analysisBusy || analysis === null || !hasData || range === null} onClick={() => void send()}><MessageSquare size={16} />{analysisBusy ? "正在提交" : "让 AI 分析当前图表"}</button>{feedback ? <p role="status" className="planning-muted">{feedback}</p> : null}</div> : null}
  </section>;
}
