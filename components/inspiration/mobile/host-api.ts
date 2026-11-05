export function scheduleComponentTimeout(callback: () => void, delayMs: number) {
  return globalThis.setTimeout(callback, delayMs);
}

export function cancelComponentTimeout(timer: ReturnType<typeof setTimeout>) {
  globalThis.clearTimeout(timer);
}
