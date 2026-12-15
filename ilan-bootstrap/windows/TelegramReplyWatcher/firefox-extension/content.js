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
  if (!editor || (editor.innerText || editor.textContent || "").trim()) return false;

  editor.focus();
  if (document.activeElement !== editor) return false;

  let inputEventSeen = false;
  const observeInput = () => {
    inputEventSeen = true;
  };
  editor.addEventListener("input", observeInput);

  const commandResult = document.execCommand("insertText", false, text);
  const insertedText = (editor.innerText || editor.textContent || "").trim();
  editor.removeEventListener("input", observeInput);

  if (!commandResult || insertedText !== text || !inputEventSeen) return false;

  // Match the proven Firefox POC sequence: wait 350ms, then click Send.
  await new Promise(resolve => setTimeout(resolve, 350));

  const finalText = (editor.innerText || editor.textContent || "").trim();
  const sendButton = document.querySelector(SEND_BUTTON);
  if (
    !editor.isConnected ||
    finalText !== text ||
    !sendButton ||
    sendButton.disabled ||
    sendButton.getAttribute("aria-disabled") === "true"
  ) {
    return false;
  }

  sendButton.click();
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