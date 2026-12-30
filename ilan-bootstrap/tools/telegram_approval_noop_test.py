from __future__ import annotations

import os
import time
import uuid

from core.approval_ipc import ApprovalQueueClient
from core.telegram_approval_notifier import TelegramApprovalNotifier


TEST_TOOL_NAME = "approval_transport_test"
TEST_MISSION_PREFIX = "telegram-noop-transport-"
TEST_DETAILS = {
    "operation": "NO-OP approval transport verification",
    "scope": "transport only; no project files or operational commands",
    "project_files_changed": False,
    "operational_commands_executed": False,
    "runtime_started": False,
    "persistent_effects": "approval records and delivery receipts through authenticated Windows Relay IPC",
}


def run_noop_approval_transport_test(
    *,
    environ=None,
    approval_queue_factory=None,
    notifier_factory=TelegramApprovalNotifier,
    clock=time.monotonic,
    sleep=time.sleep,
    emit=print,
) -> dict[str, str]:
    """Send one fixed NO-OP request and wait only for ChatGPT's durable delivery receipt."""
    env = os.environ if environ is None else environ
    token = env.get("ILAN_TELEGRAM_BOT_TOKEN", "")
    relay_token = env.get("ILAN_RELAY_TOKEN", "")
    if not token or not relay_token:
        raise RuntimeError("Telegram token and authenticated Relay IPC credentials are required")

    chat_id = env.get("ILAN_TELEGRAM_ALLOWED_CHAT_ID", "-1004416890064")
    sender_id = env.get("ILAN_TELEGRAM_ALLOWED_SENDER_ID", "9226165876")
    bot_username = env.get("ILAN_TELEGRAM_BOT_USERNAME", "IlanForChatBot")
    igor_username = env.get("ILAN_TELEGRAM_IGOR_BOT_USERNAME", "IgorForChatBot")
    origin_message_id = str(env.get("ILAN_TELEGRAM_ORIGIN_MESSAGE_ID", "")).strip()
    if not origin_message_id.isdigit():
        raise RuntimeError("A numeric Igor Bot origin message ID is required")
    timeout_seconds = int(env.get("ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS", "180"))
    if not 15 <= timeout_seconds <= 300:
        raise ValueError("NO-OP test timeout must be between 15 and 300 seconds")

    approval_queue = (
        approval_queue_factory() if approval_queue_factory is not None
        else ApprovalQueueClient.from_environment()
    )
    if approval_queue.has_pending_approvals():
        raise RuntimeError("An approval is already pending; refusing to mix requests")

    notifier = notifier_factory(
        token=token,
        chat_id=chat_id,
        ilan_bot_username=bot_username,
        igor_bot_username=igor_username,
    )

    request_id = uuid.uuid4().hex
    mission_id = TEST_MISSION_PREFIX + request_id
    created = approval_queue.create_approval_request(
        request_id=request_id,
        mission_id=mission_id,
        tool_name=TEST_TOOL_NAME,
        details=TEST_DETAILS,
        timeout_seconds=timeout_seconds,
        origin={"chat_id": chat_id, "message_id": origin_message_id, "sender_id": sender_id},
        delivery_timeout_seconds=timeout_seconds,
    )
    try:
        def bind_header(notification_chat_id, header_message_id):
            return approval_queue.record_approval_header(
                request_id, notification_chat_id, header_message_id
            )

        notice = notifier({
            "request_id": request_id,
            "mission_id": mission_id,
            "tool_name": TEST_TOOL_NAME,
            "details": TEST_DETAILS,
            "payload_hash": created["payload_hash"],
            "origin_chat_id": chat_id,
            "origin_message_id": origin_message_id,
            "on_header_sent": bind_header,
        })
        if not approval_queue.record_approval_notification(
            request_id, notice["chat_id"], notice["message_id"],
            notice.get("header_message_id"),
        ):
            raise RuntimeError("Could not bind the Telegram prompt to the NO-OP request")
    except Exception:
        approval_queue.expire_approval_request(request_id)
        raise

    emit(
        f"NO-OP approval request sent as a reply to Igor Bot message {origin_message_id}; "
        "waiting for ChatGPT message-observed receipt only; no decision or Worker is required."
    )
    deadline = clock() + timeout_seconds
    try:
        while clock() < deadline:
            receipt = approval_queue.get_approval_delivery_receipt(
                request_id, destination="chatgpt"
            )
            if receipt and receipt.get("outcome") == "chatgpt_message_observed":
                emit("NO-OP approval transport result: chatgpt_message_observed.")
                return {"request_id": request_id, "status": "delivered"}

            request = approval_queue.get_approval_request(request_id)
            if request is None:
                raise RuntimeError("NO-OP approval request disappeared")
            if request["status"] != "pending":
                emit(f"NO-OP approval transport result: {request['status']}.")
                return {"request_id": request_id, "status": request["status"]}
            sleep(1.0)

        approval_queue.expire_approval_request(request_id)
        receipt = approval_queue.get_approval_delivery_receipt(
            request_id, destination="chatgpt"
        )
        if receipt and receipt.get("outcome") == "chatgpt_message_observed":
            emit("NO-OP approval transport result: chatgpt_message_observed.")
            return {"request_id": request_id, "status": "delivered"}
        status = approval_queue.get_approval_request(request_id)["status"]
        emit(f"NO-OP approval transport result: {status}.")
        return {"request_id": request_id, "status": status}
    finally:
        current = approval_queue.get_approval_request(request_id)
        if current is not None and current["status"] == "pending":
            approval_queue.expire_approval_request(request_id)


def main() -> int:
    result = run_noop_approval_transport_test()
    return 0 if result["status"] == "delivered" else 2


if __name__ == "__main__":
    raise SystemExit(main())
