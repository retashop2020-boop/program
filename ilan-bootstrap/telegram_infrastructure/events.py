from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class TelegramEvent:
    """Normalized inbound Telegram message; no Telegram API dependency."""

    chat_id: str
    message_id: str
    text: str
    sender_id: str | None = None
    reply_to_message_id: str | None = None
    update_id: int | None = None
    chat_type: str | None = None
    update_type: str = "message"
    sender_chat_id: str | None = None
    message_thread_id: str | None = None

    @property
    def event_id(self) -> str:
        # Message identity remains stable across repeated Update deliveries.
        return f"{self.chat_id}:{self.message_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "schema_version": 2,
            "event": "telegram_message",
            "update_id": self.update_id,
            "update_type": self.update_type,
            "chat_id": self.chat_id,
            "chat_type": self.chat_type,
            "message_id": self.message_id,
            "sender_id": self.sender_id,
            "sender_chat_id": self.sender_chat_id,
            "message_thread_id": self.message_thread_id,
            "reply_to_message_id": self.reply_to_message_id,
            "text": self.text,
        }

    @classmethod
    def from_update(
        cls, update: dict[str, Any], allowed_sender_id: int | str
    ) -> "TelegramEvent | None":
        """Convert an eligible Telegram Update; return None for filtered updates."""
        message = update.get("message")
        if not isinstance(message, dict):
            return None

        text = message.get("text")
        sender = message.get("from")
        if not isinstance(text, str) or not text.strip():
            return None
        if not isinstance(sender, dict) or sender.get("id") is None:
            return None
        if str(sender["id"]) != str(allowed_sender_id):
            return None

        chat = message.get("chat")
        if not isinstance(chat, dict) or chat.get("id") is None:
            return None
        if update.get("update_id") is None or message.get("message_id") is None:
            return None

        reply = message.get("reply_to_message")
        return cls(
            update_id=int(update["update_id"]),
            update_type="message",
            chat_id=str(chat["id"]),
            chat_type=str(chat["type"]) if chat.get("type") is not None else None,
            message_id=str(message["message_id"]),
            sender_id=str(sender["id"]),
            sender_chat_id=(
                str(message["sender_chat"]["id"])
                if isinstance(message.get("sender_chat"), dict)
                and message["sender_chat"].get("id") is not None
                else None
            ),
            message_thread_id=(
                str(message["message_thread_id"])
                if message.get("message_thread_id") is not None
                else None
            ),
            reply_to_message_id=(
                str(reply["message_id"])
                if isinstance(reply, dict) and reply.get("message_id") is not None
                else None
            ),
            text=text,
        )

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "TelegramEvent":
        version = value.get("schema_version")
        if version not in (1, 2) or value.get("event") != "telegram_message":
            raise ValueError("Unsupported Telegram event schema")
        text = value.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Telegram event text must be a non-empty string")

        event = cls(
            chat_id=str(value["chat_id"]),
            message_id=str(value["message_id"]),
            text=text,
            sender_id=str(value["sender_id"]) if value.get("sender_id") is not None else None,
            reply_to_message_id=(
                str(value["reply_to_message_id"])
                if value.get("reply_to_message_id") is not None else None
            ),
            update_id=int(value["update_id"]) if value.get("update_id") is not None else None,
            chat_type=str(value["chat_type"]) if value.get("chat_type") is not None else None,
            update_type=str(value.get("update_type", "message")),
            sender_chat_id=(
                str(value["sender_chat_id"])
                if value.get("sender_chat_id") is not None else None
            ),
            message_thread_id=(
                str(value["message_thread_id"])
                if value.get("message_thread_id") is not None else None
            ),
        )
        if value.get("event_id") != event.event_id:
            raise ValueError("Telegram event ID does not match chat/message identifiers")
        return event
