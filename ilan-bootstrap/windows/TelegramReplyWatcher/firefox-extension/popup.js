const bridgeTab = document.getElementById("tab-bridge");
const chatgptTab = document.getElementById("tab-chatgpt");
const bridgePanel = document.getElementById("bridge-panel");
const chatgptPanel = document.getElementById("chatgpt-panel");
const bridgeState = document.getElementById("bridge-state");
const native = document.getElementById("native");
const queue = document.querySelector("#bridge-panel #queue");
const approvalList = document.getElementById("approval-list");
const approvalEmpty = document.getElementById("approval-empty");
const bridgeToggle = document.getElementById("bridge-toggle");
const watcherState = document.getElementById("watcher-state");
const chat = document.getElementById("chat");
const delivery = document.getElementById("delivery");
const watcherToggle = document.getElementById("watcher-toggle");

function showTab(name) {
  const bridge = name === "bridge";
  bridgePanel.hidden = !bridge;
  chatgptPanel.hidden = bridge;
  bridgeTab.setAttribute("aria-selected", String(bridge));
  chatgptTab.setAttribute("aria-selected", String(!bridge));
}

bridgeTab.addEventListener("click", () => showTab("bridge"));
chatgptTab.addEventListener("click", () => showTab("chatgpt"));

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
  queue.textContent = `Queued events: ${status.queued === null ? "unavailable" : status.queued}`;
  bridgeToggle.textContent = status.bridgeEnabled ? "Stop Bridge" : "Start Bridge";
  watcherState.textContent = `Trigger delivery: ${status.enabled ? "enabled" : "disabled"}`;
  chat.textContent = `ChatGPT conversation: ${ready ? "active" : "not ready"}`;
  delivery.textContent = `Delivery: ${status.lastDelivery || "idle"}`;
  renderApprovals(status.approvals || [], status.approvalChannelReady === true);
  watcherToggle.textContent = status.enabled ? "Disable Trigger delivery" : "Enable Trigger delivery";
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
});

function renderApprovals(items, channelReady) {
  approvalList.replaceChildren();
  approvalEmpty.hidden = items.length > 0;
  approvalEmpty.textContent = channelReady ? "No pending approvals." : "Approval channel unavailable (Relay or credential).";
  for (const item of items) {
    const card = document.createElement("article");
    const heading = document.createElement("strong");
    heading.textContent = `Tool: ${item.tool_name}`;
    const operation = document.createElement("pre");
    operation.textContent = item.operation;
    const args = document.createElement("pre");
    args.textContent = JSON.stringify(item.arguments, null, 2);
    const digest = document.createElement("small");
    digest.textContent = `Request: ${item.request_id}\nDigest: ${item.digest}`;
    const actions = document.createElement("div");
    for (const decision of ["approve", "reject"]) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = decision === "approve" ? "Approve" : "Reject";
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          const result = await browser.runtime.sendMessage({
            type: "decide-approval", request_id: item.request_id,
            digest: item.digest, decision
          });
          if (!result || result.ok !== true) throw new Error("Decision was not accepted");
          await refresh();
        } catch (_) {
          button.disabled = false;
        }
      });
      actions.append(button);
    }
    card.append(heading, operation, args, digest, actions);
    approvalList.append(card);
  }
}
