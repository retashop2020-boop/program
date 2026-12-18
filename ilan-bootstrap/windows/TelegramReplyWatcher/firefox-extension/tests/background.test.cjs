const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");

function loadBackground({ enabled = true, tab = { id: 7, url: "https://chatgpt.com/c/test-conversation" }, deliveryResponse = { sent: true, receipt: "chat_message_observed" } } = {}) {
  let runtimeListener;
  const nativeRequests = [];
  const acknowledgements = [];
  const portListeners = new Set();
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
      if (message.command === "lease_next") response = { ok: true, event };
      if (message.command === "ack" || message.command === "nack") {
        acknowledgements.push(message);
      }
      queueMicrotask(() => {
        for (const listener of [...portListeners]) listener(response);
      });
    }
  };
  const browser = {
    storage: {
      local: {
        get: async defaults => ({
          enabled: Object.hasOwn(defaults, "enabled") ? enabled : undefined,
          bridgeEnabled: false
        }),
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
      query: async () => tab ? [tab] : [],
      sendMessage: async () => deliveryResponse
    },
    action: {
      setBadgeText: async () => {},
      setBadgeBackgroundColor: async () => {}
    }
  };
  const source = readFileSync(join(__dirname, "..", "background.js"), "utf8")
    + "\nglobalThis.__testPollOnce = pollOnce;";
  runInNewContext(source, {
    browser,
    URL,
    setTimeout: () => 1,
    clearTimeout: () => {},
    queueMicrotask,
    console
  });
  return {
    pollOnce: () => runInNewContext("__testPollOnce()", { __testPollOnce: globalThis.__unused }),
    runPoll: async () => {
      // The script's lexical function is exposed through a small VM bridge below.
      return await pollOnceBridge();
    },
    getRequests: () => nativeRequests,
    getAcks: () => acknowledgements,
    getRuntimeListener: () => runtimeListener,
    context: null
  };
}

function createHarness(options = {}) {
  let runtimeListener;
  const nativeRequests = [];
  const acknowledgements = [];
  const portListeners = new Set();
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
      if (message.command === "lease_next") response = { ok: true, event };
      if (message.command === "ack" || message.command === "nack") acknowledgements.push(message);
      queueMicrotask(() => [...portListeners].forEach(listener => listener(response)));
    }
  };
  const browser = {
    storage: {
      local: {
        get: async defaults => defaults.enabled !== undefined
          ? { enabled: options.enabled !== false }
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
      query: async () => options.tab === null ? [] : [options.tab || { id: 7, url: "https://chatgpt.com/c/test-conversation" }],
      sendMessage: async () => options.deliveryResponse || { sent: true, receipt: "chat_message_observed" }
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
  return { context, nativeRequests, acknowledgements, getRuntimeListener: () => runtimeListener };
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
