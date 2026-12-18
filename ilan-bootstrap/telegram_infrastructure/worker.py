from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .events import TelegramEvent
from .queue import TelegramEventQueue
from core.mission_context import (
    approval_wait_context,
    approval_wait_expired,
    telegram_origin_context,
)


class IlanMessageHandler:
    """Adapts a Telegram event to Ilan's existing one-message AgentLoop API."""

    def __init__(self, agent: Any):
        self.agent = agent

    def __call__(self, event: TelegramEvent) -> str:
        origin = {
            "chat_id": event.chat_id,
            "message_id": event.message_id,
            "sender_id": event.sender_id,
        }
        with telegram_origin_context(origin), approval_wait_context():
            result = self.agent.run(event.text)
            if approval_wait_expired():
                raise RuntimeError(
                    "Telegram event retained for review because its approval request expired without a decision"
                )
            return result


class TelegramEventWorker:
    """Claims one durable event and hands it to an injected processor."""

    def __init__(
        self,
        queue: TelegramEventQueue,
        handler: Callable[[TelegramEvent], Any],
        lease_seconds: int = 120,
    ):
        self.queue = queue
        self.handler = handler
        self.lease_seconds = lease_seconds

    def run_once(self) -> dict[str, Any] | None:
        item = self.queue.lease_next(self.lease_seconds)
        if item is None:
            return None
        try:
            if not self.queue.mark_started(item["id"], item["lease_token"]):
                return {"event_id": item["event_id"], "status": "lease_lost"}
            event = TelegramEvent.from_dict(item["payload"])
            result = self.handler(event)
        except Exception as exc:
            interrupted = self.queue.mark_interrupted(item["id"], item["lease_token"])
            return {
                "event_id": item["event_id"],
                "status": "failed",
                "error_type": type(exc).__name__,
                "interrupted": interrupted,
            }
        acknowledged = self.queue.ack(item["id"], item["lease_token"])
        return {
            "event_id": item["event_id"],
            "status": "processed" if acknowledged else "lease_lost",
            "result": result,
        }
