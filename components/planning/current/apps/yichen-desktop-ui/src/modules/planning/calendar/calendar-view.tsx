import { useMemo, useRef, useState, type ReactNode } from "react";
import type { PlanningItemSummary } from "../../../../../../.tmp/yichen-contracts/index.js";
import type { PlanningReadonly } from "../api.js";
import { type PlanningCalendarView as PlanningCalendarMode, type PlanningVisibleRange, planningDayLabel, planningLunarDateLabel } from "./dates.js";
import { planningEntriesByDate } from "./items.js";

type Move = Readonly<{ itemId: string; revision: number; fromDate: string }>;

export function PlanningCalendarView({ range, anchor, today, timeZone, items, selectedDate, onSelectDate, onReschedule, occurrenceStates }: Readonly<{
  range: PlanningVisibleRange; view: PlanningCalendarMode; anchor: string; today: string; timeZone: string;
  items: ReadonlyArray<PlanningReadonly<PlanningItemSummary>>; selectedDate: string;
  onSelectDate: (date: string) => void; onSelectItem: (itemId: string) => void; onCreate: (date: string) => void;
  onReschedule?: ((request: Move & { toDate: string }) => void) | undefined;
  occurrenceStates?: ReadonlyMap<string, "pending" | "skipped" | "archived" | "deleted">;
  dayFooter?: (date: string) => ReactNode;
}>) {
  const dragged = useRef<Move | null>(null);
  const [dropDate, setDropDate] = useState<string | null>(null);
  const byDate = useMemo(() => planningEntriesByDate(items, range.dates, timeZone), [items, range.dates, timeZone]);
  return <section className="planning-calendar planning-calendar--month" aria-label="月日历">
    {["一", "二", "三", "四", "五", "六", "日"].map(day => <span className="planning-calendar-weekday" key={day} aria-hidden="true">{day}</span>)}
    {range.dates.map(date => {
      const label = planningDayLabel(date);
      const lunar = planningLunarDateLabel(date);
      const entries = byDate.get(date) ?? [];
      return <button type="button" key={date}
        className={`planning-calendar-day planning-month-cell${date === today ? " is-today" : ""}${date === selectedDate ? " is-selected" : ""}${dropDate === date ? " is-drop-target" : ""}${date.slice(0, 7) !== anchor.slice(0, 7) ? " is-outside" : ""}`}
        aria-label={`${date} ${label.weekday}${entries.length ? `，${entries.map(entry => entry.item.title).join("、")}` : "，无安排"}`}
        aria-pressed={date === selectedDate} onClick={() => onSelectDate(date)}
        onDragOver={event => { if (dragged.current !== null && onReschedule !== undefined) { event.preventDefault(); event.dataTransfer.dropEffect = "move"; setDropDate(date); } }}
        onDrop={event => { const value = dragged.current; dragged.current = null; setDropDate(null); if (value !== null && onReschedule !== undefined) { event.preventDefault(); if (value.fromDate !== date) onReschedule({ ...value, toDate: date }); } }}
        onDragEnd={() => { dragged.current = null; setDropDate(null); }}>
        <span className="planning-month-day-number">{label.day}</span>
        {lunar !== null ? <span className="planning-month-lunar" title={lunar}>{lunar.endsWith("初一") ? lunar.replace(/初一$/, "") : lunar.replace(/^.*月/, "")}</span> : <span className="planning-month-lunar" />}
        <span className="planning-month-titles">
          {entries.slice(0, entries.length > 3 ? 2 : 3).map(entry => {
            const ended = entry.item.effectively_archived || occurrenceStates?.get(entry.item.item_id) === "archived";
            return <span key={entry.item.item_id} className={`planning-month-title planning-month-title--${entry.item.kind}${ended ? " is-ended" : ""}`}
              title={`${entry.item.title}${ended ? " · 已结束" : ""}`} draggable={onReschedule !== undefined && !ended}
              onDragStart={event => { if (ended || onReschedule === undefined) { event.preventDefault(); return; } event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", "planning-schedule"); dragged.current = { itemId: entry.item.item_id, revision: entry.item.revision, fromDate: date }; }}>
              {entry.item.title}
            </span>;
          })}
          {entries.length > 3 ? <span className="planning-month-more">+{entries.length - 2}</span> : null}
        </span>
      </button>;
    })}
  </section>;
}
