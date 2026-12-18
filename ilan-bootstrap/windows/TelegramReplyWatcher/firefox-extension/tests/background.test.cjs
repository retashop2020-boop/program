const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");

function createHarness(options = {}) {
  let runtimeListener;
  const nativeRequests = [];
  const acknowledgements = [];
  const portListeners = new Set();
  let enabled = options.enabled !== false;
  let tabQueryCount = 0;
  let deliveryCalls = 0;
  const event = {
    id: 41,
    lease_token: "lease-41",
    payload: { chat_id: "-1004416890064", message_id: "message-41" }
  };
  const port = {
    onMessage: {
      addListener(fn) { portListeners.add(fn); },
      removeListener(fn) { portListeners.delete(fn); }
    },
    onDisconnect: { addListener() {} },
    postMessage(message) {
      nativeRequests.push(message);
      let response = { ok: true };
      if (message.command === "pending_approvals") response = { ok: true, approvals: [] };
      if (message.command === "lease_next") {
        response = { ok: true, event };
        if (options.afterLease) options.afterLease({ setEnabled: value => { enabled = value; } });
      }
      if (message.command === "ack" || message.command === "nack") acknowledgements.push(message);
      queueMicrotask(() => [...portListeners].forEach(listener => listener(response)));
    }
  };
  const browser = {
    storage: {
      local: {
        get: async defaults => defaults.enabled !== undefined
          ? { enabled }
          : { bridgeEnabled: false },
        set: async () => {}
      },
      onChanged: { addListener() {} }
    },
    runtime: {
      connectNative: () => port,
      sendMessage: async () => {},
      onMessage: { addListener: fn => { runtimeListener = fn; } },
      onStartup: { addListener() {} },
      onInstalled: { addListener() {} }
    },
    tabs: {
      query: async () => {
        tabQueryCount += 1;
        if (options.tabSequence) {
          const tab = options.tabSequence[Math.min(tabQueryCount - 1, options.tabSequence.length - 1)];
          return tab === null ? [] : [tab];
        }
        return options.tab === null ? [] : [options.tab || { id: 7, url: "https://chatgpt.com/c/test-conversation" }];
      },
      sendMessage: async () => {
        deliveryCalls += 1;
        return options.deliveryResponse || { sent: true, receipt: "chat_message_observed" };
      }
    },
    action: { setBadgeText: async () => {}, setBadgeBackgroundColor: async () => {} }
  };
  const context = {
    browser, URL, setTimeout: () => 1, clearTimeout: () => {},
    queueMicrotask, console
  };
  runInNewContext(
    readFileSync(join(__dirname, "..", "background.js"), "utf8")
      + "\nglobalThis.__test = { pollOnce };",
    context
  );
  return {
    context, nativeRequests, acknowledgements,
    get deliveryCalls() { return deliveryCalls; },
    getRuntimeListener: () => runtimeListener
  };
}

test("Background ACKs a leased event only after an exact observed-message receipt", async () => {
  const harness = createHarness();
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 1);
  assert.equal(harness.acknowledgements[0].command, "ack");
  assert.equal(harness.acknowledgements[0].outcome, "chat_message_observed");
  assert.equal(harness.acknowledgements[0].lease_token, "lease-41");
});

test("Background keeps the lease when Content Script does not return a valid receipt", async () => {
  const harness = createHarness({ deliveryResponse: { sent: false, reason: "generation-wait-timeout" } });
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 0);
});

test("Background does not lease an event when the active tab is not a ChatGPT conversation", async () => {
  const harness = createHarness({ tab: { id: 7, url: "https://example.com/" } });
  await harness.context.__test.pollOnce();
  assert.equal(harness.nativeRequests.some(request => request.command === "lease_next"), false);
  assert.equal(harness.acknowledgements.length, 0);
});


test("Background NACKs a leased event if delivery is disabled before dispatch", async () => {
  const harness = createHarness({
    afterLease: ({ setEnabled }) => setEnabled(false)
  });
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 1);
  assert.equal(harness.acknowledgements[0].command, "nack");
  assert.equal(harness.acknowledgements[0].id, 41);
  assert.equal(harness.acknowledgements[0].lease_token, "lease-41");
  assert.equal(harness.deliveryCalls, 0);
});

test("Background NACKs a leased event if the active ChatGPT tab changes before dispatch", async () => {
  const harness = createHarness({
    tabSequence: [
      { id: 7, url: "https://chatgpt.com/c/first-conversation" },
      { id: 8, url: "https://chatgpt.com/c/second-conversation" }
    ]
  });
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 1);
  assert.equal(harness.acknowledgements[0].command, "nack");
  assert.equal(harness.acknowledgements[0].id, 41);
  assert.equal(harness.acknowledgements[0].lease_token, "lease-41");
  assert.equal(harness.deliveryCalls, 0);
});
