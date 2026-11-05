import "./shell.css";
import type { Percent } from "./planning-host-types.js";

const element = document.getElementById("component")!;
const parameters = new URLSearchParams(location.search);
const module = parameters.get("module");
const levels = [50, 75, 100, 125, 150];
const percent = Number(parameters.get("display")) as Percent;
const displayPercent = levels.includes(percent) ? percent : 100;

async function start() {
  if (module !== "inspiration" && module !== "planning") throw new Error("component.unknown_module");
  const style = document.createElement("link");
  style.rel = "stylesheet";
  style.href = `${module}.css`;
  const styled = new Promise<void>((resolve, reject) => {
    style.onload = () => resolve();
    style.onerror = () => reject(new Error("component.styles_unavailable"));
  });
  document.head.append(style);
  // These are separate build entries, not eager imports of both business UIs.
  const page = module === "inspiration" ? await import("./inspiration.js") : await import("./planning.js");
  await styled;
  await page.start(element, parameters, displayPercent);
}
void start().catch(() => {
  element.replaceChildren();
  const message = document.createElement("p");
  message.className = "component-failure";
  message.textContent = "模块暂时无法打开，请返回后重试。";
  element.append(message);
});
