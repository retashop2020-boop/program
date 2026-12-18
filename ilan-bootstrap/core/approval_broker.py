from __future__ import annotations

import time
import uuid

from core.mission_context import mark_approval_wait_expired


class ApprovalBroker:
    """Wait for an explicit, request-bound ChatGPT or user decision."""

    def __init__(
        self, queue, timeout_seconds: int = 300, poll_interval: float = 0.25,
        notifier=None,
    ):
        if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or timeout_seconds <= 0:
            raise ValueError('timeout_seconds must be a positive integer')
        if poll_interval <= 0:
            raise ValueError('poll_interval must be positive')
        self.queue = queue
        self.timeout_seconds = timeout_seconds
        self.poll_interval = poll_interval
        self.notifier = notifier

    def request(self, *, mission_id: str, tool_name: str, details: dict, origin: dict | None = None) -> bool:
        if not isinstance(mission_id, str) or not mission_id:
            raise ValueError('mission_id is required')
        if not isinstance(tool_name, str) or not tool_name:
            raise ValueError('tool_name is required')
        if not isinstance(details, dict):
            raise ValueError('approval details must be an object')
        request_id = uuid.uuid4().hex
        created = self.queue.create_approval_request(
            request_id=request_id, mission_id=mission_id, tool_name=tool_name,
            details=details, timeout_seconds=self.timeout_seconds,
            origin=origin,
        )
        if created.get("origin_chat_id"):
            if not self.queue.enqueue_approval_request_event(request_id):
                raise RuntimeError("Approval packet could not be durably queued for ChatGPT")
        if self.notifier is not None:
            try:
                def bind_header(chat_id, header_message_id):
                    if not created.get("origin_chat_id"):
                        return True
                    return self.queue.record_approval_header(
                        request_id, chat_id, header_message_id
                    )

                notice = self.notifier({
                    "request_id": request_id,
                    "on_header_sent": bind_header,
                    "mission_id": mission_id,
                    "tool_name": tool_name,
                    "details": details,
                    "payload_hash": created["payload_hash"],
                    "origin_chat_id": created.get("origin_chat_id"),
                    "origin_message_id": created.get("origin_message_id"),
                })
                if not self.queue.record_approval_notification(
                    request_id, notice["chat_id"], notice["message_id"],
                    notice.get("header_message_id"),
                ):
                    raise RuntimeError("Approval notification could not be bound to the pending request")
            except Exception as exc:
                self.queue.clear_approval_header(request_id)
                print(f"Telegram approval notification unavailable: {type(exc).__name__}. The ChatGPT packet remains queued; Firefox is an independent fallback.")
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            request = self.queue.get_approval_request(request_id)
            if request is None:
                raise RuntimeError('Approval request disappeared')
            if request['status'] == 'approved':
                return True
            if request['status'] == 'expired':
                mark_approval_wait_expired()
                return False
            if request['status'] == 'rejected':
                return False
            if time.monotonic() >= deadline:
                self.queue.expire_approval_request(request_id)
                mark_approval_wait_expired()
                return False
            time.sleep(self.poll_interval)
