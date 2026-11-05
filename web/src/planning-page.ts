import { mount } from "../../components/planning/mobile/index.js";
import type { PlanningOpenTarget } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning-page.js";
import type { PlanningChange } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/api.js";
import type { PlanningWeatherRange, PlanningWeatherSnapshot } from "../../components/planning/mobile/presentation.js";
import { invokeHost } from "./native-host.js";
import type { Percent, PlanningView } from "./planning-host-types.js";

export async function mountNativePlanningPage(element: HTMLElement, scopeKey: string, workspaceId: string, initialChange: PlanningChange | undefined, displayPercent: Percent): Promise<void> {
  const initialWeather = window.yichenPlanningWeather ?? await invokeHost("presentation.weather_snapshot", {}).catch(() => undefined) as PlanningWeatherSnapshot | undefined;
  let disposed = false;
  let weatherSequence = 0;
  const weatherRequest = (operation: string, range: PlanningWeatherRange) => {
    const sequence = ++weatherSequence;
    void invokeHost(operation, range).then(value => {
      if (!disposed && sequence === weatherSequence) planning.setWeather(value as PlanningWeatherSnapshot);
    }).catch(() => {
      // The native shared source publishes failure/cache state; never invent a fresh result.
    });
  };
  const planning = mount(element, {
    scopeKey, workspaceId,
    invoke(command, payload) {
      if (payload === null || typeof payload !== "object" || Array.isArray(payload)) return Promise.reject(new Error("planning.payload_invalid"));
      return invokeHost(command, payload as Record<string, unknown>);
    },
    mode: "page", openTarget: window.yichenPlanningTarget,
    timeZone: window.yichenPlanningTimeZone,
    foreground: window.yichenPlanningForeground,
    initialChange,
    onSendAnalysis: async (text) => (await invokeHost("presentation.analysis", { text })).accepted === true,
    onHeaderChange: header => { void invokeHost("presentation.header", header).catch(() => {}); },
    onPickColor: async color => (await invokeHost("presentation.pick_color", { color })).color as string | null,
    weather: window.yichenPlanningWeather ?? initialWeather,
    onCalendarOpen: range => weatherRequest("presentation.weather_calendar_open", range),
    onWeatherRange: range => weatherRequest("presentation.weather_snapshot", range),
    onRefreshWeather: range => weatherRequest("presentation.weather_refresh", range),
  });
  window.yichenComponent = {
    dispose: () => { disposed = true; weatherSequence += 1; planning.dispose(); },
    handleBack: () => planning.handleBack(),
    setDisplayPercent(value: Percent) { element.dataset.displayPercent = String(value); },
    openPlanningView(value: PlanningView) { planning.open({ view: value }); },
    openPlanningTarget(value: PlanningOpenTarget) { planning.open(value); },
    setTimeZone(value: string) { planning.setTimeZone(value); },
    setWeather(value: PlanningWeatherSnapshot) { weatherSequence += 1; planning.setWeather(value); },
    createPlanningItem() { planning.createPlanningItem(); },
    refresh: () => planning.refresh(),
    planningChanged: (change: PlanningChange) => planning.planningChanged(change),
    setForeground: (value: boolean) => planning.setForeground(value),
  };
  window.yichenComponent.setDisplayPercent(window.yichenDisplayPercent ?? displayPercent);
  if (window.yichenPlanningTimeZone) planning.setTimeZone(window.yichenPlanningTimeZone);
}
