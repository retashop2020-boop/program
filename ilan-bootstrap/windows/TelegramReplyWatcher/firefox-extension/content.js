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
  if (!editor || editor.textContent.trim()) return false;

  editor.focus();
  const inserted = document.execCommand("insertText", false, text);
  if (!inserted || editor.textContent.trim() !== text) return false;

  // execCommand changes the DOM, but ChatGPT's controlled composer also
  // needs an input event before it enables the Send button.
  editor.dispatchEvent(new InputEvent("input", {
    bubbles: true,
    inputType: "insertText",
    data: text
  }));

  let send = null;
  for (let attempt = 0; attempt < 20; attempt += 1) {
    send = editor.closest("form")?.querySelector(SEND_BUTTON);
    if (send && !send.disabled) break;
    await new Promise(resolve => setTimeout(resolve, 50));
  }

  if (!send || send.disabled) {
    editor.focus();
    document.execCommand("selectAll", false, null);
    document.execCommand("delete", false, null);
    editor.dispatchEvent(new InputEvent("input", {
      bubbles: true,
      inputType: "deleteContent"
    }));
    return false;
  }

  const form = editor.closest("form");
  if (!form) return false;

  // Allow the ChatGPT composer to settle after enabling Send.
  await new Promise(resolve => setTimeout(resolve, 700));
  if (!editor.isConnected || editor.textContent.trim() !== text || send.disabled) return false;

  const icon = send.querySelector("svg");
  if (!icon) return false;
  icon.dispatchEvent(new MouseEvent("click", {
    bubbles: true,
    cancelable: true,
    view: window
  }));
  return true;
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