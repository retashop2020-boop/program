const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");

function loadContentScript({ composerIdle = false, assistantResponse = true, acceptSubmit = true, execCommandResult = true, sendButtonDelayMs = 0, editorTextDelayMs = 0, textChangeBeforeSend = null, editorRect = { width: 400, height: 40 }, editorStyle = { display: "block", visibility: "visible", opacity: "1" }, extraComposers = [] } = {}) {
  let listener;
  let mutationCallback;
  let now = 0;
  const runtimeMessages = [];
  const formEvents = [];
  const formListeners = new Set();
  const form = {
    addEventListener(type, callback) {
      if (type === "submit") formListeners.add(callback);
    },
    dispatchEvent(event) {
      formEvents.push(event.type);
      for (const callback of formListeners) callback(event);
      return !event.defaultPrevented;
    }
  };
  const userMessages = [];
  let sendEnabledAt = null;
  let sendClickedAt = null;
  const assistantMessages = [];
  const inputListeners = new Set();
  const editor = {
    isConnected: true,
    isContentEditable: true,
    innerText: "",
    textContent: "",
    contains: node => node === editor,
    getBoundingClientRect: () => editorRect,
    getClientRects: () => editorStyle.display === "none" ? [] : [{}],
    computedStyle: editorStyle,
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
    type: "submit",
    disabled: true,
    getAttribute: name => name === "aria-label" ? "Send" : null,
    click() {
      sendClickedAt = Date.now();
      formEvents.push("click");
      const event = {
        type: "submit",
        defaultPrevented: false,
        preventDefault() { this.defaultPrevented = true; }
      };
      form.dispatchEvent(event);
    }
  };
  // Model the application submit handler separately from the button click.
  // A click alone must not create a user-message receipt.
  if (acceptSubmit) form.addEventListener("submit", event => {
    event.preventDefault();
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
  });
  const selection = {
    anchorNode: { outsideEditor: true },
    isCollapsed: true,
    rangeCount: 1,
    removeAllRanges() {
      this.anchorNode = null;
      this.rangeCount = 0;
    },
    addRange(range) {
      this.anchorNode = range.node;
      this.isCollapsed = range.collapsed;
      this.rangeCount = 1;
    }
  };
  const composer = {
    computedStyle: { display: "block", visibility: "visible", opacity: "1" },
    querySelectorAll(selector) {
      if (selector === '[contenteditable="true"]') return [editor];
      if (selector === "button") return [voiceButton, sendButton];
      return [];
    },
    querySelector(selector) {
      return selector === 'button[aria-label="Send"]' ? sendButton : null;
    }
  };
  editor.parentElement = composer;
  const additionalComposerNodes = extraComposers.map(config => {
    const candidateEditor = {
      isConnected: true,
      isContentEditable: true,
      innerText: "",
      textContent: "",
      getBoundingClientRect: () => ({ width: config.width ?? 400, height: config.height ?? 40 }),
      getClientRects: () => config.display === "none" ? [] : [{}],
      computedStyle: {
        display: config.display ?? "block",
        visibility: config.visibility ?? "visible",
        opacity: String(config.opacity ?? 1)
      }
    };
    const candidateComposer = {
      computedStyle: {
        display: config.composerDisplay ?? "block",
        visibility: config.composerVisibility ?? "visible",
        opacity: String(config.composerOpacity ?? 1)
      },
      querySelectorAll: selector => selector === '[contenteditable="true"]' ? [candidateEditor] : []
    };
    candidateEditor.parentElement = candidateComposer;
    return candidateComposer;
  });
  const composers = [composer, ...additionalComposerNodes];
  const document = {
    activeElement: null,
    documentElement: {},
    querySelectorAll(selector) {
      if (selector === "[data-chatgpt-composer]") return composers;
      if (selector === '[data-message-author-role="user"]') return userMessages;
      if (selector === '[data-message-author-role="assistant"]') return assistantMessages;
      if (selector === "[data-message-author-role]") return [...userMessages, ...assistantMessages];
      return [];
    },
    querySelector(selector) {
      return selector === 'button[aria-label="Stop generating"]' ? null : null;
    },
    getSelection: () => selection,
    createRange: () => ({
      node: null,
      collapsed: false,
      selectNodeContents(node) { this.node = node; },
      collapse() { this.collapsed = true; }
    }),
    hasFocus: () => true,
    execCommand(command, _showUI, text) {
      if (command !== "insertText" || !execCommandResult || selection.anchorNode !== editor) return false;
      const applyEditorText = () => {
        editor.innerText = text;
        editor.textContent = text;
      };
      if (editorTextDelayMs > 0) setTimeout(applyEditorText, editorTextDelayMs);
      else applyEditorText();
      for (const callback of inputListeners) callback();
      if (textChangeBeforeSend !== null) {
        setTimeout(() => {
          editor.innerText = textChangeBeforeSend;
          editor.textContent = textChangeBeforeSend;
        }, 5);
      }
      const enableSend = () => {
        sendButton.disabled = false;
        sendEnabledAt = Date.now();
      };
      if (sendButtonDelayMs > 0) setTimeout(enableSend, sendButtonDelayMs);
      else enableSend();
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
      browser, document, getComputedStyle: element => element.computedStyle || { display: "block", visibility: "visible", opacity: "1" }, location: { pathname: "/c/test-conversation" },
      navigator: { userActivation: { isActive: false, hasBeenActive: true } },
      MutationObserver, Date: FastDate,
      setTimeout: (callback, delay = 0) => setTimeout(callback, Math.min(delay, 25)), console
    }
  );
  return {
    deliver: message => listener(message),
    userMessages,
    formEvents,
    runtimeMessages,
    get sendEnabledAt() { return sendEnabledAt; },
    get sendClickedAt() { return sendClickedAt; },
    selection,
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

test("transport-only triggers include request identity, digest, origin, and binding state", async () => {
  const firstHarness = loadContentScript({ composerIdle: true });
  const firstPacket = {
    schema_version: 1,
    transport_only: true,
    request_status: "expired",
    request_id: "a".repeat(32),
    payload_hash: "b".repeat(64),
    expires_at: 12345,
    origin: { chat_id: "-1004416890064", message_id: "284" },
    telegram: { chat_id: "-1004416890064", header_message_id: "285", final_prompt_message_id: "287", bindings_pending: false }
  };
  const first = await firstHarness.deliver({
    ...triggerMessage(),
    payload: { ...triggerMessage().payload, approval_packet: firstPacket }
  });
  assert.equal(first.sent, true);
  const firstText = firstHarness.userMessages[0].innerText;
  assert.equal(firstText.includes("[ILAN_TRANSPORT_PACKET v1]"), true);
  assert.match(firstText, new RegExp(firstPacket.request_id));
  assert.match(firstText, new RegExp(firstPacket.payload_hash));
  assert.match(firstText, /"message_id": "284"/);
  assert.match(firstText, /"final_prompt_message_id": "287"/);
  assert.match(firstText, /Do not emit an ILAN_APPROVAL_DECISION marker/);
  assert.equal(firstText.includes("[ILAN_APPROVAL_PACKET v1]"), false);

  const secondHarness = loadContentScript({ composerIdle: true });
  const secondPacket = { ...firstPacket, request_id: "c".repeat(32), payload_hash: "d".repeat(64) };
  await secondHarness.deliver({
    ...triggerMessage(),
    payload: { ...triggerMessage().payload, approval_packet: secondPacket }
  });
  const secondText = secondHarness.userMessages[0].innerText;
  assert.notEqual(firstText, secondText);
  assert.match(secondText, new RegExp(secondPacket.request_id));
  assert.match(secondText, new RegExp(secondPacket.payload_hash));
  assert.equal(firstHarness.runtimeMessages.some(message =>
    message.type === "queue-chatgpt-approval-decision"
  ), false);
});

test("delivery returns a bounded error if the ChatGPT composer never becomes idle", async () => {
  const harness = loadContentScript();
  const result = await harness.deliver(triggerMessage());
  assert.deepEqual(
    { sent: result.sent, reason: result.reason },
    { sent: false, reason: "generation-wait-timeout" }
  );
});

test("delivery inserts, submits the form, and observes the exact trigger", async () => {
  const harness = loadContentScript({ composerIdle: true });
  const result = await harness.deliver(triggerMessage());
  assert.deepEqual(
    { sent: result.sent, receipt: result.receipt },
    { sent: true, receipt: "chatgpt_message_observed" }
  );
  assert.deepEqual(harness.formEvents, ["click", "submit"]);
});

test("delivery waits for editor text to become observable after input", async () => {
  const harness = loadContentScript({ composerIdle: true, editorTextDelayMs: 80 });
  const startedAt = Date.now();
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, true);
  assert.equal(result.receipt, "chatgpt_message_observed");
  assert.ok(harness.sendClickedAt - startedAt >= 70);
  assert.deepEqual(harness.formEvents, ["click", "submit"]);
});

test("delivery refuses to click Send if the composer text changes beforehand", async () => {
  const harness = loadContentScript({
    composerIdle: true,
    textChangeBeforeSend: "Unexpected text replaced the trigger"
  });
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, false);
  assert.equal(result.reason, "composer-text-changed-before-send");
  assert.equal(harness.sendClickedAt, null);
  assert.deepEqual(harness.formEvents, []);
  assert.equal(harness.userMessages.length, 0);
});

test("delivery waits for Send to become enabled after a 600ms UI delay", async () => {
  const harness = loadContentScript({ composerIdle: true, sendButtonDelayMs: 600 });
  const startedAt = Date.now();
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, true);
  assert.equal(result.receipt, "chatgpt_message_observed");
  assert.ok(harness.sendEnabledAt - startedAt >= 550);
  assert.ok(harness.sendClickedAt >= harness.sendEnabledAt);
  assert.deepEqual(harness.formEvents, ["click", "submit"]);
});

test("a Send click without an accepted submit cannot produce a message receipt", async () => {
  const harness = loadContentScript({ composerIdle: true, acceptSubmit: false });
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, false);
  assert.equal(result.reason, "chat-message-receipt-timeout");
  assert.deepEqual(harness.formEvents, ["click", "submit"]);
  assert.equal(harness.userMessages.length, 0);
});


test("delivery receipt does not wait for an assistant response", async () => {
  const harness = loadContentScript({ composerIdle: true, assistantResponse: false });
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, true);
  assert.equal(result.receipt, "chatgpt_message_observed");
  assert.equal(harness.userMessages.length, 1);
});

test("retry waits for the response without inserting a duplicate trigger", async () => {
  const harness = loadContentScript({ composerIdle: true, assistantResponse: false });
  const first = await harness.deliver(triggerMessage());
  const second = await harness.deliver(triggerMessage());
  assert.equal(first.sent, true);
  assert.equal(second.sent, true);
  assert.equal(second.receipt, "chatgpt_message_observed");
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
  assert.equal(first.sent, true);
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
  assert.equal(retry.receipt, "chatgpt_message_observed");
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
  assert.equal(first.sent, true);
  assert.equal(first.receipt, "chatgpt_message_observed");
  assert.equal(harness.userMessages.length, 1);
  harness.addAssistantResponse(
    "[ILAN_APPROVAL_DECISION v1] request_id=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa payload_hash=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb decision=approved"
  );
  assert.equal(harness.runtimeMessages.filter(item =>
    item.type === "queue-chatgpt-approval-decision"
  ).length, 0);
});

test("delivery establishes a collapsed caret inside the Composer before insertText", async () => {
  const harness = loadContentScript({ composerIdle: true });
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, true);
  assert.equal(harness.selection.anchorNode !== null, true);
  assert.equal(harness.selection.isCollapsed, true);
});

test("insertText rejection reports focus, selection, activation, and insertion diagnostics", async () => {
  const harness = loadContentScript({ composerIdle: true, execCommandResult: false });
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, false);
  assert.match(result.reason, /insert-command-rejected:focus=1;selection=inside;activation=inactive;pageFocus=1;editable=1;input=0;textMatch=0;textLength=0/);
});


test("composer selection rejects zero-sized and subpixel editor layers", async () => {
  for (const rect of [{ width: 0, height: 40 }, { width: 0.5, height: 40 }, { width: 400, height: 0.5 }]) {
    const harness = loadContentScript({ composerIdle: true, editorRect: rect });
    const result = await harness.deliver(triggerMessage());
    assert.equal(result.sent, false);
    assert.equal(result.reason, "conversation-or-composer-not-ready:no-usable-composer");
  }
});

test("composer selection rejects hidden and transparent editor layers", async () => {
  for (const style of [
    { display: "none", visibility: "visible", opacity: "1" },
    { display: "block", visibility: "hidden", opacity: "1" },
    { display: "block", visibility: "visible", opacity: "0" }
  ]) {
    const harness = loadContentScript({ composerIdle: true, editorStyle: style });
    const result = await harness.deliver(triggerMessage());
    assert.equal(result.sent, false);
    assert.equal(result.reason, "conversation-or-composer-not-ready:no-usable-composer");
  }
});

test("composer selection rejects ambiguous multiple visible editor layers", async () => {
  const harness = loadContentScript({
    composerIdle: true,
    extraComposers: [{ width: 400, height: 40 }]
  });
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, false);
  assert.equal(result.reason, "conversation-or-composer-not-ready:ambiguous-composer-candidates");
});

test("composer selection ignores a tiny duplicate and selects the sole usable editor", async () => {
  const harness = loadContentScript({
    composerIdle: true,
    extraComposers: [{ width: 0.5, height: 0.5 }]
  });
  const result = await harness.deliver(triggerMessage());
  assert.equal(result.sent, true);
  assert.equal(result.receipt, "chatgpt_message_observed");
});
