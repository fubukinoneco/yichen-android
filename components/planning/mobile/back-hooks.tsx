import { createContext, useContext, useLayoutEffect } from "react";
import type { PlanningBackPort } from "./back-port.js";

export const PlanningBackContext = createContext<PlanningBackPort | null>(null);

export function useAndroidPlanningPageBack(layered: boolean) {
  const port = useContext(PlanningBackContext);
  useLayoutEffect(() => port?.registerPage(layered));
}

export function useAndroidPlanningEditorBack(cancel: () => void) {
  const port = useContext(PlanningBackContext);
  useLayoutEffect(() => port?.registerEditor(cancel));
}
