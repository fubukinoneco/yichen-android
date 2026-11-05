import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { InspirationGeneratorController } from "../upstream/components/system/yichen.inspiration_generator/frontend/controller.js";
import { InspirationGeneratorView } from "./view.js";
import { InspirationInstanceStateStore } from "../upstream/components/system/yichen.inspiration_generator/frontend/instance-state-store.js";
import { DEFAULT_INSPIRATION_TEMPLATE } from "../upstream/components/system/yichen.inspiration_generator/frontend/template-model.js";
import type { InspirationInstanceStatePort } from "../upstream/components/system/yichen.inspiration_generator/frontend/model.js";
import { createMobileHostPorts, createMobileRuntime, type Invoke } from "./host-adapter.js";
import { MobileTextSave } from "./text-save.js";
import { createInspirationPresentationPort, createPresentationSubscriptions } from "./presentation.js";
import "../upstream/components/system/yichen.inspiration_generator/frontend/inspiration-generator.css";
import "./mobile.css";

export type DisplayPercent = 50 | 75 | 100 | 125 | 150;
const mounts = new WeakMap<HTMLElement, { invoke: Invoke; handle: ReturnType<typeof createMount> }>();
let activeElement: HTMLElement | null = null;

function createService(invoke: Invoke) {
  const host = createMobileHostPorts(invoke);
  const runtime = createMobileRuntime(invoke);
  const listeners = new Set<() => void>();
  let foreground = true;
  let lastBusy: boolean | null = null;
  const emit = () => { if (foreground) for (const listener of listeners) listener(); };
  const stateStore = new InspirationInstanceStateStore(runtime as never, host, DEFAULT_INSPIRATION_TEMPLATE);
  const controller = new InspirationGeneratorController({
    template: DEFAULT_INSPIRATION_TEMPLATE, workbench: host.workbench,
    createRequestId: host.createRequestId, wait: host.wait,
    onDeliveryWarning: (message) => host.notify(message, "warning"),
    onChange: (snapshot) => { stateStore.updateControllerSnapshot(snapshot); emit(); },
  });
  stateStore.attachController(controller);
  const presentation = createPresentationSubscriptions(controller.subscribe.bind(controller));
  const presentationPort = createInspirationPresentationPort();
  const viewController = new Proxy(controller, {
    get(target, key) {
      if (key === "subscribe") return presentation.subscribe;
      const value = Reflect.get(target, key, target);
      return typeof value === "function" ? value.bind(target) : value;
    },
  });
  controller.subscribe(() => {
    const busy = controller.isBusy();
    if (lastBusy === busy) return;
    lastBusy = busy;
    void invoke("presentation.busy", { busy }).catch(() => undefined);
  });
  const statePort: InspirationInstanceStatePort = {
    getViewState: () => stateStore.getViewState(),
    updateViewState: (view) => { stateStore.updateViewState(view); emit(); },
    getContentRevision: () => stateStore.getContentRevision(),
    markExported: (revision) => stateStore.markExported(revision),
  };
  let initialization: Promise<void> | null = null;
  return {
    invoke, host, runtime, stateStore, statePort, controller, viewController, presentationPort,
    initialize: () => initialization ??= stateStore.initialize(),
    setForeground(value: boolean) {
      if (foreground === value) return;
      foreground = value;
      presentation.setForeground(value);
      if (value) emit();
      else void runtime.flushPresentation().catch(() => undefined);
    },
    subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener); }; },
  };
}

type Service = ReturnType<typeof createService>;

function MobileView({ service }: { service: Service }) {
  const [phase, setPhase] = useState("loading");
  useEffect(() => {
    let attached = true;
    void service.initialize().then(() => { if (attached) setPhase("ready"); },
      () => { if (attached) setPhase("failed"); });
    return () => { attached = false; };
  }, [service]);
  if (phase !== "ready") return <div className="ig-mobile-status" role={phase === "failed" ? "alert" : "status"}>
    {phase === "failed" ? "灵感组件初始化失败" : "正在初始化灵感组件"}
  </div>;
  return <InspirationGeneratorView host={service.host} controller={service.viewController}
    statePort={service.statePort} presentationPort={service.presentationPort}
    exportTools={(snapshot, stage) => <MobileTextSave invoke={service.invoke} snapshot={snapshot}
      stage={stage} statePort={service.statePort} />} />;
}

function createMount(element: HTMLElement, invoke: Invoke, options?: { displayPercent?: DisplayPercent }) {
  const service = createService(invoke);
  const root = createRoot(element);
  element.classList.add("ig-mobile-root");
  const ready = service.initialize();
  void ready.catch(() => undefined);
  const handle = {
    ready,
    getSnapshot: () => service.controller.getSnapshot(),
    isBusy: () => service.controller.isBusy(),
    stop: () => service.controller.stop(),
    setStage: service.presentationPort.setStage,
    getPresentation: service.presentationPort.getPresentation,
    onPresentationChange: service.presentationPort.onPresentationChange,
    setHostNavigationAvailable: service.presentationPort.setHostNavigationAvailable,
    setForeground: (value: boolean) => service.setForeground(value),
    suspend: () => service.setForeground(false),
    // Page disposal is presentation-only. Native identity shutdown owns the
    // WebView lifetime; an explicit user Stop owns business cancellation.
    dispose: () => service.setForeground(false),
    setDisplayPercent(percent: DisplayPercent) {
      if (![50, 75, 100, 125, 150].includes(percent)) throw new Error("inspiration.invalid_display_profile");
      element.dataset.displayPercent = String(percent);
    },
  };
  handle.setDisplayPercent(options?.displayPercent ?? 100);
  root.render(<MobileView service={service} />);
  return handle;
}

export function mount(element: HTMLElement, invoke: Invoke, options?: { displayPercent?: DisplayPercent }) {
  const existing = mounts.get(element);
  if (existing) {
    if (existing.invoke !== invoke) throw new Error("inspiration.instance_scope_changed");
    if (options?.displayPercent !== undefined) existing.handle.setDisplayPercent(options.displayPercent);
    return existing.handle;
  }
  if (activeElement !== null) throw new Error("inspiration.instance_already_mounted");
  const handle = createMount(element, invoke, options);
  mounts.set(element, { invoke, handle });
  activeElement = element;
  return handle;
}
