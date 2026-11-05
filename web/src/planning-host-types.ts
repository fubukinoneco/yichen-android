import type { PlanningOpenTarget } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/planning-page.js";
import type { PlanningChange } from "../../components/planning/current/apps/yichen-desktop-ui/src/modules/planning/api.js";
import type { PlanningWeatherSnapshot } from "../../components/planning/mobile/presentation.js";

export type Percent = 50 | 75 | 100 | 125 | 150;
export type PlanningView = "calendar" | "tasks" | "plans" | "finance" | "archive" | "settings";

declare global {
  interface Window {
    yichenPlanningTarget?: PlanningOpenTarget;
    yichenPlanningTimeZone?: string;
    yichenPlanningChange?: PlanningChange;
    yichenPlanningForeground?: boolean;
    yichenPlanningWeather?: PlanningWeatherSnapshot;
    yichenDisplayPercent?: Percent;
    yichenComponentForeground?: boolean;
    yichenComponent?: {
      dispose(): unknown;
      handleBack?(): boolean;
      setDisplayPercent(value: Percent): void;
      refresh?(): unknown;
      planningChanged?(change: PlanningChange): unknown;
      setForeground?(value: boolean): void;
      setTimeZone?(value: string): void;
      setWeather?(value: PlanningWeatherSnapshot): void;
      createPlanningItem?(): void;
      openPlanningView?(value: PlanningView): void;
      openPlanningTarget?(value: PlanningOpenTarget): void;
    };
  }
}
