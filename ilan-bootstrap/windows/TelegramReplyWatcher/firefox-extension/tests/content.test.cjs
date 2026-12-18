const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");

function loadContentScript({ composerIdle = false, assistantResponse = true } = {}) {
  let listener;
  let mutationCallback;
  let now = 0;
  const runtimeMessages = [];
  const userMessages = [];
  const assistantMessages = [];
  const inputListeners = new Set();
  const editor = {
    isConnected: true,
    innerText: "",
    textContent: "",
    getBoundingClientRect: () => ({ width: 400, height: 40 }),
    getClientRects: () => [{}],
    focus() {
      document.activeElement = editor;
    },
    addEventListener(type, callback) {
      if (type === "input") inputListeners.add(callback);
    },
    removeEventListener(type, callback) {
      if (type === "input") inputListeners.delete(callback);
    }
  };
  const voiceButton = {
    disabled: !composerIdle,
    getAttribute: name => name === "aria-label" ? "Start Voice" : null
  };
  const sendButton = {
    disabled: true,
    getAttribute: name => name === "aria-label" ? "Send" : null,
    click() {
      userMessages.push({
        innerText: editor.innerText,
        textContent: editor.textContent,
        getAttribute: name => name === "data-message-author-role" ? "user" : null
      });
      if (assistantResponse) {
        assistantMessages.push({
          innerText: "Response received",
          textContent: "Response received",
          getAttribute: name => name === "data-message-author-role" ? "assistant" : null
        });
      }
      editor.innerText = "";
      editor.textContent = "";
      sendButton.disabled = true;
    }
  };
  const composer = {
    querySelectorAll(selector) {
      if (selector === '[contenteditable="true"]') return [editor];
      if (selector === "button") return [voiceButton, sendButton];
      return [];
    },
    querySelector(selector) {
      return selector === 'button[aria-label="Send"]' ? sendButton : null;
    }
  };
  const document = {
    activeElement: null,
    documentElement: {},
    querySelectorAll(selector) {
      if (selector === "[data-chatgpt-composer]") return [composer];
      if (selector === '[data-message-author-role="user"]') return userMessages;
      if (selector === '[data-message-author-role="assistant"]') return assistantMessages;
      if (selector === "[data-message-author-role]") return [...userMessages, ...assistantMessages];
      return [];
    },
    querySelector(selector) {
      return selector === 'button[aria-label="Stop generating"]' ? null : null;
    },
    execCommand(command, _showUI, text) {
      if (command !== "insertText") return false;
      editor.innerText = text;
      editor.textContent = text;
      for (const callback of inputListeners) callback();
      sendButton.disabled = false;
      return true;
    }
  };
  class FastDate extends Date {
    static now() {
      now += 1000;
      return now;
    }
  }
  class MutationObserver {
    constructor(callback) {
      mutationCallback = callback;
    }
    observe() {}
  }
  const browser = {
    storage: { local: { get: async () => ({ enabled: true }) } },
    runtime: {
      onMessage: { addListener: fn => { listener = fn; } },
      sendMessage: async message => { runtimeMessages.push(message); }
    }
  };
  runInNewContext(
    readFileSync(join(__dirname, "..", "content.js"), "utf8"),
    {
      browser, document, location: { pathname: "/c/test-conversation" },
      MutationObserver, Date: FastDate, setTimeout: (callback) => setTimeout(callback, 0), console
    }
  );
  return {
    deliver: message => listener(message),
    userMessages,
    runtimeMessages,
    addAssistantResponse(text) {
      assistantMessages.push({
        innerText: text,
        textContent: text,
        getAttribute: name => name === "data-message-author-role" ? "assistant" : null
      });
      if (mutationCallback) mutationCallback();
    }
  };
}

function triggerMessage() {
  return {
    type: "deliver-trigger",
    payload: {
      chat_id: "-1004416890064",
      message_id: "test-message",
      original_message_id: "test-origin",
      sender_id: "test-sender"
    }
  };
}

test("delivery returns a bounded error if the ChatGPT composer never becomes idle", async () => {
  const harness = loadContentScript();
  const result = await harness.deliver(triggerMessage());
  assert.deepEqual(
    { sent: result.sent, reason: result.reason },
    { sent: false, reason: "generation-wait-timeout" }
  );
});

test("delivery inserts, sends, and observes the exact trigger in the conversation", async () => {
  const harness = loadContentScript({ composerIdle: true });
  const result = await harness.deliver(triggerMessage());
  assert.deepEqual(
    { sent: result.sent, receipt: result.receipt },
    { sent: true, receipt: "assistant_response_observed" }
  );
});


test("delivery keeps the event unacknowledged when ChatGPT has not answered", async () => {
  const harness = loadContentScript({ composerIdle: true, assistantResponse: false });
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, false);
  assert.equal(result.reason, "assistant-response-pending");
  assert.equal(harness.userMessages.length, 1);
});

test("retry waits for the response without inserting a duplicate trigger", async () => {
  const harness = loadContentScript({ composerIdle: true, assistantResponse: false });
  const first = await harness.deliver(triggerMessage());
  const second = await harness.deliver(triggerMessage());
  assert.equal(first.sent, false);
  assert.equal(second.sent, false);
  assert.equal(harness.userMessages.length, 1);
});



test("retry observes a late approval marker without inserting another trigger", async () => {
  const harness = loadContentScript({ composerIdle: true, assistantResponse: false });
  const first = await harness.deliver({
    ...triggerMessage(),
    payload: {
      ...triggerMessage().payload,
      approval_packet: { transport_only: false, request_status: "pending" }
    }
  });
  assert.equal(first.sent, false);
  harness.addAssistantResponse(
    "[ILAN_APPROVAL_DECISION v1] request_id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa payload_hash=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb decision=approved"
  );
  const retry = await harness.deliver({
    ...triggerMessage(),
    payload: {
      ...triggerMessage().payload,
      approval_packet: { transport_only: false, request_status: "pending" }
    }
  });
  assert.equal(retry.sent, true);
  assert.equal(retry.receipt, "assistant_response_observed");
  assert.equal(harness.userMessages.length, 1);
  assert.equal(harness.runtimeMessages.filter(message =>
    message.type === "queue-chatgpt-approval-decision"
  ).length, 1);
});


test("expired approval packets cannot produce a ChatGPT approval decision", async () => {
  const harness = loadContentScript({ composerIdle: true, assistantResponse: false });
  const message = {
    ...triggerMessage(),
    payload: {
      ...triggerMessage().payload,
      approval_packet: {
        transport_only: false,
        request_status: "expired",
        request_id: "a".repeat(32),
        payload_hash: "b".repeat(64)
      }
    }
  };
  const first = await harness.deliver(message);
  assert.equal(first.sent, false);
  harness.addAssistantResponse(
    "[ILAN_APPROVAL_DECISION v1] request_id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa payload_hash=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb decision=approved"
  );
  assert.equal(harness.runtimeMessages.filter(item =>
    item.type === "queue-chatgpt-approval-decision"
  ).length, 0);
});
