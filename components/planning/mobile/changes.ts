import type { PlanningChange } from "../current/apps/yichen-desktop-ui/src/modules/planning/api.js";

export function planningChangeFromNative(value: unknown): PlanningChange | null {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return null;
  const record = value as Record<string, unknown>;
  if (Object.keys(record).length !== 2 || typeof record.scope_key !== "string" ||
      !Number.isSafeInteger(record.change_cursor) || (record.change_cursor as number) < 0) return null;
  return Object.freeze({ scopeKey: record.scope_key, changeCursor: record.change_cursor as number });
}

export function createPlanningChangeFeed(scopeKey: string, foreground = true, initial?: PlanningChange) {
  if (!scopeKey) throw new Error("planning.mobile_scope_invalid");
  let closed = false;
  let epoch = 0;
  let active = foreground;
  let cursor = initial?.scopeKey === scopeKey && Number.isSafeInteger(initial.changeCursor) &&
    initial.changeCursor >= 0 ? initial.changeCursor : 0;
  let pending: Promise<boolean> | undefined;
  const listeners = new Set<(change: PlanningChange) => void>();
  const receive = (change: PlanningChange): boolean => {
    if (closed || !active || change?.scopeKey !== scopeKey ||
        !Number.isSafeInteger(change.changeCursor) || change.changeCursor < 0 || change.changeCursor <= cursor) return false;
    cursor = change.changeCursor;
    const generation = epoch;
    const frozen = Object.freeze({ scopeKey, changeCursor: cursor });
    for (const listener of Array.from(listeners)) {
      if (closed || !active || generation !== epoch) break;
      if (listeners.has(listener)) {
        try { listener(frozen); } catch { /* Observers cannot change committed effects. */ }
      }
    }
    return true;
  };
  return {
    receive,
    subscribe(listener: (change: PlanningChange) => void) {
      if (closed) throw new Error("planning.scope_closed");
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    setForeground(value: boolean) {
      if (closed || active === value) return;
      active = value;
      epoch += 1;
      pending = undefined;
    },
    refresh(readSnapshot: () => Promise<unknown>): Promise<boolean> {
      if (closed || !active) return Promise.resolve(false);
      if (pending !== undefined) return pending;
      const generation = epoch;
      const request = (async () => {
        try {
          const value = await readSnapshot();
          if (closed || !active || generation !== epoch) return false;
          const change = planningChangeFromNative(value);
          return change !== null && receive(change);
        } catch { return false; }
      })();
      pending = request;
      void request.finally(() => { if (pending === request) pending = undefined; });
      return request;
    },
    dispose() {
      if (closed) return;
      closed = true;
      epoch += 1;
      pending = undefined;
      listeners.clear();
    },
  };
}
