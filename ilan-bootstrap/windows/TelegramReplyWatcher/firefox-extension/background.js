const HOST = "com.ilan.telegram_reply_watcher";
const CHATGPT_ORIGIN = "https://chatgpt.com/";
let nativePort = null;
let pollTimer = null;
let busy = false;
let lastDelivery = "idle";
let bridgeRunning = false;
let nativeCommandChain = Promise.resolve();
let approvalTimer = null;
const notifiedApprovals = new Set();
let approvalChannelReady = false;

async function getEnabled() {
  const state = await browser.storage.local.get({ enabled: false });
  return state.enabled === true;
}

async function getBridgeEnabled() {
  const state = await browser.storage.local.get({ bridgeEnabled: false });
  return state.bridgeEnabled === true;
}

async function ensureBridgePreference() {
  if (!nativePort || !(await getBridgeEnabled())) return;
  try {
    const result = await sendNative({ command: "bridge_start" });
    bridgeRunning = result.ok === true && result.running === true;
    publishStatus();
  } catch (_) {
    bridgeRunning = false;
    publishStatus({ lastDelivery: "bridge-start-error" });
  }
}

function publishStatus(extra = {}) {
  browser.runtime.sendMessage({
    type: "watcher-status",
    enabled: undefined,
    nativeConnected: !!nativePort,
    lastDelivery,
    ...extra
  }).catch(() => {});
}

function connectNative() {
  if (nativePort) return;
  try {
    nativePort = browser.runtime.connectNative(HOST);
    nativePort.onDisconnect.addListener(() => {
      nativePort = null;
      bridgeRunning = false;
      busy = false;
      publishStatus({ lastDelivery: "native-disconnected" });
      schedulePoll(3000);
      scheduleApprovalPoll(3000);
    });
    publishStatus();
    ensureBridgePreference();
    schedulePoll(250);
    scheduleApprovalPoll(250);
  } catch (_) {
    nativePort = null;
    publishStatus({ lastDelivery: "native-error" });
    schedulePoll(5000);
  }
}

function sendNative(message) {
  const execute = () => new Promise((resolve, reject) => {
    if (!nativePort) return reject(new Error("Native host disconnected"));
    const port = nativePort;
    const onMessage = response => {
      port.onMessage.removeListener(onMessage);
      resolve(response);
    };
    port.onMessage.addListener(onMessage);
    try {
      port.postMessage(message);
    } catch (error) {
      port.onMessage.removeListener(onMessage);
      reject(error);
    }
  });
  const result = nativeCommandChain.then(execute, execute);
  nativeCommandChain = result.catch(() => {});
  return result;
}

function schedulePoll(delay = 1200) {
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = setTimeout(pollOnce, delay);
}

async function activeChatTab() {
  const tabs = await browser.tabs.query({ active: true, lastFocusedWindow: true });
  const tab = tabs[0];
  if (!tab || !tab.url || !tab.url.startsWith(CHATGPT_ORIGIN)) return null;
  if (!/\/c\/[A-Za-z0-9_-]+/.test(new URL(tab.url).pathname)) return null;
  return tab;
}

async function pollOnce() {
  pollTimer = null;
  if (!(await getEnabled())) {
    publishStatus({ lastDelivery: "disabled" });
    schedulePoll(2000);
    return;
  }
  if (!nativePort) {
    connectNative();
    return;
  }
  if (busy) {
    schedulePoll(500);
    return;
  }

  busy = true;
  try {
    const tab = await activeChatTab();
    if (!tab) {
      lastDelivery = "waiting-for-chat";
      publishStatus();
      schedulePoll(1500);
      return;
    }

    const result = await sendNative({ command: "lease_next" });
    if (!result.ok || !result.event) {
      lastDelivery = "idle";
      publishStatus();
      schedulePoll(1200);
      return;
    }

    // Re-check the toggle and active tab immediately before dispatch.
    if (!(await getEnabled())) {
      await sendNative({
        command: "nack",
        id: result.event.id,
        lease_token: result.event.lease_token
      });
      lastDelivery = "disabled";
      publishStatus();
      schedulePoll(1500);
      return;
    }
    const currentTab = await activeChatTab();
    if (!currentTab || currentTab.id !== tab.id) {
      await sendNative({
        command: "nack",
        id: result.event.id,
        lease_token: result.event.lease_token
      });
      lastDelivery = "waiting-for-chat";
      publishStatus();
      schedulePoll(1500);
      return;
    }

    const response = await browser.tabs.sendMessage(tab.id, {
      type: "deliver-trigger",
      payload: result.event.payload
    });
    if (response && response.sent === true) {
      await sendNative({
        command: "ack",
        id: result.event.id,
        lease_token: result.event.lease_token
      });
      lastDelivery = "sent";
    } else {
      // Keep the event leased after a failed UI dispatch. Immediate NACK
      // caused the same trigger to be inserted again on every poll cycle.
      // The lease expires after 60 seconds, allowing a cautious retry.
      lastDelivery = (response && response.reason) || "retry-wait-lease-expiry";
    }
    publishStatus();
  } catch (_) {
    lastDelivery = "delivery-error";
    publishStatus();
  } finally {
    busy = false;
    schedulePoll(lastDelivery === "delivery-error" ? 3000 : 800);
  }
}

browser.runtime.onMessage.addListener(async message => {
  if (message && message.type === "get-watcher-status") {
    let queued = null;
    if (nativePort) {
      try {
        const bridgeStatus = await sendNative({ command: "bridge_status" });
        bridgeRunning = bridgeStatus.ok === true && bridgeStatus.running === true;
        const queueStatus = await sendNative({ command: "queue_status" });
        if (queueStatus.ok) queued = queueStatus.queued;
      } catch (_) {
        bridgeRunning = false;
      }
    }
    let approvals = [];
    approvalChannelReady = false;
    if (nativePort) {
      try {
        const pending = await sendNative({ command: "approval_pending" });
        approvalChannelReady = pending.ok === true;
        if (approvalChannelReady) approvals = pending.requests || [];
      } catch (_) {}
    }
    return {
      approvals,
      approvalChannelReady,
      enabled: await getEnabled(),
      nativeConnected: !!nativePort,
      bridgeRunning,
      bridgeEnabled: await getBridgeEnabled(),
      queued,
      lastDelivery
    };
  }
  if (message && message.type === "decide-approval") {
    try {
      const result = await sendNative({
        command: "approval_decision",
        request_id: message.request_id,
        digest: message.digest,
        decision: message.decision
      });
      if (result.ok) {
        notifiedApprovals.delete(message.request_id);
        scheduleApprovalPoll(50);
      }
      return result;
    } catch (error) {
      return { ok: false, error: error.message };
    }
  }
  if (message && message.type === "set-bridge-enabled") {
    const enabled = message.enabled === true;
    await browser.storage.local.set({ bridgeEnabled: enabled });
    if (!nativePort) connectNative();
    try {
      if (!nativePort) throw new Error("Native host disconnected");
      const result = await sendNative({ command: enabled ? "bridge_start" : "bridge_stop" });
      if (!result.ok) throw new Error(result.error || "Bridge command failed");
      bridgeRunning = result.running === true;
      publishStatus({ lastDelivery: enabled ? "bridge-started" : "bridge-stopped" });
      return { ok: true, bridgeRunning };
    } catch (error) {
      if (!enabled) bridgeRunning = false;
      publishStatus({ lastDelivery: "bridge-control-error" });
      return { ok: false, error: error.message };
    }
  }
  if (message && message.type === "set-watcher-enabled") {
    await browser.storage.local.set({ enabled: message.enabled === true });
    if (message.enabled === true) connectNative();
    publishStatus({ lastDelivery: message.enabled ? "enabled" : "disabled" });
    schedulePoll(50);
    return { ok: true };
  }
});

browser.runtime.onStartup.addListener(() => connectNative());
browser.runtime.onInstalled.addListener(() => connectNative());
browser.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.enabled) schedulePoll(50);
});
connectNative();
function scheduleApprovalPoll(delay = 2000) {
  if (approvalTimer) clearTimeout(approvalTimer);
  approvalTimer = setTimeout(pollApprovals, delay);
}

async function pollApprovals() {
  approvalTimer = null;
  try {
    if (!nativePort) connectNative();
    if (nativePort) {
      const result = await sendNative({ command: "approval_pending" });
      approvalChannelReady = result.ok === true;
      const items = approvalChannelReady ? (result.requests || []) : [];
      for (const item of items) {
        if (notifiedApprovals.has(item.request_id)) continue;
        notifiedApprovals.add(item.request_id);
        browser.notifications.create(`ilan-approval-${item.request_id}`, {
          type: "basic",
          iconUrl: browser.runtime.getURL("icon.svg"),
          title: "Ilan needs Igor's approval",
          message: `Tool: ${item.tool_name}\nOpen the Watcher popup to review.`
        }).catch(() => {});
      }
      browser.action.setBadgeText({ text: items.length ? String(items.length) : "" });
      publishStatus({ approvalChannelReady });
    }
  } catch (_) {
    approvalChannelReady = false;
    publishStatus({ approvalChannelReady });
  }
  scheduleApprovalPoll(2000);
}
