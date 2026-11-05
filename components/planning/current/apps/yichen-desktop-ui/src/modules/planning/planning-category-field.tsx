import type { PlanningRuntimePort } from "./api.js";
import { usePlanningQuery } from "./use-planning-query.js";
import { loadPlanningCategories } from "../../../../../../mobile/finance-runtime.js";

export function PlanningCategoryField({
  runtime,
  value,
  onChange,
  label = "分类",
  disabled = false,
  emptyLabel = "未分类",
}: Readonly<{
  runtime: PlanningRuntimePort;
  value: string;
  onChange: (value: string) => void;
  label?: string;
  disabled?: boolean;
  emptyLabel?: string;
}>) {
  const categories = usePlanningQuery(
    runtime,
    "finance:category-options",
    () => loadPlanningCategories(runtime),
  );
  return (
    <label className="planning-field planning-category-field">
      {label}
      <select
        aria-label={label}
        value={value}
        disabled={disabled || categories.pending || categories.error !== null}
        aria-busy={categories.pending}
        onChange={(event) => onChange(event.currentTarget.value)}
      >
        <option value="">{categories.pending ? "正在读取分类" : emptyLabel}</option>
        {value !== "" && !categories.data?.some(category => category.title === value) ? <option value={value}>{value}</option> : null}
        {categories.data?.map((category) => (
          <option key={category.title} value={category.title}>{category.title}</option>
        ))}
      </select>
      {categories.error !== null ? <span className="planning-load-status" role="status">未能读取分类。<button type="button" className="planning-text-button" onClick={categories.refresh}>重试</button></span> : null}
    </label>
  );
}
