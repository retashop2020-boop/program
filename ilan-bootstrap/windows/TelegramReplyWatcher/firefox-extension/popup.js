const bridgeTab = document.getElementById("tab-bridge");
const chatgptTab = document.getElementById("tab-chatgpt");
const bridgePanel = document.getElementById("bridge-panel");
const chatgptPanel = document.getElementById("chatgpt-panel");
const bridgeState = document.getElementById("bridge-state");
const native = document.getElementById("native");
const queue = document.getElementById("queue");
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
