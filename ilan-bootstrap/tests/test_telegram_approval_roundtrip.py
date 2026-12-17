import json
from urllib.parse import parse_qs

from core.telegram_approval_notifier import TelegramApprovalNotifier
from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue
from windows.TelegramReplyWatcher.bridge.native_host import NativeHost
from telegram_infrastructure import TelegramBotPoller, TelegramEvent, TelegramEventQueue, TelegramUpdateAdapter
from telegram_infrastructure.approval_commands import TelegramApprovalCommandParser


REQUEST_ID = "a" * 32
PAYLOAD_HASH = "b" * 64
CHAT_ID = "-1004416890064"
IGOR_ID = "9226165876"


def create_pending(queue):
    created = queue.create_approval_request(
        request_id=REQUEST_ID,
        mission_id="mission-telegram",
        tool_name="apply_patch",
        details={"path": "sample.py", "preview": "+safe"},
        timeout_seconds=60,
    )
    assert queue.record_approval_notification(REQUEST_ID, CHAT_ID, "900")
    return created["payload_hash"]


def decision_event(text, *, sender_id=IGOR_ID, chat_id=CHAT_ID, reply_id="900"):
    return TelegramEvent(
        chat_id=chat_id,
        message_id="901",
        sender_id=sender_id,
        reply_to_message_id=reply_id,
        text=text,
    )


def test_approval_command_parser_requires_exact_reply_and_bot_identity():
    parser = TelegramApprovalCommandParser(
        allowed_sender_id=IGOR_ID,
        allowed_chat_id=CHAT_ID,
        ilan_bot_username="IlanForChatBot",
    )
    valid = decision_event(
        f"/ilan_approve@IlanForChatBot {REQUEST_ID} {payload_hash}"
    )
    parsed = parser.parse(valid)
    assert parsed["valid"] is True
    assert parsed["decision"] == "approved"
    assert parsed["request_id"] == REQUEST_ID
    assert parser.parse(decision_event("please approve this")) is None
    assert parser.parse(decision_event(
        f"/ilan_approve@IlanForChatBot {REQUEST_ID} {PAYLOAD_HASH}",
        sender_id="172924761",
    ))["valid"] is False
    assert parser.parse(decision_event(
        f"/ilan_approve@IlanForChatBot {REQUEST_ID} {PAYLOAD_HASH}",
        reply_id=None,
    ))["valid"] is False


def test_telegram_notification_contains_bound_decision_commands():
    captured = {}

    def transport(url, data, timeout):
        captured.update(url=url, params=parse_qs(data.decode()), timeout=timeout)
        return json.dumps({"ok": True, "result": {"message_id": 900}}).encode()

    notifier = TelegramApprovalNotifier(
        token="test-token",
        chat_id=CHAT_ID,
        ilan_bot_username="IlanForChatBot",
        igor_bot_username="TowerForIgorBot",
        transport=transport,
    )
    notice = notifier({
        "request_id": REQUEST_ID,
        "mission_id": "mission-telegram",
        "tool_name": "apply_patch",
        "payload_hash": PAYLOAD_HASH,
        "details": {"path": "sample.py"},
    })
    assert notice == {"chat_id": CHAT_ID, "message_id": "900"}
    message = captured["params"]["text"][0]
    assert f"/ilan_approve@IlanForChatBot {REQUEST_ID} {PAYLOAD_HASH}" in message
    assert f"/ilan_reject@IlanForChatBot {REQUEST_ID} {payload_hash}" in message
    assert captured["timeout"] == 10
    assert captured["url"].endswith("/sendMessage")


def test_igor_decision_flows_through_native_host_to_approval_broker(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    payload_hash = create_pending(queue)
    parser = TelegramApprovalCommandParser(
        allowed_sender_id=IGOR_ID, allowed_chat_id=CHAT_ID
    )
    command = parser.parse(decision_event(
        f"/ilan_approve@IlanForChatBot {REQUEST_ID} {PAYLOAD_HASH}"
    ))
    assert queue.enqueue_approval_decision(command)
    assert not queue.enqueue_approval_decision(command)

    host = NativeHost(queue)
    result = host.handle({"command": "process_approval_decisions"})
    assert result == {"ok": True, "accepted": 1, "rejected": 0, "ignored": 0}
    assert queue.get_approval_request(REQUEST_ID)["status"] == "approved"


def test_igor_decision_must_match_notification_message_and_digest(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    create_pending(queue)
    parser = TelegramApprovalCommandParser(
        allowed_sender_id=IGOR_ID, allowed_chat_id=CHAT_ID
    )
    wrong_reply = parser.parse(decision_event(
        f"/ilan_reject@IlanForChatBot {REQUEST_ID} {payload_hash}",
        reply_id="899",
    ))
    wrong_hash = parser.parse(decision_event(
        f"/ilan_reject@IlanForChatBot {REQUEST_ID} {'c' * 64}"
    ))
    assert not queue.enqueue_approval_decision(wrong_reply)
    assert not queue.enqueue_approval_decision(wrong_hash)
    assert queue.get_approval_request(REQUEST_ID)["status"] == "pending"


def test_first_valid_decision_still_wins_between_igor_and_firefox(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    create_pending(queue)
    payload_hash = create_pending(queue)
    assert queue.decide_approval(REQUEST_ID, payload_hash, "rejected")
    assert queue.enqueue_approval_decision({
        "request_id": REQUEST_ID,
        "payload_hash": payload_hash,
        "decision": "approved",
        "sender_id": IGOR_ID,
        "chat_id": CHAT_ID,
        "reply_to_message_id": "900",
        "message_id": "902",
    })
    result = NativeHost(queue).handle({"command": "process_approval_decisions"})
    assert result["ignored"] == 1
    assert queue.get_approval_request(REQUEST_ID)["status"] == "rejected"


def test_poller_routes_igor_commands_to_shared_approval_inbox(tmp_path):
    database = tmp_path / "shared.sqlite3"
    approvals = EventQueue(database)
    payload_hash = create_pending(approvals)
    telegram_queue = TelegramEventQueue(database)
    parser = TelegramApprovalCommandParser(
        allowed_sender_id=IGOR_ID, allowed_chat_id=CHAT_ID
    )
    update = {
        "update_id": 700,
        "message": {
            "message_id": 901,
            "from": {"id": int(IGOR_ID), "is_bot": True},
            "chat": {"id": int(CHAT_ID), "type": "supergroup"},
            "reply_to_message": {"message_id": 900},
            "text": f"/ilan_reject@IlanForChatBot {REQUEST_ID} {PAYLOAD_HASH}",
        },
    }
    poller = TelegramBotPoller(
        token="test-token",
        adapter=TelegramUpdateAdapter(
            allowed_sender_id=IGOR_ID, allowed_chat_id=CHAT_ID
        ),
        queue=telegram_queue,
        poll_timeout=0,
        transport=lambda *_: json.dumps({"ok": True, "result": [update]}).encode(),
        approval_command_parser=parser,
        approval_queue=approvals,
    )
    result = poller.poll_once()
    assert result["approval_decisions"] == 1
    assert result["accepted"] == 0
    assert telegram_queue.count() == 0
    assert telegram_queue.get_update_offset() == 701
    host_result = NativeHost(approvals).handle({"command": "process_approval_decisions"})
    assert host_result["accepted"] == 1
    assert approvals.get_approval_request(REQUEST_ID)["status"] == "rejected"
