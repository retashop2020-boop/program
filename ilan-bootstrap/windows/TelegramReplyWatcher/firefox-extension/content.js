const COMPOSER = '[data-chatgpt-composer]';
const EDITOR = '[contenteditable="true"]';
const SEND_BUTTON = 'button[aria-label="Send"]';

function isConversationReady() {
  const composer = document.querySelector(COMPOSER);
  return new RegExp("/c/[A-Za-z0-9_-]+").test(location.pathname)
    && !!composer
    && !!composer.querySelector(EDITOR);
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

async function insertAndSend(text) {
  const composer = document.querySelector(COMPOSER);
  const editor = composer && composer.querySelector(EDITOR);
  if (!editor) return { sent: false, reason: "composer-not-found" };

  const readText = () => (editor.innerText || editor.textContent || "").trim();
  const isSendReady = () => {
    const button = composer && composer.querySelector(SEND_BUTTON);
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

  if (!currentText) {
    let ready = null;
    for (let attempt = 0; attempt < 180; attempt += 1) {
      if (!editor.isConnected) return { sent: false, reason: "composer-detached" };
      if (readText()) return { sent: false, reason: "composer-became-occupied" };
      ready = isSendReady();
      if (ready) break;
      await new Promise(resolve => setTimeout(resolve, 250));
    }
    if (!ready) return { sent: false, reason: "send-control-not-ready-before-insert" };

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

  await new Promise(resolve => setTimeout(resolve, 350));

  for (let attempt = 0; attempt < 180; attempt += 1) {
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
