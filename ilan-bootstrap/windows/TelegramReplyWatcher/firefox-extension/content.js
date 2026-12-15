const EDITOR = '[contenteditable="true"][role="textbox"][aria-label="Ask ChatGPT"]';
const SEND_BUTTON = 'button[type="submit"][aria-label="Send"]';

function isConversationReady() {
  return /\/c\/[A-Za-z0-9_-]+/.test(location.pathname)
    && !!document.querySelector(EDITOR);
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
  const editor = document.querySelector(EDITOR);
  if (!editor) return false;

  const readText = () => (editor.innerText || editor.textContent || "").trim();
  const isSendReady = () => {
    const button = document.querySelector(SEND_BUTTON);
    return button &&
      !button.disabled &&
      button.getAttribute("aria-disabled") !== "true"
      ? button
      : null;
  };

  let currentText = readText();
  if (currentText && currentText !== text) return false;

  // If a prior attempt already inserted this trigger, resume it rather
  // than rejecting it as a non-empty composer or inserting it twice.
  if (!currentText) {
    // The previous assistant response may still be generating. Wait for
    // ChatGPT's actual Send control before touching the composer.
    let ready = null;
    for (let attempt = 0; attempt < 180; attempt += 1) {
      if (!editor.isConnected || readText()) return false;
      ready = isSendReady();
      if (ready) break;
      await new Promise(resolve => setTimeout(resolve, 250));
    }
    if (!ready) return false;

    editor.focus();
    if (document.activeElement !== editor) return false;

    let inputEventSeen = false;
    const observeInput = () => {
      inputEventSeen = true;
    };
    editor.addEventListener("input", observeInput);
    const commandResult = document.execCommand("insertText", false, text);
    currentText = readText();
    editor.removeEventListener("input", observeInput);

    if (!commandResult || currentText !== text || !inputEventSeen) return false;
  }

  // Keep the proven POC delay after the natural input event.
  await new Promise(resolve => setTimeout(resolve, 350));

  // If ChatGPT is temporarily busy, retain this exact trigger and wait.
  // A retry can resume it without inserting a duplicate.
  for (let attempt = 0; attempt < 180; attempt += 1) {
    if (!editor.isConnected || readText() !== text) return false;
    const sendButton = isSendReady();
    if (sendButton) {
      sendButton.click();
      return true;
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }

  return false;
}

browser.runtime.onMessage.addListener(async message => {
  if (!message || message.type !== "deliver-trigger") return undefined;
  const state = await browser.storage.local.get({ enabled: false });
  if (!state.enabled) return { sent: false, reason: "disabled" };
  if (!isConversationReady()) return { sent: false, reason: "conversation-not-ready" };

  const trigger = makeTrigger(message.payload);
  const sent = await insertAndSend(trigger);
  return { sent, reason: sent ? undefined : "editor-not-ready" };
});