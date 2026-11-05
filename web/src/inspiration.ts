import { mount } from "../../components/inspiration/mobile/entry.js";
import { invokeHost } from "./native-host.js";
import type { Percent } from "./planning-host-types.js";

export function start(element: HTMLElement, _parameters: URLSearchParams, displayPercent: Percent) {
  const handle = mount(element, invokeHost, { displayPercent });
  let publication = 0;
  const publishHeader = () => {
    const header = handle.getPresentation();
    if (header.stages.length !== 3) return;
    const ticket = ++publication;
    void invokeHost("presentation.header", header).then(() => {
      if (ticket === publication) handle.setHostNavigationAvailable(true);
    }, () => {
      if (ticket === publication) handle.setHostNavigationAvailable(false);
    });
  };
  handle.onPresentationChange(publishHeader);
  window.yichenComponent = { ...handle, setForeground(value) {
    handle.setForeground(value);
    if (value) publishHeader();
  } };
  window.yichenComponent.setDisplayPercent(window.yichenDisplayPercent ?? displayPercent);
  window.yichenComponent.setForeground?.(window.yichenComponentForeground ?? false);
}
