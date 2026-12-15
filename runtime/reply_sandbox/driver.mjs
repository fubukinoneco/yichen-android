import { pump } from "./platform.mjs";
import { attachHtmlVmWorker } from "yichen-desktop-html-worker";

let pending = "";
let started = false;
let closed = false;

const scope = {
  onmessage: null,
  postMessage(message) {
    if (message.type === "error") pending = "E" + message.code;
    else if (message.type === "frame" && !pending.startsWith("E"))
      pending = "F" + JSON.stringify(message.frame);
  },
  close() { closed = true; },
};
attachHtmlVmWorker(scope, __YICHEN_GUEST_SOURCE__);

globalThis.__ycReplyStart = (html) => {
  if (started) return "Einvalid-input";
  started = true;
  scope.onmessage({ data: { type: "start", html } });
  return "";
};

globalThis.__ycReplyStep = (events) => {
  if (!started || events.length > 32) return "Einvalid-input";
  if (!closed) {
    for (const event of events) {
      scope.onmessage?.({ data: { type: "event", event } });
    }
    pump();
  }
  const packet = pending;
  pending = "";
  return packet;
};
