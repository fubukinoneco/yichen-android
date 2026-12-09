export type HostPayload = Record<string, unknown>;

type NativeMessageObject = {
  postMessage(message: string): void;
  onmessage: ((event: MessageEvent<string>) => void) | null;
};

declare global {
  interface Window { YichenComponentHost?: NativeMessageObject; }
}

type PendingCall = {
  resolve: (value: HostPayload) => void;
  reject: (reason: Error) => void;
  timer: ReturnType<typeof setTimeout>;
};

const pending = new Map<string, PendingCall>();
let counter = 0;
let installed = false;
let closed = false;

function installReceiver(): NativeMessageObject {
  const bridge = window.YichenComponentHost;
  if (!bridge || closed) throw new Error("component.host.unavailable");
  if (!installed) {
    bridge.onmessage = (event) => {
      if (typeof event.data !== "string" || event.data.length > 8 * 1024 * 1024) return;
      let response: { id?: unknown; ok?: unknown; result?: unknown; error?: unknown };
      try { response = JSON.parse(event.data); } catch { return; }
      if (typeof response.id !== "string") return;
      const request = pending.get(response.id);
      if (!request) return;
      pending.delete(response.id);
      clearTimeout(request.timer);
      if (response.ok === true && response.result !== null &&
          typeof response.result === "object" && !Array.isArray(response.result)) {
        const result = response.result as HostPayload;
        const failure = result._host_error;
        if (failure && typeof failure === "object" && !Array.isArray(failure)) {
          const value = failure as HostPayload;
          const code = typeof value.code === "string" && value.code.length <= 120 &&
            /^(?:planning|component|inspiration|mobile|llm|xingshi|beichen)\.[a-z0-9_]+(?:\.[a-z0-9_]+)*$/.test(value.code)
            ? value.code : "component.host.operation_failed";
          const unknown = value.outcome_unknown === true;
          const error = Object.assign(new Error(code), {
            code, category: value.category, safeParams: value.safeParams,
            retryability: unknown ? "never" : value.retryability,
            outcome_unknown: unknown, retryable: !unknown && value.retryable === true,
          });
          request.reject(error);
        } else request.resolve(result);
      } else {
        const code = typeof response.error === "string" && /^[a-z0-9_.-]{1,120}$/i.test(response.error)
          ? response.error : "component.host.operation_failed";
        request.reject(Object.assign(new Error(code), { code }));
      }
    };
    installed = true;
  }
  return bridge;
}

export function invokeHost(operation: string, payload: HostPayload = {}): Promise<HostPayload> {
  if (!/^[a-z][a-z0-9_.]{1,95}$/.test(operation)) return Promise.reject(new Error("component.host.invalid_operation"));
  if (pending.size >= 32) return Promise.reject(new Error("component.host.busy"));
  let bridge: NativeMessageObject;
  try { bridge = installReceiver(); } catch (error) { return Promise.reject(error); }
  const id = `call-${++counter}`;
  const message = JSON.stringify({ id, operation, payload });
  if (message.length > 8 * 1024 * 1024) return Promise.reject(new Error("component.host.request_too_large"));
  return new Promise((resolve, reject) => {
    // A timeout is an unknown outcome, never permission to retry a submission.
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(Object.assign(new Error("component.host.outcome_unknown"), {
        code: "component.host.outcome_unknown", outcome_unknown: true, retryable: false,
      }));
    }, operation.startsWith("file_") || operation === "presentation.pick_color" || operation === "journal.sources.pick" ? 300_000 : 60_000);
    pending.set(id, { resolve, reject, timer });
    try { bridge.postMessage(message); }
    catch {
      pending.delete(id);
      clearTimeout(timer);
      reject(Object.assign(new Error("component.host.transport_failed"), {
        code: "component.host.transport_failed", outcome_unknown: true, retryable: false,
      }));
    }
  });
}

export function closeHost(): void {
  closed = true;
  for (const call of pending.values()) {
    clearTimeout(call.timer);
    call.reject(Object.assign(new Error("component.host.closed"), {
      code: "component.host.closed", outcome_unknown: true, retryable: false,
    }));
  }
  pending.clear();
}
