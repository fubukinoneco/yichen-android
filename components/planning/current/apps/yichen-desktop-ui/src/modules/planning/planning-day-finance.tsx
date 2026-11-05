import type { PlanningFinanceDaySummary } from "../../../../../.tmp/yichen-contracts/index.js";
import type { PlanningReadonly } from "./api.js";

export function PlanningDayFinance({ summary, onOpen }: Readonly<{ summary: PlanningReadonly<PlanningFinanceDaySummary> | undefined; onOpen: () => void }>) {
  if (summary === undefined || summary.record_count === 0) return null;
  return <button type="button" className="planning-day-finance" aria-label="查看当天收支" title="查看当天收支" onClick={onOpen}>
    {summary.totals.map(total => <span key={total.currency}><strong>{total.currency} {total.net.startsWith("-") || /^0(?:\.0+)?$/.test(total.net) ? total.net : `+${total.net}`}</strong><small>收入 {total.income} · 支出 {total.expense}</small></span>)}
  </button>;
}
