const test = require("node:test");
const assert = require("node:assert/strict");
const { firefox } = require("playwright");
const fs = require("node:fs");
const path = require("node:path");

async function withFirefox(run, acceptSubmit = true) {
  const browser = await firefox.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.setContent(`
      <!doctype html><html data-accept-submit="${acceptSubmit}"><body>
      <form id="composer">
        <div id="editor" contenteditable="true">controlled Firefox test message</div>
        <button id="send" type="submit" aria-label="Send">Send</button>
      </form>
      <main id="messages"></main>
      <script>
        window.events = [];
        const form = document.querySelector("#composer");
        const editor = document.querySelector("#editor");
        const messages = document.querySelector("#messages");
        const acceptSubmit = document.documentElement.dataset.acceptSubmit !== "false";
        document.querySelector("#send").addEventListener("click", event => {
          window.events.push({ type: "click", trusted: event.isTrusted });
        });
        form.addEventListener("submit", event => {
          window.events.push({ type: "submit", trusted: event.isTrusted });
          event.preventDefault();
          if (!acceptSubmit) return;
          const message = document.createElement("article");
          message.dataset.messageAuthorRole = "user";
          message.textContent = editor.textContent.trim();
          messages.append(message);
          editor.textContent = "";
        });
      </script>
      </body></html>
    `);
    await run(page);
  } finally {
    await browser.close();
  }
}

test("Firefox trusted Send click submits the form and produces an observable message receipt", async () => {
  await withFirefox(async page => {
    await page.getByRole("button", { name: "Send" }).click();
    await page.locator('[data-message-author-role="user"]').waitFor();
    const result = await page.evaluate(() => ({
      events: window.events,
      message: document.querySelector('[data-message-author-role="user"]')?.textContent,
      composerText: document.querySelector("#editor").textContent
    }));
    assert.deepEqual(result.events.map(event => event.type), ["click", "submit"]);
    assert.equal(result.events.every(event => event.trusted), true);
    assert.equal(result.message, "controlled Firefox test message");
    assert.equal(result.composerText, "");
  });
});

test("Firefox Submit without an accepted message cannot produce a receipt", async () => {
  await withFirefox(async page => {
    await page.getByRole("button", { name: "Send" }).click();
    const result = await page.evaluate(() => ({
      events: window.events,
      receiptCount: document.querySelectorAll('[data-message-author-role="user"]').length
    }));
    assert.deepEqual(result.events.map(event => event.type), ["click", "submit"]);
    assert.equal(result.events.every(event => event.trusted), true);
    assert.equal(result.receiptCount, 0);
  }, false);
});


async function withExtensionFixture(run) {
  const browser = await firefox.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.route("https://chatgpt.com/**", route => route.fulfill({
      status: 200,
      contentType: "text/html",
      body: "<!doctype html><html><body></body></html>"
    }));
    await page.goto("https://chatgpt.com/c/extension-fixture");
    await page.setContent(`
      <!doctype html><html><head><style>
        body { margin: 20px; }
        [data-chatgpt-composer] { width: 700px; }
        #editor { min-height: 48px; border: 1px solid; }
      </style></head><body>
      <form data-chatgpt-composer>
        <div id="editor" contenteditable="true"><p data-empty-paragraph="true"><br></p></div>
        <button id="primary" type="button" aria-label="Start Voice"
          data-composer-primary-action>Voice</button>
      </form>
      <main id="messages"></main>
      <script>
        const editor = document.querySelector("#editor");
        const button = document.querySelector("#primary");
        const messages = document.querySelector("#messages");
        editor.addEventListener("input", () => {
          button.type = "submit";
          button.setAttribute("aria-label", "Send");
        });
        document.querySelector("form").addEventListener("submit", event => {
          event.preventDefault();
          const message = document.createElement("article");
          message.dataset.messageAuthorRole = "user";
          const lines = (editor.innerText || "").split("\\n");
          message.innerHTML = lines.map(line => "<span></span>").join("<br>");
          [...message.querySelectorAll("span")].forEach((span, index) => {
            span.textContent = lines[index] || "";
          });
          messages.append(message);
          editor.innerHTML = '<p data-empty-paragraph="true"><br></p>';
          button.type = "button";
          button.setAttribute("aria-label", "Start Voice");
        });
      </script>
      </body></html>
    `);
    await page.evaluate(() => {
      window.browser = {
        storage: { local: { get: async () => ({ enabled: true }) } },
        runtime: {
          onMessage: { addListener: listener => { window.__ilanListener = listener; } },
          sendMessage: async () => ({})
        }
      };
    });
    const source = fs.readFileSync(path.join(__dirname, "..", "content.js"), "utf8");
    await page.addScriptTag({ content: source });
    await run(page);
  } finally {
    await browser.close();
  }
}

test("extension inserts with explicit Firefox selection, clicks Send, and observes a new normalized user receipt", async () => {
  await withExtensionFixture(async page => {
    const result = await page.evaluate(async () => window.__ilanListener({
      type: "deliver-trigger",
      payload: {
        chat_id: "fixture-chat",
        message_id: "fixture-message",
        original_message_id: "fixture-original"
      }
    }));
    const state = await page.evaluate(() => ({
      userMessages: [...document.querySelectorAll('[data-message-author-role="user"]')]
        .map(message => message.innerText || message.textContent),
      composerText: document.querySelector("#editor").innerText,
      sendLabel: document.querySelector("#primary").getAttribute("aria-label")
    }));
    assert.equal(result.sent, true, JSON.stringify(result));
    assert.equal(result.receipt, "chatgpt_message_observed");
    assert.equal(result.assistant, "pending");
    assert.equal(state.userMessages.length, 1);
    assert.equal(state.composerText.trim(), "");
    assert.equal(state.sendLabel, "Start Voice");
  });
});

test("extension prevents a duplicate send when the exact normalized user message already exists", async () => {
  await withExtensionFixture(async page => {
    const first = await page.evaluate(async () => window.__ilanListener({
      type: "deliver-trigger",
      payload: { chat_id: "fixture-chat", message_id: "same", original_message_id: "original" }
    }));
    const second = await page.evaluate(async () => window.__ilanListener({
      type: "deliver-trigger",
      payload: { chat_id: "fixture-chat", message_id: "same", original_message_id: "original" }
    }));
    const count = await page.locator('[data-message-author-role="user"]').count();
    assert.equal(first.sent, true, JSON.stringify(first));
    assert.equal(second.sent, true, JSON.stringify(second));
    assert.equal(second.duplicatePrevented, true);
    assert.equal(count, 1);
  });
});
