import { addPlanningDays } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/calendar/dates.js";
import { planningEntriesByDate } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/calendar/items.js";
import { planningCalendarProjection, planningOccurrenceCalendarId } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/calendar/occurrences.js";
import type { PlanningInspectResult, PlanningRecurrenceListResult, PlanningFinanceProjectionResult, PlanningTaskProgress } from "../../components/planning/current/.tmp/yichen-contracts/index.js";

export type SidebarSnapshot = PlanningInspectResult & {
  recurrences: PlanningRecurrenceListResult;
  finance: { projection: PlanningFinanceProjectionResult };
};

export function sidebarSnapshotFromNative(value: unknown): SidebarSnapshot {
  const snapshot = value as SidebarSnapshot;
  const cursor = snapshot?.change_cursor;
  const finance = snapshot?.finance?.projection;
  if (!Number.isSafeInteger(cursor) || (cursor as number) < 0 || !finance ||
      [snapshot.calendar, snapshot.tasks, snapshot.recurrences, finance, finance.records, finance.budgets]
        .some((part) => !part || part.change_cursor !== cursor)) {
    throw new Error("planning.projection_inconsistent");
  }
  return snapshot;
}

export function projectSidebar(data: SidebarSnapshot) {
  const dates: string[] = [];
  for (let day = data.range.start_date; day < data.range.end_date; day = addPlanningDays(day, 1)) dates.push(day);
  const items = planningCalendarProjection(data.calendar.items, data.recurrences.series, data.recurrences.occurrences, false, "event");
  return {
    dates,
    entries: planningEntriesByDate(items, dates, data.range.time_zone),
    occurrences: new Map(data.recurrences.occurrences.map((row) => [planningOccurrenceCalendarId(row), row])),
    progress: new Map(data.tasks.task_progress.map((row) => [row.task_id, row])),
  };
}

export function taskPercent(progress: PlanningTaskProgress | undefined): number | null {
  if (!progress || progress.total_leaf_tasks === 0) return null;
  return Math.round(100 * progress.completed_leaf_tasks / progress.total_leaf_tasks);
}

function units(amount: string): bigint {
  if (!/^\d+(?:\.\d{1,4})?$/.test(amount)) throw new Error("planning.invalid_amount");
  const [integer, fraction = ""] = amount.split(".");
  return BigInt(integer) * 10_000n + BigInt(fraction.padEnd(4, "0"));
}

/** Exact decimal amounts remain strings; only the visual ratio is converted to a number. */
export function incomeShare(income: string, expense: string): number | null {
  const incoming = units(income);
  const total = incoming + units(expense);
  return total === 0n ? null : Number(incoming * 10_000n / total) / 100;
}
