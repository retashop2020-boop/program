const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { runInNewContext } = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");

function loadContentScript() {
  let listener;
  let now = 0;
  const editor = {
    isConnected: true,
    getBoundingClientRect: () => ({ width: 400, height: 40 }),
    getClientRects: () => [{}]
  };
  const composer = {
    querySelectorAll: selector => selector === '[contenteditable="true"]' ? [editor] : []
  };
  const document = {
    documentElement: { },
    querySelectorAll: selector => selector === "[data-chatgpt-composer]" ? [composer] : [],
  };
  class FastDate extends Date {
    static now() {
      now += 1000;
      return now;
    }
  }
  class MutationObserver {
    observe() {}
  }
  const browser = {
    storage: { local: { get: async () => ({ enabled: true }) } },
    runtime: { onMessage: { addListener: fn => { listener = fn; } } }
  };
  runInNewContext(
    readFileSync(join(__dirname, "..", "content.js"), "utf8"),
    {
      browser, document, location: { pathname: "/c/test-conversation" },
      MutationObserver, Date: FastDate,
      setTimeout: callback => { callback(); return 0; },
      console
    }
  );
  return message => listener(message);
}

test("delivery returns a bounded error if the ChatGPT composer never becomes idle", async () => {
  const deliver = loadContentScript();
  const result = await deliver({
    type: "deliver-trigger",
    payload: {
      chat_id: "-1004416890064",
      message_id: "test-message",
      original_message_id: "test-origin",
      sender_id: "test-sender"
    }
  });
  assert.deepEqual(
    { sent: result.sent, reason: result.reason },
    { sent: false, reason: "generation-wait-timeout" }
  );
});
