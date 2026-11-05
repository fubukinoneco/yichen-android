const XINGSHI_FORMAL_REQUEST_SOURCE = "yichen.beichen.xingshi_formal";
const XINGSHI_FORMAL_RESPONSE_SOURCE = "yichen.desktop.xingshi_formal";
const xingshiFormalPending = new Map();
let xingshiFormalParentOrigin = null;
let xingshiFormalReadyWaiter = null;
let xingshiFormalReadyResolve = null;
let xingshiFormalReadyTimeout = null;
window.addEventListener("message", (event) => {
  if (event.source !== window.parent) return;
  const message = event.data;
  if (
    !message ||
    message.source !== XINGSHI_FORMAL_RESPONSE_SOURCE ||
    message.version !== 1
  )
    return;
  if (message.ready === true && event.origin && event.origin !== "null") {
    xingshiFormalParentOrigin = event.origin;
    if (xingshiFormalReadyResolve) {
      const resolve = xingshiFormalReadyResolve;
      clearTimeout(xingshiFormalReadyTimeout);
      xingshiFormalReadyWaiter = null;
      xingshiFormalReadyResolve = null;
      xingshiFormalReadyTimeout = null;
      resolve(event.origin);
    }
    return;
  }
  if (!xingshiFormalParentOrigin || event.origin !== xingshiFormalParentOrigin)
    return;
  const pending = xingshiFormalPending.get(String(message.request_id || ""));
  if (!pending) return;
  xingshiFormalPending.delete(String(message.request_id));
  clearTimeout(pending.timeout);
  if (message.ok === true) {
    pending.resolve(message.result);
    return;
  }
  pending.reject(
    new Error(String(message.error_code || "xingshi.formal_host_failed")),
  );
});
const xingshiFormalWaitForReady = () => {
  if (xingshiFormalParentOrigin)
    return Promise.resolve(xingshiFormalParentOrigin);
  if (xingshiFormalReadyWaiter) return xingshiFormalReadyWaiter;
  xingshiFormalReadyWaiter = new Promise((resolve, reject) => {
    xingshiFormalReadyResolve = resolve;
    xingshiFormalReadyTimeout = setTimeout(() => {
      if (xingshiFormalReadyWaiter === null) return;
      xingshiFormalReadyWaiter = null;
      xingshiFormalReadyResolve = null;
      xingshiFormalReadyTimeout = null;
      reject(new Error("xingshi.formal_desktop_host_timeout"));
    }, 3000);
  });
  return xingshiFormalReadyWaiter;
};
const xingshiFormalHostRequest = async (action, payload = {}) => {
  if (!embedded || window.parent === window)
    throw new Error("xingshi.formal_desktop_host_unavailable");
  await xingshiFormalWaitForReady();
  return new Promise((resolve, reject) => {
    const requestId = crypto.randomUUID();
    const timeout = setTimeout(() => {
      xingshiFormalPending.delete(requestId);
      reject(new Error("xingshi.formal_desktop_host_timeout"));
    }, 10000);
    xingshiFormalPending.set(requestId, { resolve, reject, timeout });
    window.parent.postMessage(
      {
        source: XINGSHI_FORMAL_REQUEST_SOURCE,
        version: 1,
        request_id: requestId,
        action,
        payload,
      },
      xingshiFormalParentOrigin,
    );
  });
};
const XINGSHI_ORGANIZER_SCHEDULE_STATUS_VERSION = 2;
const BEICHEN_GOVERNANCE_REQUEST_SOURCE = "yichen.beichen.governance";
const BEICHEN_GOVERNANCE_RESPONSE_SOURCE = "yichen.desktop.governance";
const beichenGovernancePending = new Map();
let beichenGovernanceParentOrigin = null;
let beichenGovernanceReadyWaiter = null;
let beichenGovernanceReadyResolve = null;
let beichenGovernanceReadyTimeout = null;
window.addEventListener("message", (event) => {
  if (event.source !== window.parent) return;
  const message = event.data;
  if (
    !message ||
    message.source !== BEICHEN_GOVERNANCE_RESPONSE_SOURCE ||
    message.version !== 1
  )
    return;
  if (message.ready === true && event.origin && event.origin !== "null") {
    beichenGovernanceParentOrigin = event.origin;
    if (beichenGovernanceReadyResolve) {
      const resolve = beichenGovernanceReadyResolve;
      clearTimeout(beichenGovernanceReadyTimeout);
      beichenGovernanceReadyWaiter = null;
      beichenGovernanceReadyResolve = null;
      beichenGovernanceReadyTimeout = null;
      resolve(event.origin);
    }
    return;
  }
  if (
    !beichenGovernanceParentOrigin ||
    event.origin !== beichenGovernanceParentOrigin
  )
    return;
  const pending = beichenGovernancePending.get(
    String(message.request_id || ""),
  );
  if (!pending) return;
  beichenGovernancePending.delete(String(message.request_id));
  clearTimeout(pending.timeout);
  if (message.ok === true) {
    pending.resolve(message.result);
    return;
  }
  pending.reject(
    new Error(String(message.error_code || "beichen.governance_host_failed")),
  );
});
const beichenGovernanceWaitForReady = () => {
  if (beichenGovernanceParentOrigin)
    return Promise.resolve(beichenGovernanceParentOrigin);
  if (beichenGovernanceReadyWaiter) return beichenGovernanceReadyWaiter;
  beichenGovernanceReadyWaiter = new Promise((resolve, reject) => {
    beichenGovernanceReadyResolve = resolve;
    beichenGovernanceReadyTimeout = setTimeout(() => {
      if (beichenGovernanceReadyWaiter === null) return;
      beichenGovernanceReadyWaiter = null;
      beichenGovernanceReadyResolve = null;
      beichenGovernanceReadyTimeout = null;
      reject(new Error("beichen.governance_desktop_host_timeout"));
    }, 3000);
  });
  return beichenGovernanceReadyWaiter;
};
const beichenGovernanceHostRequest = async (action, payload = {}) => {
  if (!embedded || window.parent === window)
    throw new Error("beichen.governance_desktop_host_unavailable");
  await beichenGovernanceWaitForReady();
  return new Promise((resolve, reject) => {
    const requestId = crypto.randomUUID();
    const timeout = setTimeout(() => {
      beichenGovernancePending.delete(requestId);
      reject(new Error("beichen.governance_desktop_host_timeout"));
    }, 10000);
    beichenGovernancePending.set(requestId, { resolve, reject, timeout });
    window.parent.postMessage(
      {
        source: BEICHEN_GOVERNANCE_REQUEST_SOURCE,
        version: 1,
        request_id: requestId,
        action,
        payload,
      },
      beichenGovernanceParentOrigin,
    );
  });
};

const BEICHEN_SETTINGS_REQUEST_SOURCE = "yichen.beichen.settings";
const BEICHEN_SETTINGS_RESPONSE_SOURCE = "yichen.desktop.beichen_settings";
const beichenSettingsPending = new Map();
let beichenSettingsParentOrigin = null;
let beichenSettingsReadyWaiter = null;
window.addEventListener("message", (event) => {
  if (event.source !== window.parent) return;
  const message = event.data;
  if (
    !message ||
    message.source !== BEICHEN_SETTINGS_RESPONSE_SOURCE ||
    message.version !== 1
  )
    return;
  if (message.ready === true && event.origin && event.origin !== "null") {
    beichenSettingsParentOrigin = event.origin;
    return;
  }
  if (
    !beichenSettingsParentOrigin ||
    event.origin !== beichenSettingsParentOrigin
  )
    return;
  const key = String(message.request_id || "");
  const pending = beichenSettingsPending.get(key);
  if (!pending) return;
  beichenSettingsPending.delete(key);
  clearTimeout(pending.timeout);
  if (message.ok === true) pending.resolve(message.result);
  else
    pending.reject(
      new Error(
        String(message.error_code || "beichen.settings.bridge.command_failed"),
      ),
    );
});
const beichenSettingsWaitForReady = () => {
  if (beichenSettingsParentOrigin)
    return Promise.resolve(beichenSettingsParentOrigin);
  if (beichenSettingsReadyWaiter) return beichenSettingsReadyWaiter;
  beichenSettingsReadyWaiter = new Promise((resolve, reject) => {
    const started = Date.now();
    const poll = () => {
      if (beichenSettingsParentOrigin) {
        beichenSettingsReadyWaiter = null;
        resolve(beichenSettingsParentOrigin);
        return;
      }
      if (Date.now() - started >= 3000) {
        beichenSettingsReadyWaiter = null;
        reject(new Error("beichen.settings.bridge.host_timeout"));
        return;
      }
      setTimeout(poll, 50);
    };
    poll();
  });
  return beichenSettingsReadyWaiter;
};
const beichenSettingsHostRequest = async (action, payload = {}) => {
  if (!embedded || window.parent === window)
    throw new Error("beichen.settings.bridge.host_unavailable");
  await beichenSettingsWaitForReady();
  return new Promise((resolve, reject) => {
    const requestId = crypto.randomUUID();
    const timeout = setTimeout(() => {
      beichenSettingsPending.delete(requestId);
      reject(new Error("beichen.settings.bridge.host_timeout"));
    }, 10000);
    beichenSettingsPending.set(requestId, { resolve, reject, timeout });
    window.parent.postMessage(
      {
        source: BEICHEN_SETTINGS_REQUEST_SOURCE,
        version: 1,
        request_id: requestId,
        action,
        payload,
      },
      beichenSettingsParentOrigin,
    );
  });
};
