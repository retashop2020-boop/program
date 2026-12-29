from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .event_queue import EventQueue

LOG = logging.getLogger("telegram_reply_watcher")
API_ROOT = "https://api.telegram.org"


def acquire_singleton_lock(lock_path: Path):
    """Hold an OS file lock for the lifetime of the polling process."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            if handle.read(1) == b"":
                handle.seek(0)
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, BlockingIOError):
        handle.close()
        raise SystemExit("Telegram Reply Watcher Bridge is already running.")
    return handle


class TelegramReplyPoller:
    def __init__(
        self,
        token: str,
        queue: EventQueue,
        chat_id: str,
        target_bot_id: int,
        poll_timeout: int = 25,
    ):
        if not token:
            raise ValueError("Telegram bot token is required")
        self.token = token
        self.queue = queue
        self.chat_id = str(chat_id)
        self.target_bot_id = int(target_bot_id)
        self.poll_timeout = poll_timeout

    def _log_api_error(self, operation: str, exc: Exception) -> None:
        if isinstance(exc, HTTPError):
            reason = str(exc.reason).replace(self.token, "[redacted]")[:160]
            LOG.error(
                "Telegram %s HTTP error (status=%s, reason=%s); retrying",
                operation, exc.code, reason,
            )
        elif isinstance(exc, URLError):
            reason = str(exc.reason).replace(self.token, "[redacted]")[:160]
            LOG.error(
                "Telegram %s network error (%s: %s); retrying",
                operation, type(exc.reason).__name__, reason,
            )
        else:
            LOG.error("Telegram %s failed (%s); retrying", operation, type(exc).__name__)

    def _get_updates(self, offset: int) -> list[dict]:
        query = urlencode({
            "offset": offset,
            "timeout": self.poll_timeout,
            "allowed_updates": json.dumps(["message"]),
        })
        url = f"{API_ROOT}/bot{self.token}/getUpdates?{query}"
        with urlopen(url, timeout=self.poll_timeout + 10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not payload.get("ok"):
            raise RuntimeError(payload.get("description", "Telegram API error"))
        return payload.get("result", [])

    def _send_message(self, chat_id: str, reply_to_message_id: str, text: str) -> str:
        data = urlencode({
            "chat_id": chat_id,
            "reply_to_message_id": reply_to_message_id,
            "text": text,
            "disable_web_page_preview": "true",
        }).encode("utf-8")
        request = Request(
            f"{API_ROOT}/bot{self.token}/sendMessage",
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise RuntimeError("Telegram approval reply could not be sent")
        message = payload.get("result")
        if not isinstance(message, dict) or message.get("message_id") is None:
            raise RuntimeError("Telegram approval reply returned no message ID")
        return str(message["message_id"])

    def flush_outbox(self) -> int:
        sent = 0
        for item in self.queue.pending_telegram_outbox():
            try:
                message_id = self._send_message(
                    item["chat_id"], item["reply_to_message_id"], item["text"]
                )
                if self.queue.mark_telegram_outbox_sent(item["outbox_key"], message_id):
                    sent += 1
            except Exception as exc:
                self._log_api_error("approval reply delivery", exc)
        return sent

    def process_updates(self, updates: list[dict]) -> int:
        events = []
        for update in updates:
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            parent = message.get("reply_to_message") or {}
            parent_sender = parent.get("from") or {}
            # Filter by the author of the message being replied to, not by the
            # author of the reply itself. The latter is the human/bot responder.
            if (
                str(chat.get("id")) != self.chat_id
                or int(parent_sender.get("id", 0)) != self.target_bot_id
            ):
                continue

            sender = message.get("from") or {}
            events.append({
                "schema_version": 1,
                "event": "telegram_reply",
                "chat_id": str(chat["id"]),
                "message_id": str(message["message_id"]),
                "original_message_id": str(parent["message_id"]),
                "sender_id": str(sender["id"]) if sender.get("id") else None,
                "approval_candidate": "ILAN APPROVAL REQUEST" in str(message.get("text") or ""),
            })

        return self.queue.commit_poll_batch(updates, events)

    def poll_once(self) -> int:
        updates = self._get_updates(self.queue.get_update_offset())
        return self.process_updates(updates)

    def run_forever(self, retry_delay: float = 5.0):
        while True:
            try:
                self.poll_once()
                self.flush_outbox()
            except Exception as exc:
                self._log_api_error("polling", exc)
                time.sleep(retry_delay)


def main():
    token = os.environ.get("TELEGRAM_REPLY_WATCHER_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_REPLY_WATCHER_CHAT_ID")
    target_bot_id = os.environ.get("TELEGRAM_REPLY_WATCHER_TARGET_BOT_ID")
    if not all((token, chat_id, target_bot_id)):
        raise SystemExit(
            "Set TELEGRAM_REPLY_WATCHER_BOT_TOKEN, "
            "TELEGRAM_REPLY_WATCHER_CHAT_ID and "
            "TELEGRAM_REPLY_WATCHER_TARGET_BOT_ID."
        )

    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        data_dir = Path(os.environ["LOCALAPPDATA"]) / "Ilan" / "TelegramReplyWatcher"
    else:
        data_dir = Path.home() / ".local" / "share" / "ilan" / "telegram-reply-watcher"

    lock_handle = acquire_singleton_lock(data_dir / "bridge.lock")
    queue = EventQueue(data_dir / "events.sqlite3")
    poller = TelegramReplyPoller(token, queue, chat_id, int(target_bot_id))
    try:
        poller.run_forever()
    finally:
        lock_handle.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
