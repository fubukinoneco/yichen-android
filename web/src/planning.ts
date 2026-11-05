import { invokeHost } from "./native-host.js";
import { mountPlanningSidebar } from "./planning-sidebar.js";
import { createPlanningChangeFeed, planningChangeFromNative } from "../../components/planning/mobile/changes.js";
import { mountNativePlanningPage } from "./planning-page.js";
import type { Percent } from "./planning-host-types.js";

export async function start(element: HTMLElement, parameters: URLSearchParams, displayPercent: Percent) {
  const binding = await invokeHost("presentation.binding");
  const initialChange = window.yichenPlanningChange ?? (window.yichenPlanningForeground === false ? undefined
    : planningChangeFromNative(await invokeHost("presentation.change_snapshot").catch(() => null)) ?? undefined);
  if (parameters.get("mode") === "sidebar") {
    const sidebar = mountPlanningSidebar(element);
    const changes = createPlanningChangeFeed(binding.scope_key as string,
      window.yichenPlanningForeground ?? true, initialChange);
    const projectionRangeKey = () => `${new Date().toDateString()}:${window.yichenPlanningTimeZone ?? ""}`;
    let rangeKey = projectionRangeKey();
    let active = window.yichenPlanningForeground ?? true;
    let epoch = 0;
    changes.subscribe(() => sidebar.refresh());
    window.yichenComponent = { ...sidebar,
      planningChanged: changes.receive,
      setForeground(value: boolean) {
        if (active !== value) { active = value; epoch += 1; }
        changes.setForeground(value);
      },
      async refresh() {
        if (!active) return;
        const captured = epoch;
        const changed = await changes.refresh(() => invokeHost("presentation.change_snapshot"));
        if (!active || captured !== epoch) return;
        const nextRange = projectionRangeKey();
        if (!changed && rangeKey !== nextRange) sidebar.refresh();
        rangeKey = nextRange;
      },
      dispose() { changes.dispose(); sidebar.dispose(); },
    };
    window.yichenComponent.setDisplayPercent(window.yichenDisplayPercent ?? displayPercent);
    return;
  }
  await mountNativePlanningPage(element, binding.scope_key as string, binding.workspace_id as string, initialChange, displayPercent);
}
