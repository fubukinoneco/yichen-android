export type PlanningWeatherSnapshot = Readonly<{
  status: "off" | "permission_required" | "loading" | "ready" | "unavailable";
  current: Readonly<{ date: string; code: number; temperatureC: number }> | null;
  forecast: ReadonlyArray<Readonly<{ date: string; code: number; minC: number; maxC: number }>>;
  updatedAt: string | null;
  attribution: "Open-Meteo";
  stale?: boolean;
  refreshStatus?: "idle" | "loading" | "failed";
}>;
export type PlanningWeatherRange = Readonly<{ from: string; through: string }>;

export type PlanningHeader = Readonly<{
  view: string;
  newKind: "task" | "event" | "record" | "budget";
  title: string;
}>;

export type PlanningColorPicker = (color: string) => Promise<string | null>;

const WEATHER_LABELS: ReadonlyArray<readonly [ReadonlyArray<number>, string]> = [
  [[0], "晴"], [[1, 2], "多云"], [[3], "阴"], [[45, 48], "雾"],
  [[51, 53, 55, 56, 57], "毛毛雨"], [[61, 63, 65, 66, 67, 80, 81, 82], "雨"],
  [[71, 73, 75, 77, 85, 86], "雪"], [[95, 96, 99], "雷雨"],
];

export function planningWeatherForDate(snapshot: PlanningWeatherSnapshot | undefined, date: string, today: string): string | null {
  if (snapshot?.status !== "ready") return null;
  const label = (code: number) => WEATHER_LABELS.find(([codes]) => codes.includes(code))?.[1] ?? "天气";
  if (date === today && snapshot.current?.date === date)
    return `${label(snapshot.current.code)} ${Math.round(snapshot.current.temperatureC)}°C`;
  const forecast = snapshot.forecast.find(value => value.date === date);
  return forecast === undefined ? null : `${label(forecast.code)} ${Math.round(forecast.minC)}–${Math.round(forecast.maxC)}°C`;
}
