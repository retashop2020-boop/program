from __future__ import annotations

import json
from typing import Any, Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .adapter import TelegramUpdateAdapter
from .queue import TelegramEventQueue


class TelegramPollingError(RuntimeError):
    """Raised when Telegram returns an unsuccessful or invalid polling response."""


class TelegramBotPoller:
    """Fetch Telegram updates and atomically hand accepted messages to SQLite."""

    def __init__(
        self,
        *,
        token: str,
        adapter: TelegramUpdateAdapter,
        queue: TelegramEventQueue,
        poll_timeout: int = 25,
        request_timeout: int | None = None,
        transport: Callable[[str, bytes, int], bytes] | None = None,
        approval_command_parser=None,
        approval_queue=None,
    ) -> None:
        if not token:
            raise ValueError("Telegram bot token is required")
        if not 0 <= poll_timeout <= 50:
            raise ValueError("poll_timeout must be between 0 and 50 seconds")
        self._token = token
        self.adapter = adapter
        self.queue = queue
        self.poll_timeout = poll_timeout
        self.request_timeout = request_timeout or poll_timeout + 10
        if self.request_timeout <= poll_timeout:
            raise ValueError("request_timeout must exceed poll_timeout")
        self._transport = transport or self._http_transport
        self.approval_command_parser = approval_command_parser
        self.approval_queue = approval_queue

    @staticmethod
    def _http_transport(url: str, data: bytes, timeout: int) -> bytes:
        request = Request(
            url,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urlopen(request, timeout=timeout) as response:
            return response.read()

    def _get_updates(self, offset: int) -> list[dict[str, Any]]:
        url = f"https://api.telegram.org/bot{self._token}/getUpdates"
        data = urlencode({"offset": offset, "timeout": self.poll_timeout}).encode()
        raw = self._transport(url, data, self.request_timeout)
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise TelegramPollingError("Telegram returned invalid JSON") from exc
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            description = payload.get("description", "unknown API error") if isinstance(payload, dict) else "invalid response"
            raise TelegramPollingError(f"Telegram getUpdates failed: {description}")
        updates = payload.get("result")
        if not isinstance(updates, list):
            raise TelegramPollingError("Telegram getUpdates result must be a list")
        for update in updates:
            if not isinstance(update, dict):
                raise TelegramPollingError("Telegram returned a malformed update")
            update_id = update.get("update_id")
            if isinstance(update_id, bool) or not isinstance(update_id, int):
                raise TelegramPollingError("Telegram update is missing a valid update_id")
        return updates

    def poll_once(self) -> dict[str, int]:
        """Fetch one batch; no offset is advanced when the request or validation fails."""
        updates = self._get_updates(self.queue.get_update_offset())
        if not updates:
            return {"received": 0, "accepted": 0, "rejected": 0, "next_offset": self.queue.get_update_offset()}

        events = []
        approval_decisions = 0
        for update in updates:
            event = self.adapter.adapt(update)
            if event is None:
                continue
            command = (
                self.approval_command_parser.parse(event)
                if self.approval_command_parser is not None else None
            )
            if command is not None:
                if command.get("valid") and self.approval_queue is not None:
                    if self.approval_queue.enqueue_approval_decision(command):
                        approval_decisions += 1
                continue
            events.append(event.to_dict())

        next_offset = self.queue.commit_poll_batch(updates, events)
        result = {
            "received": len(updates),
            "accepted": len(events),
            "rejected": len(updates) - len(events) - approval_decisions,
            "next_offset": next_offset,
        }
        if self.approval_command_parser is not None:
            result["approval_decisions"] = approval_decisions
        return result
