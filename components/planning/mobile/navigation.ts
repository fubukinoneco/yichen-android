import type { PlanningOpenTarget } from "../current/apps/yichen-desktop-ui/src/modules/planning/planning-page.js";

/** Retired purchase intents are read navigation only, never a record or task mutation. */
export function normalizePlanningOpenTarget(target: PlanningOpenTarget | undefined): PlanningOpenTarget | undefined {
  if (target === undefined) return undefined;
  const legacy = target as unknown as Record<string, unknown>;
  const finance = legacy.finance;
  if (legacy.view === "settings") return { view: "finance", financeSection: "records" };
  if ((legacy.view === "finance" && (legacy.financeSection === "purchases" || legacy.financeSection === "overview")) ||
      (finance !== null && typeof finance === "object" &&
        (finance as Record<string, unknown>).kind === "purchase")) {
    return { view: "finance", financeSection: "records" };
  }
  return target;
}
