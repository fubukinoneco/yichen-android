import type { InspirationViewStage } from "../upstream/components/system/yichen.inspiration_generator/frontend/model.js";

export type InspirationPresentation = {
  selectedStage: InspirationViewStage;
  stages: Array<{ id: InspirationViewStage; label: string; enabled: boolean }>;
};

export function createInspirationPresentationPort() {
  let value: InspirationPresentation = { selectedStage: "setup", stages: [] };
  let select: ((stage: InspirationViewStage) => boolean) | null = null;
  let setHost: ((available: boolean) => void) | null = null;
  const listeners = new Set<(value: InspirationPresentation) => void>();
  return {
    getPresentation: () => ({ ...value, stages: value.stages.map(stage => ({ ...stage })) }),
    setStage: (stage: InspirationViewStage) => select?.(stage) ?? false,
    setHostNavigationAvailable: (available: boolean) => setHost?.(available),
    onPresentationChange(listener: (value: InspirationPresentation) => void) {
      listeners.add(listener);
      listener(value);
      return () => { listeners.delete(listener); };
    },
    update(next: InspirationPresentation, onSelect: (stage: InspirationViewStage) => boolean,
      onHost: (available: boolean) => void) {
      select = onSelect;
      setHost = onHost;
      if (JSON.stringify(value) === JSON.stringify(next)) return;
      value = next;
      for (const listener of listeners) listener(value);
    },
    detach() { select = null; setHost = null; },
  };
}

export type InspirationPresentationPort = ReturnType<typeof createInspirationPresentationPort>;

/** Detach display listeners while retaining the business controller and drafts. */
export function createPresentationSubscriptions<T>(source: (listener: (value: T) => void) => () => void) {
  let active = true;
  const entries = new Set<{ listener: (value: T) => void; detach: (() => void) | null }>();
  return {
    subscribe(listener: (value: T) => void) {
      const entry = { listener, detach: null as (() => void) | null };
      entries.add(entry);
      if (active) entry.detach = source(listener);
      return () => { entry.detach?.(); entry.detach = null; entries.delete(entry); };
    },
    setForeground(value: boolean) {
      if (active === value) return;
      active = value;
      for (const entry of entries) {
        entry.detach?.();
        entry.detach = active ? source(entry.listener) : null;
      }
    },
  };
}
