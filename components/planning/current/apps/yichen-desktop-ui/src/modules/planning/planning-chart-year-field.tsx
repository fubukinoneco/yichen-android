import { useEffect, useState } from "react";
import { PLANNING_CHART_YEAR_RANGES, planningChartYearOptions, planningChartYearRangeStart } from "../../../../../../mobile/finance-chart-model.js";

export function PlanningChartYearField({ value, onChange }: Readonly<{ value: string; onChange: (year: string) => void }>) {
  const [rangeStart, setRangeStart] = useState(() => planningChartYearRangeStart(value));
  useEffect(() => { setRangeStart(planningChartYearRangeStart(value)); }, [value]);
  const years = planningChartYearOptions(rangeStart, value);
  return <div className="planning-chart-year-picker">
    <select aria-label="图表年份范围" value={rangeStart} onChange={event => setRangeStart(Number(event.currentTarget.value))}>
      {PLANNING_CHART_YEAR_RANGES.map(range => <option key={range.start} value={range.start}>{range.start}-{range.end}</option>)}
    </select>
    <select aria-label="图表年份" value={value} onChange={event => onChange(event.currentTarget.value)}>
      {years.map(year => <option key={year} value={year}>{year}年</option>)}
    </select>
  </div>;
}
