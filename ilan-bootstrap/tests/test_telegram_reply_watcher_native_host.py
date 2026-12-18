import io
import json
import struct
from pathlib import Path

from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue
from windows.TelegramReplyWatcher.bridge.native_host import (
    NativeHost,
    read_message,
    serve,
    write_message,
)


def frame(message):
    payload = json.dumps(message).encode("utf-8")
    return struct.pack("=I", len(payload)) + payload


def test_native_host_leases_and_acknowledges_queue_event(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    queue.enqueue("-100123", "88", {"event": "telegram_reply"})
    host = NativeHost(queue)

    leased = host.handle({"command": "lease_next"})["event"]
    assert leased["payload"] == {"event": "telegram_reply"}
    assert host.handle({
        "command": "ack",
        "id": leased["id"],
        "lease_token": leased["lease_token"],
        "outcome": "assistant_response_observed",
        "detail": "unit-test receipt",
    }) == {"ok": True}
    assert queue.pending_count() == 0


def test_native_messaging_frame_round_trip():
    source = io.BytesIO(frame({"command": "ping", "text": "سلام"}))
    assert read_message(source) == {"command": "ping", "text": "سلام"}

    target = io.BytesIO()
    write_message(target, {"ok": True, "text": "سلام"})
    target.seek(0)
    assert read_message(target) == {"ok": True, "text": "سلام"}


def test_native_host_queues_chatgpt_decision_for_telegram_reply(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    created = queue.create_approval_request(
        request_id="a" * 32,
        mission_id="mission-chatgpt",
        tool_name="apply_patch",
        details={"path": "sample.py"},
        timeout_seconds=30,
    )
    assert queue.record_approval_notification("a" * 32, "-100123", "901")
    host = NativeHost(queue)
    result = host.handle({
        "command": "queue_chatgpt_approval_decision",
        "request_id": "a" * 32,
        "payload_hash": created["payload_hash"],
        "decision": "approved",
    })
    assert result == {"ok": True, "queued": True}
    outgoing = queue.pending_telegram_outbox()
    assert outgoing[0]["reply_to_message_id"] == "901"
    assert outgoing[0]["text"].startswith("/ilan_approve@IlanForChatBot ")


def test_native_host_rejects_unknown_commands(tmp_path):
    host = NativeHost(EventQueue(tmp_path / "events.db"))
    assert host.handle({"command": "send_message"})["ok"] is False


def test_native_host_returns_current_approval_status_for_trigger_refresh(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    queue.create_approval_request(
        request_id="pending-request",
        mission_id="mission-pending",
        tool_name="apply_patch",
        details={"path": "pending.py"},
        timeout_seconds=60,
    )
    queue.create_approval_request(
        request_id="expired-request",
        mission_id="mission-expired",
        tool_name="apply_patch",
        details={"path": "expired.py"},
        timeout_seconds=0,
    )
    host = NativeHost(queue)

    pending = host.handle({
        "command": "approval_request_status",
        "request_id": "pending-request",
    })
    assert pending["ok"] is True
    assert pending["status"] == "pending"
    assert pending["payload_hash"] == queue.get_approval_request("pending-request")["payload_hash"]

    expired = host.handle({
        "command": "approval_request_status",
        "request_id": "expired-request",
    })
    assert expired["ok"] is True
    assert expired["status"] == "expired"


def test_native_host_exposes_request_bound_approval_decisions(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    queue.create_approval_request(
        request_id="request-1",
        mission_id="mission-1",
        tool_name="apply_patch",
        details={"path": "sample.py", "diff": "+safe"},
        timeout_seconds=30,
    )
    host = NativeHost(queue)

    pending = host.handle({"command": "pending_approvals"})
    assert pending["ok"] is True
    approval = pending["approvals"][0]
    assert approval["mission_id"] == "mission-1"
    assert approval["details"]["path"] == "sample.py"

    assert host.handle({
        "command": "decide_approval",
        "request_id": "request-1",
        "payload_hash": "wrong",
        "decision": "approved",
    }) == {"ok": False, "accepted": False}
    assert host.handle({
        "command": "decide_approval",
        "request_id": "request-1",
        "payload_hash": approval["payload_hash"],
        "decision": "approved",
    }) == {"ok": True, "accepted": True}
    assert queue.get_approval_request("request-1")["status"] == "approved"
    assert host.handle({
        "command": "decide_approval",
        "request_id": "request-1",
        "payload_hash": approval["payload_hash"],
        "decision": "rejected",
    }) == {"ok": False, "accepted": False}


def test_extension_only_relays_a_strict_completed_chatgpt_approval_marker():
    source = (
        Path(__file__).resolve().parents[1]
        / "windows"
        / "TelegramReplyWatcher"
        / "firefox-extension"
        / "content.js"
    ).read_text(encoding="utf-8")
    background = (
        Path(__file__).resolve().parents[1]
        / "windows"
        / "TelegramReplyWatcher"
        / "firefox-extension"
        / "background.js"
    ).read_text(encoding="utf-8")
    assert "[ILAN_APPROVAL_DECISION v1]" in source
    assert "assistantMessageBaseline" in source
    assert "button[aria-label=\"Stop generating\"]" in source
    assert 'type: "queue-chatgpt-approval-decision"' in source
    assert 'sender.url.startsWith(CHATGPT_ORIGIN)' in background
    assert 'command: "queue_chatgpt_approval_decision"' in background
    assert 'command: "record_approval_delivery_receipt"' in background
    assert 'outcome: "assistant_response_observed"' in background
    assert 'message.type === "record-extension-display"' in background


def test_native_host_rejects_ack_without_allowed_outcome_or_valid_lease(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    queue.enqueue("-100123", "89", {"event": "telegram_reply"})
    host = NativeHost(queue)
    leased = host.handle({"command": "lease_next"})["event"]

    base = {
        "command": "ack",
        "id": leased["id"],
        "lease_token": leased["lease_token"],
    }
    assert host.handle({**base, "outcome": ""}) == {"ok": False}
    assert host.handle({**base, "outcome": "chat_message_observed"}) == {"ok": False}
    assert host.handle({
        **base,
        "lease_token": "not-the-current-lease",
        "outcome": "assistant_response_observed",
    }) == {"ok": False}
    assert queue.pending_count() == 1

    assert host.handle({
        **base,
        "outcome": "assistant_response_observed",
        "detail": "assistant response observed in simulated conversation",
    }) == {"ok": True}
    assert queue.pending_count() == 0


def test_native_messaging_rejects_oversized_and_truncated_frames():
    import pytest
    from windows.TelegramReplyWatcher.bridge.native_host import MAX_MESSAGE_BYTES

    oversized = io.BytesIO(struct.pack("=I", MAX_MESSAGE_BYTES + 1))
    with pytest.raises(ValueError, match="size limit"):
        read_message(oversized)

    truncated = io.BytesIO(struct.pack("=I", 10) + b'{"ok"')
    with pytest.raises(EOFError, match="Incomplete"):
        read_message(truncated)


def test_native_host_serve_processes_framed_request_and_stops_at_eof(tmp_path):
    source = io.BytesIO(frame({"command": "ping"}))
    target = io.BytesIO()
    serve(input_stream=source, output_stream=target, queue=EventQueue(tmp_path / "events.db"))

    target.seek(0)
    response = read_message(target)
    assert response == {"ok": True, "host": "com.ilan.telegram_reply_watcher"}



def test_native_host_records_extension_display_receipt(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    queue.create_approval_request(
        request_id="f" * 32,
        mission_id="mission-extension-receipt",
        tool_name="apply_patch",
        details={"path": "sample.py"},
        timeout_seconds=60,
    )
    host = NativeHost(queue)
    result = host.handle({
        "command": "record_approval_delivery_receipt",
        "request_id": "f" * 32,
        "destination": "extension",
        "outcome": "extension_displayed",
        "detail": "popup rendered the request",
    })
    assert result == {"ok": True, "recorded": True}
    with queue._connect() as db:
        receipt = db.execute(
            "SELECT destination, outcome FROM approval_delivery_receipts WHERE request_id = ?",
            ("f" * 32,),
        ).fetchone()
    assert tuple(receipt) == ("extension", "extension_displayed")
