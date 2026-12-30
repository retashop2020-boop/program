const HOST = "com.ilan.telegram_reply_watcher";
const CHATGPT_ORIGIN = "https://chatgpt.com/";
let nativePort = null;
let pollTimer = null;
let busy = false;
let lastDelivery = "idle";
let lastDeliveryStage = "idle";
let bridgeRunning = false;
let nativeCommandChain = Promise.resolve();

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
    lastDeliveryStage,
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
    });
    publishStatus();
    ensureBridgePreference();
    schedulePoll(250);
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

async function persistDeliveryStage(stage, outcome, detail, event, payload) {
  try {
    const packet = payload && payload.approval_packet;
    await sendNative({
      command: "record_delivery_stage",
      stage,
      outcome,
      detail: String(detail || "").slice(0, 500),
      request_id: packet && packet.request_id,
      event_key: event && event.event_key
    });
  } catch (_) {
    // Diagnostics must never block or change the delivery/authorization path.
  }
}

async function updateApprovalBadge() {
  if (!nativePort) return;
  try {
    // Telegram decisions are consumed through this extension even when
    // ChatGPT trigger delivery is disabled or no ChatGPT tab is active.
    await sendNative({ command: "process_approval_decisions" });
    const result = await sendNative({ command: "pending_approvals" });
    if (!result.ok || !Array.isArray(result.approvals)) {
      await browser.action.setBadgeText({ text: "!" });
      await browser.action.setBadgeBackgroundColor({ color: "#b54708" });
      return;
    }
    const count = result.approvals.filter(approval => approval.status === "pending").length;
    await browser.action.setBadgeText({ text: count ? String(count) : "" });
    if (count) await browser.action.setBadgeBackgroundColor({ color: "#b42318" });
  } catch (_) {}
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
  let deliveryStage = "preflight";
  let deliveryEvent = null;
  let deliveryPayloadForDiagnostics = null;
  pollTimer = null;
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
    await updateApprovalBadge();
    if (!(await getEnabled())) {
      lastDelivery = "disabled";
      lastDeliveryStage = "idle";
      publishStatus();
      return;
    }
    const tab = await activeChatTab();
    if (!tab) {
      lastDelivery = "waiting-for-chat";
      lastDeliveryStage = "active-chat-tab";
      publishStatus();
      schedulePoll(1500);
      return;
    }

    deliveryStage = "lease";
    const result = await sendNative({ command: "lease_next" });
    if (!result.ok || !result.event) {
      if (!result.ok) {
        await persistDeliveryStage("lease", "failed", "Native Host lease request failed");
      }
      lastDelivery = "idle";
      lastDeliveryStage = "lease";
      publishStatus();
      schedulePoll(1200);
      return;
    }

    deliveryEvent = result.event;
    let deliveryPayload = result.event.payload;
    deliveryPayloadForDiagnostics = deliveryPayload;
    await persistDeliveryStage("lease", "succeeded", "Event leased", result.event, deliveryPayload);
    if (deliveryPayload.approval_candidate === true && !deliveryPayload.approval_packet) {
      deliveryStage = "approval-packet-lookup";
      const packetResult = await sendNative({
        command: "approval_packet_for_event",
        chat_id: deliveryPayload.chat_id,
        original_message_id: deliveryPayload.original_message_id,
        message_id: deliveryPayload.message_id
      });
      if (packetResult.pending === true) {
        await sendNative({
          command: "nack",
          id: result.event.id,
          lease_token: result.event.lease_token
        });
        lastDelivery = "approval-packet-waiting";
        lastDeliveryStage = deliveryStage;
        publishStatus();
        return;
      }
      if (!packetResult.ok || !packetResult.packet) {
        // A missing or mismatched approval packet is not a delivery receipt.
        // Keep the event leased; lease_next can reclaim it after its 180s lease.
        // Never ACK or discard an event whose approval binding failed.
        lastDelivery = "approval-packet-unavailable";
        lastDeliveryStage = deliveryStage;
        publishStatus();
        return;
      }
      deliveryPayload = { ...deliveryPayload, approval_packet: packetResult.packet };
      deliveryPayloadForDiagnostics = deliveryPayload;
    }

    // Approval packets are snapshots captured when the request was created.
    // Refresh their status from the Native Host before exposing them to ChatGPT.
    if (deliveryPayload.approval_candidate === true) {
      const packet = deliveryPayload.approval_packet;
      deliveryStage = "approval-status-lookup";
      await persistDeliveryStage(deliveryStage, "started", "Looking up current approval status", result.event, deliveryPayload);
      const statusResult = packet?.request_id
        ? await sendNative({
          command: "approval_request_status",
          request_id: packet.request_id
        })
        : null;
      const currentRequest = statusResult && statusResult.ok === true
        ? statusResult
        : null;
      if (!currentRequest || currentRequest.payload_hash !== packet?.payload_hash) {
        await persistDeliveryStage(deliveryStage, "failed", "Approval status missing or payload hash mismatch", result.event, deliveryPayload);
        // Missing or mismatched live state is not authorization. Keep the event leased.
        lastDelivery = "approval-status-unavailable";
        lastDeliveryStage = deliveryStage;
        publishStatus();
        return;
      }
      await persistDeliveryStage(deliveryStage, "succeeded", "Approval status and payload hash verified", result.event, deliveryPayload);
      const transportDeadline = Number(currentRequest.delivery_expires_at);
      const transportExpired = packet?.transport_only === true
        && (!Number.isFinite(transportDeadline) || transportDeadline <= Date.now() / 1000);
      const approvalExpired = packet?.transport_only !== true
        && Number(currentRequest.expires_at) <= Date.now() / 1000;
      if (currentRequest.status !== "pending" || transportExpired || approvalExpired) {
        deliveryStage = "approval-terminal-ack";
        const retired = await sendNative({
          command: "ack_approval_not_pending",
          id: result.event.id,
          lease_token: result.event.lease_token,
          request_id: packet.request_id,
          payload_hash: packet.payload_hash,
          detail: `Approval request is ${currentRequest.status}; not dispatched to ChatGPT`
        });
        lastDelivery = retired && retired.ok === true
          ? "approval-not-pending-not-dispatched"
          : "approval-terminal-ack-rejected";
        lastDeliveryStage = deliveryStage;
        publishStatus();
        return;
      }
      deliveryPayload = {
        ...deliveryPayload,
        approval_packet: {
          ...packet,
          request_status: currentRequest.status,
          expires_at: currentRequest.expires_at,
          delivery_expires_at: currentRequest.delivery_expires_at
        }
      };
      deliveryPayloadForDiagnostics = deliveryPayload;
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

    deliveryStage = "content-script-dispatch";
    await persistDeliveryStage(deliveryStage, "started", "Dispatching bound Telegram event to ChatGPT content script", result.event, deliveryPayload);
    const response = await browser.tabs.sendMessage(tab.id, {
      type: "deliver-trigger",
      payload: deliveryPayload
    });
    if (response && response.sent === true
      && response.receipt === "chatgpt_message_observed") {
      deliveryStage = "queue-ack";
      lastDeliveryStage = deliveryStage;
      await persistDeliveryStage(deliveryStage, "started", "Exact ChatGPT user message observed; queue ACK in progress", result.event, deliveryPayload);
      const ackResult = await sendNative({
        command: "ack",
        id: result.event.id,
        lease_token: result.event.lease_token,
        outcome: "chatgpt_message_observed",
        detail: "Exact Trigger user message observed in the active ChatGPT conversation"
      });
      if (ackResult && ackResult.ok === true) {
        await persistDeliveryStage(deliveryStage, "succeeded", "Queue ACK persisted", result.event, deliveryPayload);
        lastDelivery = "delivered-confirmed";
      } else {
        await persistDeliveryStage(deliveryStage, "failed", "Native Host rejected queue ACK", result.event, deliveryPayload);
        // The ChatGPT user message is visible, but the durable queue ACK was rejected.
        // Keep the event leased; never report delivery as confirmed without queue deletion.
        lastDelivery = "ack-rejected";
      }
    } else {
      await persistDeliveryStage(deliveryStage, "failed", (response && response.reason) || "Content script did not confirm message observation", result.event, deliveryPayload);
      if (!(await getEnabled())) {
        const nackResult = await sendNative({
          command: "nack",
          id: result.event.id,
          lease_token: result.event.lease_token
        });
        lastDelivery = nackResult && nackResult.ok === true
          ? "disabled-event-returned-to-pending"
          : "disabled-event-nack-rejected";
      } else {
        // Keep the event leased after a failed UI dispatch while delivery is enabled.
        // The 180-second lease avoids immediate duplicate insertion during bounded waits.
        lastDelivery = (response && response.reason) || "retry-wait-lease-expiry";
      }
      lastDeliveryStage = deliveryStage;
    }
    publishStatus();
  } catch (error) {
    await persistDeliveryStage(
      deliveryStage, "failed",
      error && error.message ? error.message : "Unexpected delivery-stage error",
      deliveryEvent, deliveryPayloadForDiagnostics
    );
    lastDelivery = `delivery-error:${deliveryStage}`;
    lastDeliveryStage = deliveryStage;
    publishStatus();
  } finally {
    busy = false;
    schedulePoll(
      lastDelivery.startsWith("delivery-error:") ? 3000
        : lastDelivery === "approval-packet-waiting" ? 1500
          : lastDelivery === "approval-packet-unavailable"
          || lastDelivery === "ack-rejected"
          || lastDelivery === "approval-terminal-ack-rejected" ? 61000 : 800
    );
  }
}

browser.runtime.onMessage.addListener(async (message, sender) => {
  if (message && message.type === "send-diagnostic-report") {
    const tab = await activeChatTab();
    if (!tab) return { ok: false, reason: "Open an active ChatGPT conversation first." };
    if (!nativePort) connectNative();
    if (!nativePort) return { ok: false, reason: "Native Host connection could not be established." };
    try {
      const preferences = await browser.storage.local.get({
        enabled: false,
        bridgeEnabled: false
      });
      const native = await sendNative({ command: "queue_diagnostics" });
      const bridge = await sendNative({ command: "bridge_status" });
      if (!native.ok || !native.queue) {
        return { ok: false, reason: "Native Host diagnostics are unavailable." };
      }
      const report = {
        schema: "ilan.extension.diagnostics.v1",
        capturedAt: new Date().toISOString(),
        extension: { version: browser.runtime.getManifest().version },
        preferences: {
          triggerDeliveryEnabled: preferences.enabled === true,
          bridgeEnabled: preferences.bridgeEnabled === true
        },
        runtime: {
          nativeConnected: !!nativePort,
          bridgeRunning: bridge.ok === true && bridge.running === true,
          busy,
          pollScheduled: pollTimer !== null,
          lastDelivery,
          lastDeliveryStage,
          activeChatConversation: true
        },
        queue: native.queue,
        recentDeliveryStages: native.recent_delivery_stages || []
      };
      const response = await browser.tabs.sendMessage(tab.id, {
        type: "deliver-diagnostic-report",
        report: JSON.stringify(report, null, 2)
      });
      return response && response.sent === true
        ? { ok: true, sent: true }
        : { ok: false, reason: (response && response.reason) || "ChatGPT did not confirm the diagnostic report." };
    } catch (error) {
      return { ok: false, reason: error && error.message ? error.message : "Diagnostic report failed." };
    }
  }
  if (message && message.type === "get-watcher-status") {
    let queued = null;
    let queueCounts = null;
    let approvals = [];
    let approvalAvailable = false;
    if (nativePort) {
      try {
        const bridgeStatus = await sendNative({ command: "bridge_status" });
        bridgeRunning = bridgeStatus.ok === true && bridgeStatus.running === true;
        const queueStatus = await sendNative({ command: "queue_status" });
        if (queueStatus.ok) {
          queued = queueStatus.total ?? queueStatus.queued;
          queueCounts = {
            pending: Number(queueStatus.pending || 0),
            leased: Number(queueStatus.leased || 0),
            other: Number(queueStatus.other || 0),
            total: Number(queueStatus.total ?? queueStatus.queued ?? 0)
          };
        }
        const approvalStatus = await sendNative({ command: "pending_approvals" });
        if (approvalStatus.ok && Array.isArray(approvalStatus.approvals)) {
          approvals = approvalStatus.approvals;
          approvalAvailable = true;
        }
      } catch (_) {
        bridgeRunning = false;
      }
    }
    const enabled = await getEnabled();
    if (!enabled && lastDelivery === "idle") {
      lastDelivery = "disabled";
      lastDeliveryStage = "idle";
    }
    return {
      enabled,
      nativeConnected: !!nativePort,
      bridgeRunning,
      bridgeEnabled: await getBridgeEnabled(),
      queued,
      queueCounts,
      approvals,
      approvalAvailable,
      lastDelivery,
      lastDeliveryStage
    };
  }
  if (message && message.type === "record-extension-display") {
    if (!nativePort) connectNative();
    try {
      if (!nativePort) throw new Error("Native host disconnected");
      const ids = Array.isArray(message.request_ids) ? message.request_ids : [];
      const results = [];
      for (const requestId of ids) {
        results.push(await sendNative({
          command: "record_approval_delivery_receipt",
          request_id: requestId,
          destination: "extension",
          outcome: "extension_displayed",
          detail: "Approval card rendered in the Firefox extension"
        }));
      }
      return { ok: results.every(result => result.ok === true), recorded: results.length };
    } catch (error) {
      return { ok: false, error: error.message };
    }
  }
  if (message && message.type === "queue-chatgpt-approval-decision") {
    if (!sender || !sender.url || !sender.url.startsWith(CHATGPT_ORIGIN)) {
      return { ok: false, queued: false, error: "untrusted decision source" };
    }
    if (!nativePort) connectNative();
    try {
      if (!nativePort) throw new Error("Native host disconnected");
      const result = await sendNative({
        command: "queue_chatgpt_approval_decision",
        request_id: message.request_id,
        payload_hash: message.payload_hash,
        decision: message.decision
      });
      return result;
    } catch (error) {
      return { ok: false, queued: false, error: error.message };
    }
  }
  if (message && message.type === "decide-approval") {
    if (!nativePort) connectNative();
    try {
      if (!nativePort) throw new Error("Native host disconnected");
      const result = await sendNative({
        command: "decide_approval",
        request_id: message.request_id,
        payload_hash: message.payload_hash,
        decision: message.decision
      });
      await updateApprovalBadge();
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
    const enabled = message.enabled === true;
    await browser.storage.local.set({ enabled });
    lastDelivery = enabled ? "enabled" : "disabled";
    lastDeliveryStage = "idle";
    if (enabled) connectNative();
    publishStatus();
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