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

    @property
    def event_id(self) -> str:
        return f"{self.chat_id}:{self.message_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "schema_version": 1,
            "event": "telegram_message",
            "chat_id": self.chat_id,
            "message_id": self.message_id,
            "sender_id": self.sender_id,
            "reply_to_message_id": self.reply_to_message_id,
            "text": self.text,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "TelegramEvent":
        if value.get("schema_version") != 1 or value.get("event") != "telegram_message":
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
        )
        if value.get("event_id") != event.event_id:
            raise ValueError("Telegram event ID does not match chat/message identifiers")
        return event
