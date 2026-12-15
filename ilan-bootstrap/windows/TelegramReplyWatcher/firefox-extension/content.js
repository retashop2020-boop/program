const COMPOSER = '[data-chatgpt-composer]';
const EDITOR = '[contenteditable="true"]';
const SEND_BUTTON = 'button[aria-label="Send"]';

function getVisibleComposer() {
  for (const composer of document.querySelectorAll(COMPOSER)) {
    const editor = [...composer.querySelectorAll(EDITOR)].find(element => {
      const rect = element.getBoundingClientRect();
      return element.isConnected && element.getClientRects().length > 0
        && rect.width > 0 && rect.height > 0;
    });
    if (editor) return { composer, editor };
  }
  return null;
}

function isConversationReady() {
  return new RegExp("/c/[A-Za-z0-9_-]+").test(location.pathname)
    && !!getVisibleComposer();
}

function makeTrigger(payload) {
  const fields = [
    "[ILAN_TELEGRAM_REPLY_EVENT v1]",
    "event=telegram_reply",
    `chat_id=${payload.chat_id}`,
    `message_id=${payload.message_id}`,
    `original_message_id=${payload.original_message_id}`
  ];
  if (payload.sender_id) fields.push(`sender_id=${payload.sender_id}`);
  return fields.join("\n");
}

async function waitForGenerationComplete(timeoutMs = 600000) {
  const startedAt = Date.now();
  while (Date.now() - startedAt < timeoutMs) {
    const target = getVisibleComposer();
    if (target) {
      const stopButton = [...target.composer.querySelectorAll("button")].find(button =>
        /stop/i.test(button.getAttribute("aria-label") || "")
        || /stop/i.test(button.getAttribute("data-testid") || "")
      );
      const sendButton = target.composer.querySelector(SEND_BUTTON);
      if (!stopButton && sendButton) return target;
    }
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  return null;
}

async function insertAndSend(text) {
  // Do not place the next trigger in the composer while ChatGPT is generating
  // the previous response. Wait for Stop to disappear and Send to return.
  const target = await waitForGenerationComplete();

  const composer = target && target.composer;
  const editor = target && target.editor;
  if (!editor) return { sent: false, reason: "generation-wait-timeout" };

  const readText = () => (editor.innerText || editor.textContent || "").trim();
  const isSendReady = () => {
    const button = composer.querySelector(SEND_BUTTON);
    return button &&
      !button.disabled &&
      button.getAttribute("aria-disabled") !== "true"
      ? button
      : null;
  };

  let currentText = readText();
  if (currentText && currentText !== text) {
    return { sent: false, reason: "composer-occupied" };
  }

  // Match the proven POC: focus and insert first. Do not require the Send
  // button to exist or be enabled before ChatGPT has received the input.
  if (!currentText) {
    if (!editor.isConnected) return { sent: false, reason: "composer-detached" };
    editor.focus();
    if (document.activeElement !== editor) {
      return { sent: false, reason: "composer-focus-failed" };
    }

    let inputEventSeen = false;
    const observeInput = () => {
      inputEventSeen = true;
    };
    editor.addEventListener("input", observeInput);
    let commandResult = false;
    try {
      commandResult = document.execCommand("insertText", false, text);
    } catch (_) {
      editor.removeEventListener("input", observeInput);
      return { sent: false, reason: "insert-command-threw" };
    }
    currentText = readText();
    editor.removeEventListener("input", observeInput);

    if (!commandResult) return { sent: false, reason: "insert-command-rejected" };
    if (currentText !== text) return { sent: false, reason: "inserted-text-mismatch" };
    if (!inputEventSeen) return { sent: false, reason: "input-event-not-observed" };
  }

  // Preserve the exact delay from the working Firefox POC.
  await new Promise(resolve => setTimeout(resolve, 350));

  // Wait for ChatGPT to enable Send after it has processed the inserted text.
  for (let attempt = 0; attempt < 48; attempt += 1) {
    if (!editor.isConnected) return { sent: false, reason: "composer-detached-before-send" };
    if (readText() !== text) return { sent: false, reason: "composer-text-changed-before-send" };
    const sendButton = isSendReady();
    if (sendButton) {
      sendButton.click();
      return { sent: true };
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }

  return { sent: false, reason: "send-control-timeout" };
}

browser.runtime.onMessage.addListener(async message => {
  if (!message || message.type !== "deliver-trigger") return undefined;
  const state = await browser.storage.local.get({ enabled: false });
  if (!state.enabled) return { sent: false, reason: "disabled" };
  if (!isConversationReady()) return { sent: false, reason: "conversation-or-composer-not-ready" };

  return insertAndSend(makeTrigger(message.payload));
});
