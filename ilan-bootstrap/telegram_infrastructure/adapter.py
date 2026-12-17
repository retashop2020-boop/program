from __future__ import annotations

from typing import Any

from .events import TelegramEvent


class TelegramUpdateAdapter:
    """Convert Telegram Update dictionaries into events for one chat and sender."""

    def __init__(
        self,
        *,
        allowed_sender_id: int | str,
        allowed_chat_id: int | str,
    ) -> None:
        self.allowed_sender_id = str(allowed_sender_id)
        self.allowed_chat_id = str(allowed_chat_id)

    def adapt(self, update: dict[str, Any]) -> TelegramEvent | None:
        """Return a normalized event only for the configured sender and chat."""
        event = TelegramEvent.from_update(
            update, allowed_sender_id=self.allowed_sender_id
        )
        if event is None or event.chat_id != self.allowed_chat_id:
            return None
        return event
