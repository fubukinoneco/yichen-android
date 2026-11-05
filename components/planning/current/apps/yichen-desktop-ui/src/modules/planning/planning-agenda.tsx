import { Circle, Pencil, Plus, RefreshCw } from "lucide-react";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import type { PlanningItemSummary } from "../../../../../.tmp/yichen-contracts/index.js";
import type { PlanningReadonly, PlanningRuntimePort } from "./api.js";
import { type PlanningVisibleRange, planningDayLabel, planningDateTitle, planningLunarDateLabel } from "./calendar/dates.js";
import { type PlanningDayEntry, planningEntriesByDate } from "./calendar/items.js";
import { planningErrorMessage } from "./errors.js";
import { usePlanningQuery } from "./use-planning-query.js";
import { planningWeatherForDate, type PlanningWeatherSnapshot } from "../../../../../../mobile/presentation.js";

function PlanningAgendaEntry({ runtime, entry, itemId, onEdit }: Readonly<{
  runtime: PlanningRuntimePort; entry: PlanningDayEntry; itemId: string; onEdit: () => void;
}>) {
  const element = useRef<HTMLLIElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const node = element.current;
    if (node === null) return;
    if (typeof IntersectionObserver === "undefined") { setVisible(true); return; }
    const observer = new IntersectionObserver(entries => { if (entries.some(value => value.isIntersecting)) { setVisible(true); observer.disconnect(); } }, { rootMargin: "160px" });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const detail = usePlanningQuery(runtime, `agenda:item:${itemId}`, () => runtime.get({ item_id: itemId }), visible);
  const notes = detail.data?.item.notes ?? entry.item.notes_preview ?? "";
  return <li ref={element} className={`planning-agenda-entry planning-agenda-entry--${entry.item.kind}`}>
    <div className="planning-agenda-row">
      <span className="planning-agenda-time"><span>{entry.timeLabel}</span>{entry.item.effectively_archived ? <small className="planning-ended-label"><i aria-hidden="true" />{entry.item.kind === "event" ? "已结束" : "已归档"}</small> : null}</span>
      <div className="planning-agenda-content">
        <div className="planning-agenda-title-line">{entry.item.kind === "task" ? <Circle size={14} aria-hidden="true" /> : null}
          <strong>{entry.item.title}</strong></div>
        {notes !== "" ? <p className="planning-agenda-notes">{notes}</p> : null}
        {detail.error !== null ? <p className="planning-error" role="alert">{planningErrorMessage(detail.error)} <button type="button" className="planning-text-button" onClick={detail.refresh}>重试备注</button></p> : null}
      </div>
      <button type="button" className="planning-icon-button" title="编辑" aria-label={`${entry.item.title} 编辑`} onClick={onEdit}><Pencil size={15} /></button>
    </div>
  </li>;
}

export function PlanningAgendaView({ runtime, range, timeZone, items, onSelect, onCreate, resolveItemId, dayFooter, financialDates, contentResolved, showEmptyDays = false, today = "", weather, onRefreshWeather }: Readonly<{
  runtime: PlanningRuntimePort; range: PlanningVisibleRange; timeZone: string;
  items: ReadonlyArray<PlanningReadonly<PlanningItemSummary>>; onSelect: (itemId: string) => void; onCreate: (date: string) => void;
  resolveItemId: (itemId: string) => string; dayFooter: (date: string) => ReactNode; financialDates: ReadonlySet<string>; contentResolved: boolean;
  showEmptyDays?: boolean; today?: string; weather?: PlanningWeatherSnapshot;
  onRefreshWeather?: () => void;
}>) {
  const entries = useMemo(() => planningEntriesByDate(items, range.dates, timeZone), [items, range.dates, timeZone]);
  const contentDates = range.dates.filter(date => showEmptyDays || (entries.get(date)?.length ?? 0) > 0 || financialDates.has(date));
  return <section className={`planning-agenda${showEmptyDays ? " planning-selected-day" : ""}`} aria-label={showEmptyDays ? "当日安排" : "日期计划"}>
    {contentDates.map(date => {
      const label = planningDayLabel(date);
      const lunar = planningLunarDateLabel(date);
      const weatherLabel = planningWeatherForDate(weather, date, today);
      return <section key={date} className="planning-agenda-day" aria-label={`${date} 计划`}>
        <header><div className="planning-agenda-date"><h2><span className="planning-agenda-date-title">{planningDateTitle(date)}</span> <span>{label.weekday}</span></h2>
          {lunar !== null || weatherLabel !== null ? <p>{[lunar, weatherLabel].filter(Boolean).join(" · ")}{weatherLabel !== null ? <small className="planning-weather-attribution">Open-Meteo{weather?.stale ? " · 旧" : ""}</small> : null}</p> : null}
          {showEmptyDays && (weather?.refreshStatus === "failed" || weather?.status === "unavailable") ? <p className="planning-weather-status" role="status">未能获取天气信息</p> : null}</div>
          <div className="planning-agenda-day-actions">{dayFooter(date)}{onRefreshWeather !== undefined ? <button type="button" className="planning-icon-button" title="刷新天气" aria-label="刷新天气" disabled={weather?.refreshStatus === "loading"} onClick={onRefreshWeather}><RefreshCw size={16} /></button> : null}
          <button type="button" className="planning-icon-button" title="新建日程" aria-label={`${date} 新建日程`} onClick={() => onCreate(date)}><Plus size={17} /></button></div></header>
        <ul>{entries.get(date)?.map(entry => <PlanningAgendaEntry key={entry.item.item_id} runtime={runtime} entry={entry} itemId={resolveItemId(entry.item.item_id)} onEdit={() => onSelect(entry.item.item_id)} />)}</ul>
        {contentResolved && (entries.get(date)?.length ?? 0) === 0 ? <p className="planning-empty planning-day-empty">当天暂无安排</p> : null}
      </section>;
    })}
    {contentResolved && contentDates.length === 0 ? <p className="planning-empty">本月暂无计划</p> : null}
  </section>;
}
