import { createRoot, type Root } from "react-dom/client";
import {
  createPlanningRuntime,
  PlanningPage,
  PlanningSidebar,
  type PlanningOpenTarget,
} from "../current/apps/yichen-desktop-ui/src/modules/planning/index.js";
import type { PlanningChange } from "../current/apps/yichen-desktop-ui/src/modules/planning/api.js";
import { createPlanningChangeFeed } from "./changes.js";
import { createPlanningBackPort } from "./back-port.js";
import { PlanningBackContext } from "./back-hooks.js";
import { attachTaskTreeRuntime } from "./task-tree-runtime.js";
import { attachFinanceRuntime } from "./finance-runtime.js";
import type { PlanningColorPicker, PlanningHeader, PlanningWeatherRange, PlanningWeatherSnapshot } from "./presentation.js";
import { normalizePlanningOpenTarget } from "./navigation.js";
import "./mobile.css";

export type PlanningMobileHost = Readonly<{
  scopeKey: string;
  workspaceId: string;
  invoke: (command: string, payload: unknown) => Promise<unknown>;
  subscribeChanged?: (listener: (change: PlanningChange) => void) => () => void;
  foreground?: boolean;
  initialChange?: PlanningChange;
  mode?: "page" | "sidebar";
  timeZone?: string;
  openTarget?: PlanningOpenTarget;
  onOpen?: (target?: PlanningOpenTarget) => void;
  onSendAnalysis?: (text: string) => Promise<boolean>;
  onHeaderChange?: (header: PlanningHeader) => void;
  onPickColor?: PlanningColorPicker;
  weather?: PlanningWeatherSnapshot;
  onCalendarOpen?: (range: PlanningWeatherRange) => void;
  onWeatherRange?: (range: PlanningWeatherRange) => void;
  onRefreshWeather?: (range: PlanningWeatherRange) => void;
}>;

export function mount(element: HTMLElement, host: PlanningMobileHost) {
  if (!host.scopeKey || !host.workspaceId || typeof host.invoke !== "function")
    throw new Error("planning.mobile_host_invalid");
  const changes = createPlanningChangeFeed(host.scopeKey, host.foreground ?? true, host.initialChange);
  const runtime = attachFinanceRuntime(attachTaskTreeRuntime(createPlanningRuntime({
    scopeKey: host.scopeKey,
    preferenceScope: host.workspaceId,
    invoke: async <Request, Response>(_tauri: string, command: string, payload: Request) =>
      await host.invoke(command, payload) as Response,
    subscribeChanged: changes.subscribe,
  }), host.invoke, changes.receive), host.invoke, changes.receive);
  // Keep the original runtime subscribed while React mounts its view observers.
  const releaseRuntimeListener = runtime.subscribeChanged(() => {});
  let releaseHostListener: (() => void) | undefined;
  try { releaseHostListener = host.subscribeChanged?.(changes.receive); } catch { /* Reads and receipts remain usable. */ }
  const root: Root = createRoot(element);
  const back = createPlanningBackPort();
  let closed = false;
  let target = normalizePlanningOpenTarget(host.openTarget);
  let timeZone = host.timeZone;
  let weather = host.weather;
  let createCurrent: (() => void) | null = null;
  const onCreateReady = (create: (() => void) | null) => { createCurrent = create; };
  const render = () => {
    if (closed) throw new Error("planning.scope_closed");
    root.render(host.mode === "sidebar"
      ? <PlanningSidebar runtime={runtime} timeZone={timeZone}
          onOpen={(next) => host.onOpen?.(next)} />
      : <PlanningBackContext.Provider value={back}>
          <PlanningPage runtime={runtime} timeZone={timeZone} initialTarget={target}
            hostHeader onHeaderChange={host.onHeaderChange} onCreateReady={onCreateReady}
            onPickColor={host.onPickColor} weather={weather} onSendAnalysis={host.onSendAnalysis}
            onCalendarOpen={host.onCalendarOpen} onWeatherRange={host.onWeatherRange} onRefreshWeather={host.onRefreshWeather} />
        </PlanningBackContext.Provider>);
  };
  render();
  return {
    handleBack() { return host.mode === "sidebar" ? false : back.handleBack(); },
    planningChanged(change: PlanningChange) { return changes.receive(change); },
    setForeground(value: boolean) { changes.setForeground(value); },
    refresh() { return changes.refresh(() => host.invoke("presentation.change_snapshot", {})); },
    open(next: PlanningOpenTarget) { target = normalizePlanningOpenTarget(next); render(); },
    createPlanningItem() { createCurrent?.(); },
    setWeather(value: PlanningWeatherSnapshot) { weather = value; render(); },
    setTimeZone(value: string) {
      new Intl.DateTimeFormat("en", { timeZone: value });
      if (timeZone === value) return;
      timeZone = value;
      render();
    },
    dispose() {
      if (closed) return;
      closed = true;
      back.dispose();
      changes.dispose();
      try { releaseHostListener?.(); } catch { /* Teardown does not re-open a scope. */ }
      releaseRuntimeListener();
      runtime.dispose();
      root.unmount();
    },
  };
}

declare global {
  interface Window { YichenPlanning: Readonly<{ mount: typeof mount }>; }
}
window.YichenPlanning = Object.freeze({ mount });
