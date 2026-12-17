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


def test_native_host_forwards_explicit_approval_decision(tmp_path, monkeypatch):
    host = NativeHost(EventQueue(tmp_path / "events.db"))
    calls = []
    monkeypatch.setattr(
        host.bridge, "approval_post",
        lambda path, payload: calls.append((path, payload)) or {"ok": True},
    )
    result = host.handle({
        "command": "approval_decision",
        "request_id": "request-123",
        "digest": "a" * 64,
        "decision": "approve",
    })
    assert result == {"ok": True}
    assert calls == [(
        "/__relay/approval/decision",
        {"request_id": "request-123", "digest": "a" * 64, "decision": "approve"},
    )]


def test_native_host_rejects_invalid_approval_decision(tmp_path, monkeypatch):
    host = NativeHost(EventQueue(tmp_path / "events.db"))
    monkeypatch.setattr(
        host.bridge, "approval_post",
        lambda *args: (_ for _ in ()).throw(AssertionError("must not call Relay")),
    )
    result = host.handle({
        "command": "approval_decision",
        "request_id": "request-123",
        "digest": "a" * 64,
        "decision": "maybe",
    })
    assert result["ok"] is False
