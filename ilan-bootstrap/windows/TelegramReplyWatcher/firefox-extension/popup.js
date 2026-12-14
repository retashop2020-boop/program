const state = document.getElementById("state");
const native = document.getElementById("native");
const chat = document.getElementById("chat");
const delivery = document.getElementById("delivery");
const toggle = document.getElementById("toggle");

async function refresh() {
  const status = await browser.runtime.sendMessage({ type: "get-watcher-status" });
  const tabs = await browser.tabs.query({ active: true, lastFocusedWindow: true });
  const url = tabs[0] && tabs[0].url ? tabs[0].url : "";
  const ready = url.startsWith("https://chatgpt.com/")
    && /\/c\/[A-Za-z0-9_-]+/.test(new URL(url).pathname);

  state.textContent = status.enabled ? "Watcher: enabled" : "Watcher: disabled";
  native.textContent = `Native host: ${status.nativeConnected ? "connected" : "disconnected"}`;
  chat.textContent = `ChatGPT conversation: ${ready ? "active" : "not ready"}`;
  delivery.textContent = `Delivery: ${status.lastDelivery || "idle"}`;
  toggle.textContent = status.enabled ? "Disable" : "Enable";
}

toggle.addEventListener("click", async () => {
  const status = await browser.runtime.sendMessage({ type: "get-watcher-status" });
  await browser.runtime.sendMessage({
    type: "set-watcher-enabled",
    enabled: !status.enabled
  });
  await refresh();
});

refresh().catch(() => {
  state.textContent = "Watcher status unavailable";
});