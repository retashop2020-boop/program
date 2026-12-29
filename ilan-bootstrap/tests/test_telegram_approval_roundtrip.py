import json

import pytest
from urllib.parse import parse_qs

from core.approval_broker import ApprovalBroker
from core.telegram_approval_notifier import (
    TelegramApprovalNotifier,
    TelegramSendOutcomeUnknown,
)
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
        f"/ilan_approve@IlanForChatBot {REQUEST_ID} {PAYLOAD_HASH}"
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
        captured.setdefault("messages", []).append(parse_qs(data.decode()))
        return json.dumps({"ok": True, "result": {"message_id": 899 + len(captured["messages"])}}).encode()

    notifier = TelegramApprovalNotifier(
        token="test-token",
        chat_id=CHAT_ID,
        ilan_bot_username="IlanForChatBot",
        igor_bot_username="IgorForChatBot",
        transport=transport,
    )
    bound_headers = []
    notice = notifier({
        "on_header_sent": lambda chat_id, message_id: bound_headers.append((chat_id, message_id)) or True,
        "request_id": REQUEST_ID,
        "mission_id": "mission-telegram",
        "tool_name": "apply_patch",
        "payload_hash": PAYLOAD_HASH,
        "details": {"path": "sample.py"},
        "origin_chat_id": CHAT_ID,
        "origin_message_id": "899",
    })
    assert notice == {
        "chat_id": CHAT_ID, "message_id": "902", "header_message_id": "900"
    }
    assert bound_headers == [(CHAT_ID, "900")]
    assert captured["messages"][0]["text"][0].startswith("@IgorForChatBot")
    prompt = captured["messages"][-1]["text"][0]
    assert f"/ilan_approve@IlanForChatBot {REQUEST_ID} {PAYLOAD_HASH}" in prompt
    assert f"/ilan_reject@IlanForChatBot {REQUEST_ID} {PAYLOAD_HASH}" in prompt
    assert captured["timeout"] == 30
    assert [item["reply_to_message_id"] for item in captured["messages"]] == [["899"], ["900"], ["901"]]
    assert len(captured["messages"]) == 3
    assert captured["url"].endswith("/sendMessage")



def test_telegram_send_timeout_is_reported_as_unknown_without_retry():
    calls = []

    def timeout_transport(url, data, timeout):
        calls.append((url, timeout))
        raise TimeoutError("socket timed out")

    notifier = TelegramApprovalNotifier(
        token="test-token", chat_id=CHAT_ID, transport=timeout_transport
    )

    with pytest.raises(TelegramSendOutcomeUnknown, match="outcome is unknown"):
        notifier._send("test notification")

    assert len(calls) == 1
    assert calls[0][1] == 30


def test_telegram_send_timeout_can_be_configured():
    captured = []
    notifier = TelegramApprovalNotifier(
        token="test-token",
        chat_id=CHAT_ID,
        request_timeout_seconds=45,
        transport=lambda _url, _data, timeout: captured.append(timeout) or b'{"ok": true, "result": {"message_id": 1}}',
    )

    assert notifier._send("test notification") == "1"
    assert captured == [45]

def test_igor_decision_flows_through_native_host_to_approval_broker(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    payload_hash = create_pending(queue)
    parser = TelegramApprovalCommandParser(
        allowed_sender_id=IGOR_ID, allowed_chat_id=CHAT_ID
    )
    command = parser.parse(decision_event(
        f"/ilan_approve@IlanForChatBot {REQUEST_ID} {payload_hash}"
    ))
    assert queue.enqueue_approval_decision(command)
    assert not queue.enqueue_approval_decision(command)

    host = NativeHost(queue)
    result = host.handle({"command": "process_approval_decisions"})
    assert result == {"ok": True, "accepted": 1, "rejected": 0, "ignored": 0}
    assert queue.get_approval_request(REQUEST_ID)["status"] == "approved"
    assert queue.get_approval_request(REQUEST_ID)["decision_source"] == "chatgpt_via_igor_bot"


def test_igor_decision_must_match_notification_message_and_digest(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    payload_hash = create_pending(queue)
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
    payload_hash = create_pending(queue)
    assert queue.decide_approval(REQUEST_ID, payload_hash, "rejected")
    assert not queue.enqueue_approval_decision({
        "request_id": REQUEST_ID,
        "payload_hash": payload_hash,
        "decision": "approved",
        "sender_id": IGOR_ID,
        "chat_id": CHAT_ID,
        "reply_to_message_id": "900",
        "message_id": "902",
    })
    assert queue.get_approval_request(REQUEST_ID)["status"] == "rejected"
    assert queue.get_approval_request(REQUEST_ID)["decision_source"] == "user"



def test_telegram_decision_arriving_first_wins_even_before_extension_poll(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    payload_hash = create_pending(queue)
    command = {
        "request_id": REQUEST_ID,
        "payload_hash": payload_hash,
        "decision": "approved",
        "sender_id": IGOR_ID,
        "chat_id": CHAT_ID,
        "reply_to_message_id": "900",
        "message_id": "903",
    }
    assert queue.enqueue_approval_decision(command)
    # A user click arriving after the Telegram command cannot overtake it.
    assert not queue.decide_approval(REQUEST_ID, payload_hash, "rejected")
    assert queue.get_approval_request(REQUEST_ID)["status"] == "approved"


def test_early_igor_reply_waits_until_notification_message_is_bound(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    created = queue.create_approval_request(
        request_id=REQUEST_ID,
        mission_id="mission-early-reply",
        tool_name="apply_patch",
        details={"path": "sample.py"},
        timeout_seconds=60,
    )
    command = {
        "request_id": REQUEST_ID,
        "payload_hash": created["payload_hash"],
        "decision": "approved",
        "sender_id": IGOR_ID,
        "chat_id": CHAT_ID,
        "reply_to_message_id": "920",
        "message_id": "921",
    }
    assert queue.enqueue_approval_decision(command)
    assert queue.process_pending_approval_decisions()["accepted"] == 0
    assert queue.get_approval_request(REQUEST_ID)["status"] == "pending"
    assert queue.record_approval_notification(REQUEST_ID, CHAT_ID, "920")
    assert queue.process_pending_approval_decisions()["accepted"] == 1
    assert queue.get_approval_request(REQUEST_ID)["status"] == "approved"


def test_chatgpt_decision_is_queued_as_reply_to_exact_ilan_prompt(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    payload_hash = create_pending(queue)
    assert queue.queue_chatgpt_approval_reply(
        REQUEST_ID, payload_hash, "approved"
    )
    assert not queue.queue_chatgpt_approval_reply(
        REQUEST_ID, payload_hash, "rejected"
    )
    assert not queue.queue_chatgpt_approval_reply(
        REQUEST_ID, "c" * 64, "approved"
    )
    outgoing = queue.pending_telegram_outbox()
    assert len(outgoing) == 1
    assert outgoing[0]["chat_id"] == CHAT_ID
    assert outgoing[0]["reply_to_message_id"] == "900"
    assert outgoing[0]["text"] == (
        f"/ilan_approve@IlanForChatBot {REQUEST_ID} {payload_hash}"
    )


def test_approval_broker_notifies_and_binds_the_exact_telegram_message(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    notices = []

    def notifier(approval):
        notices.append(approval)
        assert approval["on_header_sent"](CHAT_ID, "909")
        return {
            "chat_id": CHAT_ID, "message_id": "910", "header_message_id": "909"
        }

    broker = ApprovalBroker(
        queue, timeout_seconds=3, poll_interval=0.01, notifier=notifier
    )
    import threading
    result = []
    worker = threading.Thread(target=lambda: result.append(broker.request(
        mission_id="mission-notified",
        tool_name="run_tests",
        details={"profile": "unit"},
        origin={"chat_id": CHAT_ID, "message_id": "899", "sender_id": IGOR_ID},
    )))
    worker.start()
    import time
    deadline = time.monotonic() + 2
    request = None
    while time.monotonic() < deadline:
        pending = queue.pending_approvals()
        if pending:
            request = pending[0]
            break
        time.sleep(0.01)
    assert request is not None
    while not notices and time.monotonic() < deadline:
        time.sleep(0.01)
    assert notices and notices[0]["request_id"] == request["request_id"]
    packet = None
    while time.monotonic() < deadline:
        packet = queue.get_approval_packet_for_event(CHAT_ID, "899", "909")
        if packet and packet.get("telegram"):
            break
        time.sleep(0.01)
    assert packet is not None
    assert packet["telegram"]["final_prompt_message_id"] == "910"
    queued = None
    while time.monotonic() < deadline:
        if queue.pending_count():
            queued = queue.lease_next()
            if queued is not None:
                break
        time.sleep(0.01)
    assert queued is not None
    assert queued["payload"]["approval_candidate"] is True
    assert queued["payload"]["original_message_id"] == "899"
    assert queued["payload"]["message_id"] == "899"
    assert queued["payload"]["approval_packet"]["request_id"] == request["request_id"]
    assert queued["payload"]["approval_packet"]["telegram"]["header_message_id"] == "909"
    assert queued["payload"]["approval_packet"]["telegram"]["final_prompt_message_id"] == "910"
    assert queued["payload"]["approval_packet"]["telegram"]["bindings_pending"] is False
    assert queue.enqueue_approval_decision({
        "request_id": request["request_id"],
        "payload_hash": request["payload_hash"],
        "decision": "rejected",
        "sender_id": IGOR_ID,
        "chat_id": CHAT_ID,
        "reply_to_message_id": "910",
        "message_id": "911",
    })
    queue.process_pending_approval_decisions()
    worker.join(timeout=2)
    assert result == [False]


def test_poller_routes_igor_commands_to_shared_approval_inbox(tmp_path):
    approvals = EventQueue(tmp_path / "approvals.sqlite3")
    payload_hash = create_pending(approvals)
    telegram_queue = TelegramEventQueue(tmp_path / "telegram.sqlite3")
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
            "text": f"/ilan_reject@IlanForChatBot {REQUEST_ID} {payload_hash}",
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


def test_telegram_notifier_defaults_to_the_configured_igor_bot_username():
    notifier = TelegramApprovalNotifier(
        token="test-token",
        chat_id=CHAT_ID,
        transport=lambda *_args: b'{"ok": true, "result": {"message_id": 1}}',
    )
    assert notifier.igor_bot_username == "IgorForChatBot"


def test_native_host_returns_complete_approval_packet_only_for_exact_header(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    created = queue.create_approval_request(
        request_id=REQUEST_ID,
        mission_id="mission-complete-packet",
        tool_name="apply_patch",
        details={"path": "sample.py", "changes": [{"line": 1, "text": "safe"}]},
        timeout_seconds=60,
        origin={"chat_id": CHAT_ID, "message_id": "899", "sender_id": IGOR_ID},
    )
    assert queue.record_approval_header(REQUEST_ID, CHAT_ID, "900")

    host = NativeHost(queue)
    pending = host.handle({
        "command": "approval_packet_for_event",
        "chat_id": CHAT_ID,
        "original_message_id": "899",
        "message_id": "900",
    })
    assert pending == {"ok": False, "pending": True, "packet": None}

    assert queue.record_approval_notification(REQUEST_ID, CHAT_ID, "902", "900")
    result = host.handle({
        "command": "approval_packet_for_event",
        "chat_id": CHAT_ID,
        "original_message_id": "899",
        "message_id": "900",
    })

    assert result["ok"] is True
    packet = result["packet"]
    assert packet["transport_only"] is False
    assert packet["request_id"] == REQUEST_ID
    assert packet["mission_id"] == "mission-complete-packet"
    assert packet["tool_name"] == "apply_patch"
    assert packet["details"]["path"] == "sample.py"
    assert packet["payload_hash"] == created["payload_hash"]
    assert packet["origin"] == {"chat_id": CHAT_ID, "message_id": "899"}
    assert packet["telegram"]["header_message_id"] == "900"
    assert packet["telegram"]["final_prompt_message_id"] == "902"
    assert packet["telegram"]["final_prompt_commands"] == [
        f"/ilan_approve@IlanForChatBot {REQUEST_ID} {created['payload_hash']}",
        f"/ilan_reject@IlanForChatBot {REQUEST_ID} {created['payload_hash']}",
    ]

    mismatch = host.handle({
        "command": "approval_packet_for_event",
        "chat_id": CHAT_ID,
        "original_message_id": "899",
        "message_id": "901",
    })
    assert mismatch == {"ok": False, "pending": False, "packet": None}

    wrong_origin = host.handle({
        "command": "approval_packet_for_event",
        "chat_id": CHAT_ID,
        "original_message_id": "898",
        "message_id": "900",
    })
    assert wrong_origin == {"ok": False, "pending": False, "packet": None}

    wrong_chat = host.handle({
        "command": "approval_packet_for_event",
        "chat_id": "-1009999999999",
        "original_message_id": "899",
        "message_id": "900",
    })
    assert wrong_chat == {"ok": False, "pending": False, "packet": None}
    assert packet["telegram"]["final_prompt_message_id"] == "902"

def test_expired_noop_packet_remains_transport_inspectable_but_real_packet_fails_closed(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    transport_id = "d" * 32
    queue.create_approval_request(
        request_id=transport_id,
        mission_id="mission-noop-transport",
        tool_name="approval_transport_test",
        details={"operation": "NO-OP"},
        timeout_seconds=60,
        origin={"chat_id": CHAT_ID, "message_id": "899", "sender_id": IGOR_ID},
    )
    assert queue.record_approval_header(transport_id, CHAT_ID, "900")
    assert queue.record_approval_notification(transport_id, CHAT_ID, "902", "900")

    real_id = "e" * 32
    queue.create_approval_request(
        request_id=real_id,
        mission_id="mission-real-approval",
        tool_name="apply_patch",
        details={"path": "sample.py"},
        timeout_seconds=60,
        origin={"chat_id": CHAT_ID, "message_id": "898", "sender_id": IGOR_ID},
    )
    assert queue.record_approval_header(real_id, CHAT_ID, "901")
    assert queue.record_approval_notification(real_id, CHAT_ID, "903", "901")

    with queue._connect() as db:
        db.execute(
            "UPDATE approval_requests SET status = 'expired', expires_at = 0"
        )

    host = NativeHost(queue)
    transport = host.handle({
        "command": "approval_packet_for_event",
        "chat_id": CHAT_ID,
        "original_message_id": "899",
        "message_id": "900",
    })
    assert transport["ok"] is True
    assert transport["packet"]["transport_only"] is True
    assert transport["packet"]["request_status"] == "expired"
    assert transport["packet"]["telegram"]["final_prompt_message_id"] == "902"

    real = host.handle({
        "command": "approval_packet_for_event",
        "chat_id": CHAT_ID,
        "original_message_id": "898",
        "message_id": "901",
    })
    assert real["ok"] is True
    assert real["packet"]["request_status"] == "expired"
    assert real["packet"]["tool_name"] == "apply_patch"


def test_expired_approval_event_can_be_retired_without_dispatch(tmp_path):
    queue = EventQueue(tmp_path / "expired-approval.sqlite3")
    request_id = "f" * 32
    created = queue.create_approval_request(
        request_id=request_id,
        mission_id="mission-expired-no-dispatch",
        tool_name="approval_transport_test",
        details={"operation": "NO-OP"},
        timeout_seconds=60,
        origin={"chat_id": CHAT_ID, "message_id": "origin-expired"},
    )
    assert queue.enqueue_approval_request_event(request_id)
    event = queue.lease_next()
    assert event is not None
    with queue._connect() as db:
        db.execute(
            "UPDATE approval_requests SET status = 'expired', expires_at = 0 WHERE request_id = ?",
            (request_id,),
        )

    assert queue.ack_approval_not_pending(
        event["id"], event["lease_token"], request_id, created["payload_hash"],
        detail="expired request not dispatched",
    )
    assert queue.pending_count() == 0
    with queue._connect() as db:
        receipt = db.execute(
            "SELECT outcome, detail FROM delivery_receipts"
        ).fetchone()
    assert tuple(receipt) == (
        "approval_not_pending_not_dispatched", "expired request not dispatched"
    )
    with queue._connect() as db:
        assert db.execute(
            "SELECT COUNT(*) FROM approval_delivery_receipts WHERE request_id = ?",
            (request_id,),
        ).fetchone()[0] == 0


def test_non_pending_ack_cannot_retire_a_live_or_mismatched_approval(tmp_path):
    queue = EventQueue(tmp_path / "pending-approval.sqlite3")
    request_id = "a" * 32
    created = queue.create_approval_request(
        request_id=request_id,
        mission_id="mission-still-pending",
        tool_name="apply_patch",
        details={"path": "sample.py"},
        timeout_seconds=60,
        origin={"chat_id": CHAT_ID, "message_id": "origin-pending"},
    )
    assert queue.enqueue_approval_request_event(request_id)
    event = queue.lease_next()
    assert event is not None

    assert not queue.ack_approval_not_pending(
        event["id"], event["lease_token"], request_id, "0" * 64
    )
    assert not queue.ack_approval_not_pending(
        event["id"], event["lease_token"], request_id, created["payload_hash"]
    )
    assert queue.pending_count() == 1
    with queue._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM delivery_receipts").fetchone()[0] == 0


def test_event_ack_requires_explicit_outcome_and_persists_delivery_receipt(tmp_path):
    queue = EventQueue(tmp_path / "delivery.sqlite3")
    assert queue.enqueue(CHAT_ID, "950", {
        "chat_id": CHAT_ID, "message_id": "950", "event": "telegram_reply"
    })
    leased = queue.lease_next()
    assert leased is not None
    host = NativeHost(queue)

    rejected = host.handle({
        "command": "ack", "id": leased["id"],
        "lease_token": leased["lease_token"],
    })
    assert rejected == {"ok": False}
    assert queue.pending_count() == 1

    confirmed = host.handle({
        "command": "ack", "id": leased["id"],
        "lease_token": leased["lease_token"],
        "outcome": "assistant_response_observed",
        "detail": "test receipt",
    })
    assert confirmed == {"ok": True}
    assert queue.pending_count() == 0
    with queue._connect() as db:
        receipt = db.execute(
            "SELECT event_key, outcome, detail FROM delivery_receipts"
        ).fetchone()
    assert tuple(receipt) == (
        f"{CHAT_ID}:950", "assistant_response_observed", "test receipt"
    )


def test_packet_unavailable_cannot_ack_or_delete_a_queued_event(tmp_path):
    queue = EventQueue(tmp_path / "delivery.sqlite3")
    queue.enqueue(CHAT_ID, "951", {"event": "telegram_reply"})
    leased = queue.lease_next()
    assert not queue.ack(
        leased["id"], leased["lease_token"],
        outcome="packet_unavailable", detail="packet lookup failed",
    )
    assert queue.pending_count() == 1
    with queue._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM delivery_receipts").fetchone()[0] == 0



def test_chatgpt_decision_waits_for_final_prompt_binding(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    created = queue.create_approval_request(
        request_id=REQUEST_ID,
        mission_id="mission-chatgpt-early",
        tool_name="apply_patch",
        details={"path": "sample.py"},
        timeout_seconds=60,
        origin={"chat_id": CHAT_ID, "message_id": "origin-early"},
    )
    assert queue.enqueue_approval_request_event(REQUEST_ID)
    assert queue.queue_chatgpt_approval_reply(
        REQUEST_ID, created["payload_hash"], "approved"
    )
    assert queue.pending_telegram_outbox() == []
    assert queue.record_approval_header(REQUEST_ID, CHAT_ID, "header-early")
    assert queue.record_approval_notification(
        REQUEST_ID, CHAT_ID, "prompt-early", "header-early"
    )
    outgoing = queue.pending_telegram_outbox()
    assert len(outgoing) == 1
    assert outgoing[0]["reply_to_message_id"] == "prompt-early"
    assert outgoing[0]["text"] == (
        f"/ilan_approve@IlanForChatBot {REQUEST_ID} {created['payload_hash']}"
    )


def test_extension_and_chatgpt_delivery_receipts_are_independent(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    created = queue.create_approval_request(
        request_id=REQUEST_ID,
        mission_id="mission-independent-receipts",
        tool_name="apply_patch",
        details={"path": "sample.py"},
        timeout_seconds=60,
        origin={"chat_id": CHAT_ID, "message_id": "origin-receipts"},
    )
    assert queue.enqueue_approval_request_event(REQUEST_ID)
    assert queue.record_approval_delivery_receipt(
        REQUEST_ID, "extension", "extension_displayed"
    )
    assert queue.record_approval_delivery_receipt(
        REQUEST_ID, "extension", "extension_displayed"
    )
    event = queue.lease_next()
    assert event["payload"]["approval_packet"]["request_id"] == REQUEST_ID
    assert queue.ack(
        event["id"], event["lease_token"],
        outcome="assistant_response_observed",
        detail="assistant completed a response",
    )
    with queue._connect() as db:
        receipts = {
            (row["destination"], row["outcome"])
            for row in db.execute(
                "SELECT destination, outcome FROM approval_delivery_receipts WHERE request_id = ?",
                (REQUEST_ID,),
            )
        }
    assert receipts == {
        ("extension", "extension_displayed"),
        ("chatgpt", "assistant_response_observed"),
    }



def test_extension_decision_cancels_chatgpt_decision_waiting_for_telegram_binding(tmp_path):
    queue = EventQueue(tmp_path / "shared.sqlite3")
    created = queue.create_approval_request(
        request_id=REQUEST_ID,
        mission_id="mission-user-wins-before-binding",
        tool_name="apply_patch",
        details={"path": "sample.py"},
        timeout_seconds=60,
        origin={"chat_id": CHAT_ID, "message_id": "origin-user-wins"},
    )
    assert queue.enqueue_approval_request_event(REQUEST_ID)
    assert queue.queue_chatgpt_approval_reply(
        REQUEST_ID, created["payload_hash"], "approved"
    )
    assert queue.decide_approval(REQUEST_ID, created["payload_hash"], "rejected")
    assert queue.record_approval_notification(
        REQUEST_ID, CHAT_ID, "prompt-too-late", "header-too-late"
    )
    assert queue.pending_telegram_outbox() == []
    with queue._connect() as db:
        decision = db.execute(
            "SELECT status FROM chatgpt_approval_decisions WHERE request_id = ?",
            (REQUEST_ID,),
        ).fetchone()
    assert decision["status"] == "cancelled"
    assert queue.get_approval_request(REQUEST_ID)["status"] == "rejected"
