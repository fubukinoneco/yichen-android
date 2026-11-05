/** Committed presentation references only; editor cancellation stays upstream. */
export function createPlanningBackPort() {
  let closed = false;
  let page: { token: object; layered: boolean } | null = null;
  const editors = new Map<object, () => void>();
  return {
    registerPage(layered: boolean) {
      const token = {};
      if (!closed) page = { token, layered };
      return () => { if (page?.token === token) page = null; };
    },
    registerEditor(cancel: () => void) {
      const token = {};
      if (!closed) editors.set(token, cancel);
      return () => { editors.delete(token); };
    },
    handleBack(): boolean {
      if (closed || page === null) throw new Error("planning.back_state_unavailable");
      if (!page.layered) return false;
      if (editors.size !== 1) throw new Error("planning.back_state_unavailable");
      editors.values().next().value!();
      return true;
    },
    dispose() { closed = true; page = null; editors.clear(); },
  };
}

export type PlanningBackPort = ReturnType<typeof createPlanningBackPort>;
