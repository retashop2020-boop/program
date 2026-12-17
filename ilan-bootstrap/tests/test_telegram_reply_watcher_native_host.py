import io
import json
import struct

from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue
from windows.TelegramReplyWatcher.bridge.native_host import (
    NativeHost,
    read_message,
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
    }) == {"ok": True}
    assert queue.pending_count() == 0


def test_native_messaging_frame_round_trip():
    source = io.BytesIO(frame({"command": "ping", "text": "سلام"}))
    assert read_message(source) == {"command": "ping", "text": "سلام"}

    target = io.BytesIO()
    write_message(target, {"ok": True, "text": "سلام"})
    target.seek(0)
    assert read_message(target) == {"ok": True, "text": "سلام"}


def test_native_host_rejects_unknown_commands(tmp_path):
    host = NativeHost(EventQueue(tmp_path / "events.db"))
    assert host.handle({"command": "send_message"})["ok"] is False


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
