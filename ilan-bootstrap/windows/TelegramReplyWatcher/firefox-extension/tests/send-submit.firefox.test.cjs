const test = require("node:test");
const assert = require("node:assert/strict");
const { firefox } = require("playwright");

async function withFirefox(run) {
  const browser = await firefox.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.setContent(`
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
    `);
    await page.evaluate(accept => {
      document.documentElement.dataset.acceptSubmit = String(accept);
    }, true);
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
    await page.evaluate(() => {
      document.documentElement.dataset.acceptSubmit = "false";
    });
    await page.getByRole("button", { name: "Send" }).click();
    const result = await page.evaluate(() => ({
      events: window.events,
      receiptCount: document.querySelectorAll('[data-message-author-role="user"]').length
    }));
    assert.deepEqual(result.events.map(event => event.type), ["click", "submit"]);
    assert.equal(result.events.every(event => event.trusted), true);
    assert.equal(result.receiptCount, 0);
  });
});
