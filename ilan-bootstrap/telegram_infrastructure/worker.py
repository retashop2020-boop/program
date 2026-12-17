from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .events import TelegramEvent
from .queue import TelegramEventQueue


class IlanMessageHandler:
    """Adapts a Telegram event to Ilan's existing one-message AgentLoop API."""

    def __init__(self, agent: Any):
        self.agent = agent

    def __call__(self, event: TelegramEvent) -> str:
        return self.agent.run(event.text)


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
