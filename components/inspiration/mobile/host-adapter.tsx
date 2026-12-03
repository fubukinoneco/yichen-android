import { createElement, useEffect, useState } from "react";
import type {
  ComponentHostPorts,
  PromptImageAttachment,
} from "../upstream/components/system/yichen.inspiration_generator/frontend/host-ports.js";
import { scheduleComponentTimeout } from "./host-api.js";

export type Invoke = (
  operation: string,
  payload: Record<string, unknown>,
) => Promise<Record<string, unknown>>;

export const MAX_PREVIEW_BYTES = 128 * 1024;
const MAX_PREVIEW_BASE64_LENGTH = Math.ceil(MAX_PREVIEW_BYTES / 3) * 4;
const MAX_IMAGES_PER_SELECTION = 8;
const MAX_IMAGE_BYTES = 20 * 1024 * 1024;
const previewMimeTypes = new WeakMap<Uint8Array, string>();

type StatusEntry = {
  instance: { instance_id: string; revision: number };
  [key: string]: unknown;
};

function statusEntry(value: Record<string, unknown>): StatusEntry {
  const instance = value.instance as StatusEntry["instance"] | undefined;
  if (
    !instance || typeof instance.instance_id !== "string" || !instance.instance_id ||
    !Number.isSafeInteger(instance.revision) || instance.revision < 0
  ) throw new Error("inspiration.invalid_instance_status");
  return value as StatusEntry;
}

export function createMobileRuntime(invoke: Invoke) {
  let instanceId: string | null = null;
  const handlers = new Set<(context: { reason: string }) => void | Promise<void>>();
  function readStatus(value: Record<string, unknown>) {
    const entry = statusEntry(value);
    if (instanceId !== null && entry.instance.instance_id !== instanceId)
      throw new Error("inspiration.instance_scope_changed");
    instanceId = entry.instance.instance_id;
    return entry;
  }
  return {
    componentId: "yichen.inspiration_generator",
    get instanceId() {
      if (instanceId === null) throw new Error("inspiration.instance_not_initialized");
      return instanceId;
    },
    invoke,
    getStatus: async () => readStatus(await invoke("scene.status.get", {})),
    publishStatus: async (expectedRevision: number, draft: object) => readStatus(
      await invoke("scene.status.publish", { expected_revision: expectedRevision, draft }),
    ),
    reportDiagnostic: async (code: string) => {
      await invoke("scene.diagnostic.report", { code });
    },
    registerProjectionHandoff(handler: (context: { reason: string }) => void | Promise<void>) {
      handlers.add(handler);
      return () => { handlers.delete(handler); };
    },
    async flushPresentation() {
      for (const handler of handlers) await handler({ reason: "suspend" });
    },
  };
}

function ImagePreview({ bytes, mimeType, alt, className }: {
  bytes: Uint8Array | readonly number[] | null;
  mimeType: string;
  alt: string;
  className?: string;
}) {
  const [source, setSource] = useState<string | null>(null);
  useEffect(() => {
    setSource(null);
    if (bytes === null || !mimeType.startsWith("image/")) return;
    const previewMime = bytes instanceof Uint8Array ? previewMimeTypes.get(bytes) ?? mimeType : mimeType;
    const data = Uint8Array.from(bytes);
    if (!data.byteLength || data.byteLength > MAX_PREVIEW_BYTES) return;
    const objectUrl = URL.createObjectURL(new Blob([data.buffer], { type: previewMime }));
    setSource(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [bytes, mimeType]);
  return source === null ? null : createElement("img", { src: source, alt, className });
}

export async function selectPromptImages(invoke: Invoke): Promise<PromptImageAttachment[]> {
  const selection = await invoke("file_picker.select_images", {});
  if (!Array.isArray(selection.attachments) || selection.attachments.length > MAX_IMAGES_PER_SELECTION)
    throw new Error("inspiration.invalid_image_selection");
  return selection.attachments.map((value) => {
    if (value === null || typeof value !== "object") throw new Error("inspiration.invalid_image_attachment");
    const attachment = value as { binding?: PromptImageAttachment["binding"]; preview_base64?: unknown; preview_mime_type?: unknown };
    const handle = attachment.binding?.handle;
    if (!attachment.binding || !handle || handle.kind !== "image" ||
        !Number.isSafeInteger(handle.size_bytes) || handle.size_bytes < 1 || handle.size_bytes > MAX_IMAGE_BYTES)
      throw new Error("inspiration.invalid_image_attachment");
    const preview = attachment.preview_base64;
    let previewBytes: Uint8Array | null = null;
    if (preview != null) {
      if (typeof preview !== "string" || preview.length > MAX_PREVIEW_BASE64_LENGTH)
        throw new Error("inspiration.invalid_image_preview");
      let decoded: string;
      try { decoded = atob(preview); }
      catch { throw new Error("inspiration.invalid_image_preview"); }
      if (decoded.length > MAX_PREVIEW_BYTES) throw new Error("inspiration.invalid_image_preview");
      if (typeof attachment.preview_mime_type !== "string" ||
          !["image/png", "image/jpeg", "image/gif", "image/webp"].includes(attachment.preview_mime_type))
        throw new Error("inspiration.invalid_preview_mime");
      previewBytes = Uint8Array.from(decoded, (byte) => byte.charCodeAt(0));
      previewMimeTypes.set(previewBytes, attachment.preview_mime_type);
    }
    return { binding: attachment.binding, previewBytes };
  });
}

export function createMobileHostPorts(invoke: Invoke): ComponentHostPorts {
  const call = (operation: string) => (request: object) => invoke(operation, request as Record<string, unknown>);
  return Object.freeze({
    workbench: Object.freeze({
      taskSubmit: call("workbench.task.submit"),
      taskGet: call("workbench.task.get"),
      taskCancel: call("workbench.task.cancel"),
      terminalReportPull: call("workbench.terminal_report.pull"),
      terminalReportAck: call("workbench.terminal_report.ack"),
    }) as ComponentHostPorts["workbench"],
    ImagePreview,
    createRequestId: () => crypto.randomUUID(),
    selectPromptImages: () => selectPromptImages(invoke),
    wait: (delayMs: number) => new Promise<void>((resolve) => scheduleComponentTimeout(resolve, delayMs)),
    notify: (message: string, level = "info") => {
      void invoke("notification.publish", { message, level }).catch(() => undefined);
    },
    exporter: Object.freeze({
      createXlsx: async () => { throw new Error("inspiration.xlsx_unavailable"); },
      saveAs: async () => ({ status: "failed" as const, code: "inspiration.desktop_export_unavailable" }),
    }),
  });
}

// Android's host boundary remains compatible with the original view imports.
export function createComponentHostPorts(runtime: { invoke: Invoke }) {
  return createMobileHostPorts(runtime.invoke);
}
