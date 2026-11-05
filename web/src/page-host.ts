import { invokeHost } from "./native-host.js";

type PresentationWindow = Window & { yichenComponentForeground?: boolean;
  yichenDisplayPercent?: number; yichenComponent?: object };
const hostWindow = window as PresentationWindow;
let foreground = hostWindow.yichenComponentForeground ?? false;
const listeners = new Set<(active: boolean) => void>();

function setDisplayPercent(value: number) {
  if (![50, 75, 100, 125, 150].includes(value)) return;
  document.documentElement.dataset.displayPercent = String(value);
}
hostWindow.yichenComponent = Object.freeze({
  setForeground(value: boolean) {
    if (foreground === value) return;
    foreground = value;
    for (const listener of listeners) listener(value);
  },
  setDisplayPercent,
  dispose() {
    foreground = false;
    for (const listener of listeners) listener(false);
  },
});
setDisplayPercent(hostWindow.yichenDisplayPercent ?? 100);

export function onForegroundChange(listener: (active: boolean) => void) {
  listeners.add(listener);
  listener(foreground);
  return () => { listeners.delete(listener); };
}
export { invokeHost };
