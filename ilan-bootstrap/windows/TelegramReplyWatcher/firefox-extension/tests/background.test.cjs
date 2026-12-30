const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");

function createHarness(options = {}) {
  let runtimeListener;
  const nativeRequests = [];
  const acknowledgements = [];
  const deliveredPayloads = [];
  const statusUpdates = [];
  const portListeners = new Set();
  let enabled = options.enabled !== false;
  let tabQueryCount = 0;
  let deliveryCalls = 0;
  const event = options.event || {
    id: 41,
    lease_token: "lease-41",
    payload: options.eventPayload || { chat_id: "-1004416890064", message_id: "message-41" }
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
      if (message.command === "approval_request_status") {
        const packet = event.payload?.approval_packet || options.packetResponse?.packet;
        response = options.approvalStatus || (packet ? {
          ok: true,
          request_id: packet.request_id,
          payload_hash: packet.payload_hash,
          status: packet.request_status || "pending",
          expires_at: packet.expires_at || 9999999999,
          delivery_expires_at: packet.delivery_expires_at
        } : { ok: false });
      }
      if (message.command === "ack" && options.ackResponse) response = options.ackResponse;
      if (message.command === "ack_approval_not_pending") {
        response = options.terminalAckResponse || { ok: true };
      }
      if (message.command === "lease_next") {
        response = { ok: true, event };
        if (options.afterLease) options.afterLease({ setEnabled: value => { enabled = value; } });
      }
      if (message.command === "approval_packet_for_event") {
        response = options.packetResponse || { ok: true, pending: false, packet: { request_id: "a".repeat(32) } };
      }
      if (["ack", "nack", "ack_approval_not_pending"].includes(message.command)) {
        acknowledgements.push(message);
      }
      queueMicrotask(() => [...portListeners].forEach(listener => listener(response)));
    }
  };
  const browser = {
    storage: {
      local: {
        get: async defaults => defaults.enabled !== undefined
          ? { enabled }
          : { bridgeEnabled: false },
        set: async values => { if (typeof values.enabled === "boolean") enabled = values.enabled; }
      },
      onChanged: { addListener() {} }
    },
    runtime: {
      connectNative: () => port,
      sendMessage: async message => { if (message.type === "watcher-status") statusUpdates.push(message); },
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
      sendMessage: async (_tabId, message) => {
        if (options.dispatchError) throw new Error("simulated content dispatch failure");
        deliveryCalls += 1;
        deliveredPayloads.push(message.payload);
        if (options.deliveryPromise) return options.deliveryPromise;
        return options.deliveryResponse || { sent: true, receipt: "chatgpt_message_observed" };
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
    context, nativeRequests, acknowledgements, deliveredPayloads, statusUpdates,
    get deliveryCalls() { return deliveryCalls; },
    getRuntimeListener: () => runtimeListener
  };
}

test("Trigger delivery toggle is reflected by the queried status, including disabled", async () => {
  const harness = createHarness({ enabled: false });
  const listener = harness.getRuntimeListener();

  const disabled = await listener({ type: "get-watcher-status" });
  assert.equal(disabled.enabled, false);
  assert.equal(disabled.lastDelivery, "disabled");
  assert.equal(disabled.lastDeliveryStage, "idle");

  await listener({ type: "set-watcher-enabled", enabled: true });
  const enabled = await listener({ type: "get-watcher-status" });
  assert.equal(enabled.enabled, true);
  assert.equal(enabled.lastDelivery, "enabled");

  await listener({ type: "set-watcher-enabled", enabled: false });
  const disabledAgain = await listener({ type: "get-watcher-status" });
  assert.equal(disabledAgain.enabled, false);
  assert.equal(disabledAgain.lastDelivery, "disabled");
  assert.equal(disabledAgain.lastDeliveryStage, "idle");
});

test("Background ACKs a leased event when the ChatGPT user message is observed", async () => {
  const harness = createHarness();
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 1);
  assert.equal(harness.acknowledgements[0].command, "ack");
  assert.equal(harness.acknowledgements[0].outcome, "chatgpt_message_observed");
  assert.equal(harness.acknowledgements[0].lease_token, "lease-41");
});


test("Background does not report delivery confirmed when Native Host rejects the ACK", async () => {
  const harness = createHarness({ ackResponse: { ok: false } });
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 1);
  assert.equal(harness.acknowledgements[0].command, "ack");
  assert.equal(harness.statusUpdates.at(-1).lastDelivery, "ack-rejected");
});

test("Background keeps the lease when Content Script does not return a valid receipt", async () => {
  const harness = createHarness({ deliveryResponse: { sent: false, reason: "generation-wait-timeout" } });
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 0);
});

test("Background reports the failing delivery stage when content dispatch throws", async () => {
  const harness = createHarness({ dispatchError: true });
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 0);
  assert.equal(harness.statusUpdates.at(-1).lastDelivery, "delivery-error:content-script-dispatch");
  assert.equal(harness.statusUpdates.at(-1).lastDeliveryStage, "content-script-dispatch");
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


test("Background does not ACK or dispatch an approval event when its bound packet is unavailable", async () => {
  const harness = createHarness({
    eventPayload: {
      chat_id: "-1004416890064",
      message_id: "header-900",
      original_message_id: "origin-899",
      approval_candidate: true
    },
    packetResponse: { ok: false, pending: false, packet: null }
  });
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 0);
  assert.equal(harness.deliveryCalls, 0);
  assert.equal(harness.nativeRequests.some(request =>
    request.command === "ack" && request.outcome === "packet_unavailable"
  ), false);
  const lookup = harness.nativeRequests.find(request => request.command === "approval_packet_for_event");
  assert.deepEqual(
    [lookup.chat_id, lookup.original_message_id, lookup.message_id],
    ["-1004416890064", "origin-899", "header-900"]
  );
});

test("Background NACKs an approval event while its final prompt binding is still pending", async () => {
  const harness = createHarness({
    eventPayload: {
      chat_id: "-1004416890064",
      message_id: "header-900",
      original_message_id: "origin-899",
      approval_candidate: true
    },
    packetResponse: { ok: false, pending: true, packet: null }
  });
  await harness.context.__test.pollOnce();
  assert.equal(harness.acknowledgements.length, 1);
  assert.equal(harness.acknowledgements[0].command, "nack");
  assert.equal(harness.deliveryCalls, 0);
});

test("Background dispatches the complete packet only after exact origin and header lookup succeeds", async () => {
  const packet = {
    request_id: "a".repeat(32),
    payload_hash: "b".repeat(64),
    origin: { chat_id: "-1004416890064", message_id: "origin-899" },
    telegram: { header_message_id: "header-900", final_prompt_message_id: "prompt-902" }
  };
  const harness = createHarness({
    eventPayload: {
      chat_id: "-1004416890064",
      message_id: "header-900",
      original_message_id: "origin-899",
      approval_candidate: true
    },
    packetResponse: { ok: true, pending: false, packet }
  });
  await harness.context.__test.pollOnce();
  assert.equal(harness.deliveryCalls, 1);
  assert.deepEqual(
    JSON.parse(JSON.stringify(harness.deliveredPayloads[0].approval_packet)),
    { ...packet, request_status: "pending", expires_at: 9999999999 }
  );
  assert.equal(harness.acknowledgements[0].outcome, "chatgpt_message_observed");
});



test("Background delivers an atomically queued approval packet without waiting for Telegram prompt lookup", async () => {
  const packet = {
    request_id: "a".repeat(32),
    payload_hash: "b".repeat(64),
    request_status: "pending",
    origin: { chat_id: "-1004416890064", message_id: "origin-899" },
    telegram: { bindings_pending: true, header_message_id: null, final_prompt_message_id: null }
  };
  const harness = createHarness({
    eventPayload: {
      chat_id: "-1004416890064",
      message_id: "origin-899",
      original_message_id: "origin-899",
      approval_candidate: true,
      approval_packet: packet
    }
  });
  await harness.context.__test.pollOnce();
  assert.equal(harness.deliveryCalls, 1);
  assert.deepEqual(
    JSON.parse(JSON.stringify(harness.deliveredPayloads[0].approval_packet)),
    { ...packet, request_status: "pending", expires_at: 9999999999 }
  );
  assert.equal(harness.nativeRequests.some(request =>
    request.command === "approval_packet_for_event"
  ), false);
  assert.equal(harness.acknowledgements[0].outcome, "chatgpt_message_observed");
});


test("Background refreshes a stale embedded approval packet to its live expired status", async () => {
  const packet = {
    request_id: "a".repeat(32),
    payload_hash: "b".repeat(64),
    request_status: "pending",
    transport_only: false
  };
  const harness = createHarness({
    eventPayload: {
      chat_id: "-1004416890064",
      message_id: "origin-900",
      original_message_id: "origin-900",
      approval_candidate: true,
      approval_packet: packet
    },
    approvalStatus: {
      ok: true,
      request_id: packet.request_id,
      payload_hash: packet.payload_hash,
      status: "expired",
      expires_at: 1797623979.2020245
    }
  });
  await harness.context.__test.pollOnce();
  assert.equal(harness.deliveryCalls, 0);
  assert.equal(harness.deliveredPayloads.length, 0);
  assert.equal(harness.acknowledgements.length, 1);
  assert.equal(harness.acknowledgements[0].command, "ack_approval_not_pending");
  assert.equal(harness.acknowledgements[0].request_id, packet.request_id);
  assert.equal(harness.acknowledgements[0].payload_hash, packet.payload_hash);
  assert.equal(
    harness.statusUpdates.at(-1).lastDelivery,
    "approval-not-pending-not-dispatched"
  );
});

test("Background keeps an approval event leased when its live status cannot be verified", async () => {
  const packet = {
    request_id: "a".repeat(32),
    payload_hash: "b".repeat(64),
    request_status: "pending"
  };
  const harness = createHarness({
    eventPayload: {
      chat_id: "-1004416890064",
      message_id: "origin-901",
      original_message_id: "origin-901",
      approval_candidate: true,
      approval_packet: packet
    },
    approvalStatus: { ok: false }
  });
  await harness.context.__test.pollOnce();
  assert.equal(harness.deliveryCalls, 0);
  assert.equal(harness.acknowledgements.length, 0);
  assert.equal(harness.statusUpdates.at(-1).lastDelivery, "approval-status-unavailable");
  assert.equal(harness.statusUpdates.at(-1).lastDeliveryStage, "approval-status-lookup");
});

test("Background dispatches transport-only packets after the approval decision TTL", async () => {
  const packet = {
    request_id: "f".repeat(32),
    payload_hash: "a".repeat(64),
    request_status: "pending",
    transport_only: true,
    expires_at: 1,
    delivery_expires_at: 9999999999
  };
  const harness = createHarness({
    eventPayload: {
      chat_id: "-1004416890064",
      message_id: "origin-transport-expired",
      original_message_id: "origin-transport-expired",
      approval_candidate: true,
      approval_packet: packet
    },
    approvalStatus: {
      ok: true,
      request_id: packet.request_id,
      payload_hash: packet.payload_hash,
      status: "pending",
      expires_at: 1,
      delivery_expires_at: 9999999999
    }
  });
  await harness.context.__test.pollOnce();
  assert.equal(harness.deliveryCalls, 1);
  assert.equal(harness.acknowledgements[0].command, "ack");
  assert.equal(harness.acknowledgements[0].outcome, "chatgpt_message_observed");
});

test("Background persists delivery-stage outcomes without affecting successful delivery", async () => {
  const harness = createHarness();
  await harness.context.__test.pollOnce();
  const stageCalls = harness.nativeRequests.filter(request =>
    request.command === "record_delivery_stage"
  );
  assert.ok(stageCalls.some(request => request.stage === "lease" && request.outcome === "succeeded"));
  assert.ok(stageCalls.some(request => request.stage === "content-script-dispatch" && request.outcome === "started"));
  assert.ok(stageCalls.some(request => request.stage === "queue-ack" && request.outcome === "succeeded"));
});


test("Background NACKs an event when Trigger is disabled while Content Script is still responding", async () => {
  let resolveDelivery;
  const deliveryPromise = new Promise(resolve => { resolveDelivery = resolve; });
  const harness = createHarness({ deliveryPromise });
  const poll = harness.context.__test.pollOnce();

  for (let attempt = 0; attempt < 100 && harness.deliveryCalls === 0; attempt += 1) {
    await Promise.resolve();
  }
  assert.equal(harness.deliveryCalls, 1, "Content Script dispatch should be pending");

  await harness.getRuntimeListener()({ type: "set-watcher-enabled", enabled: false });
  resolveDelivery({ sent: false, reason: "chat-message-receipt-timeout" });
  await poll;

  assert.equal(harness.acknowledgements.length, 1);
  assert.equal(harness.acknowledgements[0].command, "nack");
  assert.equal(harness.acknowledgements[0].id, 41);
  assert.equal(harness.acknowledgements[0].lease_token, "lease-41");
  assert.equal(
    harness.statusUpdates.at(-1).lastDelivery,
    "disabled-event-returned-to-pending"
  );
});

test("Background ACKs an observed ChatGPT message even if Trigger is disabled before Content Script responds", async () => {
  let resolveDelivery;
  const deliveryPromise = new Promise(resolve => { resolveDelivery = resolve; });
  const harness = createHarness({ deliveryPromise });
  const poll = harness.context.__test.pollOnce();

  for (let attempt = 0; attempt < 100 && harness.deliveryCalls === 0; attempt += 1) {
    await Promise.resolve();
  }
  assert.equal(harness.deliveryCalls, 1, "Content Script dispatch should be pending");

  await harness.getRuntimeListener()({ type: "set-watcher-enabled", enabled: false });
  resolveDelivery({ sent: true, receipt: "chatgpt_message_observed" });
  await poll;

  assert.equal(harness.acknowledgements.length, 1);
  assert.equal(harness.acknowledgements[0].command, "ack");
  assert.equal(harness.acknowledgements[0].outcome, "chatgpt_message_observed");
});
