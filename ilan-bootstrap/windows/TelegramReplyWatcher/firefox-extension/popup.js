const bridgeTab = document.getElementById("tab-bridge");
const chatgptTab = document.getElementById("tab-chatgpt");
const approvalsTab = document.getElementById("tab-approvals");
const bridgePanel = document.getElementById("bridge-panel");
const chatgptPanel = document.getElementById("chatgpt-panel");
const approvalsPanel = document.getElementById("approvals-panel");
const bridgeState = document.getElementById("bridge-state");
const native = document.getElementById("native");
const queue = document.getElementById("queue");
const bridgeToggle = document.getElementById("bridge-toggle");
const watcherState = document.getElementById("watcher-state");
const chat = document.getElementById("chat");
const delivery = document.getElementById("delivery");
const watcherToggle = document.getElementById("watcher-toggle");
const approvalState = document.getElementById("approval-state");
const approvalList = document.getElementById("approval-list");
const diagnosticsSend = document.getElementById("diagnostics-send");
let lastDecisionMessage = "";

function showTab(name) {
  const bridge = name === "bridge";
  const chatgpt = name === "chatgpt";
  bridgePanel.hidden = !bridge;
  chatgptPanel.hidden = !chatgpt;
  approvalsPanel.hidden = name !== "approvals";
  bridgeTab.setAttribute("aria-selected", String(bridge));
  chatgptTab.setAttribute("aria-selected", String(chatgpt));
  approvalsTab.setAttribute("aria-selected", String(name === "approvals"));
}

bridgeTab.addEventListener("click", () => showTab("bridge"));
chatgptTab.addEventListener("click", () => showTab("chatgpt"));
approvalsTab.addEventListener("click", () => showTab("approvals"));

async function decideApproval(request, decision, buttons) {
  buttons.forEach(button => { button.disabled = true; });
  approvalState.textContent = "Submitting Igor's decision…";
  try {
    const result = await browser.runtime.sendMessage({
      type: "decide-approval",
      request_id: request.request_id,
      payload_hash: request.payload_hash,
      decision
    });
    if (!result || result.ok !== true) {
      lastDecisionMessage = "Decision was not accepted. The request may have expired or already been decided.";
    } else {
      lastDecisionMessage = decision === "approved"
        ? "Approved. Ilan may continue this exact operation."
        : "Rejected. Ilan will not execute this operation.";
    }
  } catch (_) {
    lastDecisionMessage = "Unable to submit decision.";
  }
  await refresh();
  if (!approvalList.children.length && lastDecisionMessage) approvalState.textContent = lastDecisionMessage;
}

function renderApprovals(items, nativeConnected, approvalAvailable) {
  approvalList.replaceChildren();
  approvalsTab.textContent = items.length ? `Approvals (${items.length})` : "Approvals";
  if (!nativeConnected || !approvalAvailable) {
    approvalState.textContent = !nativeConnected
      ? "Native Host disconnected; approval queue is unavailable."
      : "Approval queue unavailable; update the Native Host installation.";
    return;
  }
  const pendingCount = items.filter(request => request.status === "pending").length;
  if (!items.length) {
    approvalState.textContent = lastDecisionMessage || "No pending Igor approvals.";
    return;
  }
  lastDecisionMessage = "";
  approvalState.textContent = pendingCount
    ? `${pendingCount} operation(s) waiting for Igor.`
    : "No pending approvals. Expired requests are retained for review.";
  for (const request of items) {
    const card = document.createElement("article");
    card.className = "approval";
    const heading = document.createElement("strong");
    const expired = request.status === "expired";
    heading.textContent = `${request.tool_name} — mission ${request.mission_id}${expired ? " (EXPIRED)" : ""}`;
    const requestId = document.createElement("small");
    requestId.textContent = `Request ID: ${request.request_id}`;
    const details = document.createElement("pre");
    details.textContent = JSON.stringify(request.details, null, 2);
    const actions = document.createElement("div");
    actions.className = "approval-actions";
    const approve = document.createElement("button");
    approve.type = "button";
    approve.className = "approve";
    approve.textContent = "Approve";
    const reject = document.createElement("button");
    reject.type = "button";
    reject.textContent = "Reject";
    const buttons = [approve, reject];
    approve.disabled = expired;
    reject.disabled = expired;
    if (expired || request.tool_name === "approval_transport_test") {
      const status = document.createElement("small");
      status.textContent = expired
        ? "Expired — retained for review; a new request is required."
        : "Transport-only test — no approval decision is required.";
      card.append(heading, requestId, status, details);
    } else {
      approve.addEventListener("click", () => decideApproval(request, "approved", buttons));
      reject.addEventListener("click", () => decideApproval(request, "rejected", buttons));
      actions.append(...buttons);
      card.append(heading, requestId, details, actions);
    }
    approvalList.append(card);
  }
}

async function refresh() {
  const status = await browser.runtime.sendMessage({ type: "get-watcher-status" });
  const tabs = await browser.tabs.query({ active: true, lastFocusedWindow: true });
  const url = tabs[0] && tabs[0].url ? tabs[0].url : "";
  let ready = false;
  try {
    ready = url.startsWith("https://chatgpt.com/")
      && /\/c\/[A-Za-z0-9_-]+/.test(new URL(url).pathname);
  } catch (_) {}

  bridgeState.textContent = `Tower intake: ${status.bridgeRunning ? "running" : "stopped"}`;
  native.textContent = `Native host: ${status.nativeConnected ? "connected" : "disconnected"}`;
  const counts = status.queueCounts;
  queue.textContent = counts
    ? `Queue: ${counts.pending} pending · ${counts.leased} leased · ${counts.other} other`
    : `Queue: ${status.queued === null ? "unavailable" : status.queued} total`;
  bridgeToggle.textContent = status.bridgeEnabled ? "Stop Bridge" : "Start Bridge";
  watcherState.textContent = `Trigger delivery: ${status.enabled ? "enabled" : "disabled"}`;
  chat.textContent = `ChatGPT conversation: ${ready ? "active" : "not ready"}`;
  delivery.textContent = `Delivery: ${status.lastDelivery || "idle"}${status.lastDeliveryStage && status.lastDeliveryStage !== "idle" ? ` · stage: ${status.lastDeliveryStage}` : ""}`;
  watcherToggle.textContent = status.enabled ? "Disable Trigger delivery" : "Enable Trigger delivery";
  renderApprovals(status.approvals || [], status.nativeConnected === true, status.approvalAvailable === true);
  const displayedIds = (status.approvals || []).map(request => request.request_id);
  if (displayedIds.length) {
    browser.runtime.sendMessage({
      type: "record-extension-display",
      request_ids: displayedIds
    }).catch(() => {});
  }
}

bridgeToggle.addEventListener("click", async () => {
  bridgeToggle.disabled = true;
  try {
    const status = await browser.runtime.sendMessage({ type: "get-watcher-status" });
    await browser.runtime.sendMessage({
      type: "set-bridge-enabled",
      enabled: !status.bridgeEnabled
    });
    await refresh();
  } finally {
    bridgeToggle.disabled = false;
  }
});

diagnosticsSend.addEventListener("click", async () => {
  diagnosticsSend.disabled = true;
  diagnosticsSend.textContent = "Collecting…";
  try {
    const result = await browser.runtime.sendMessage({ type: "send-diagnostic-report" });
    diagnosticsSend.textContent = result && result.ok
      ? "Report sent"
      : "Report failed";
    diagnosticsSend.title = result && result.ok
      ? "Diagnostic report was submitted to this ChatGPT conversation."
      : (result && result.reason) || "Unable to send diagnostic report.";
  } catch (error) {
    diagnosticsSend.textContent = "Report failed";
    diagnosticsSend.title = error && error.message ? error.message : "Unable to send diagnostic report.";
  } finally {
    setTimeout(() => {
      diagnosticsSend.disabled = false;
      diagnosticsSend.textContent = "Send diagnostics";
    }, 2500);
  }
});

watcherToggle.addEventListener("click", async () => {
  watcherToggle.disabled = true;
  try {
    const status = await browser.runtime.sendMessage({ type: "get-watcher-status" });
    await browser.runtime.sendMessage({
      type: "set-watcher-enabled",
      enabled: !status.enabled
    });
    await refresh();
  } finally {
    watcherToggle.disabled = false;
  }
});

refresh().catch(() => {
  bridgeState.textContent = "Bridge status unavailable";
  watcherState.textContent = "Trigger delivery status unavailable";
  approvalState.textContent = "Approval status unavailable";
});
setInterval(() => refresh().catch(() => {}), 1500);
