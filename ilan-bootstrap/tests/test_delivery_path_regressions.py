"""Deterministic regression tests for independent Ilan delivery paths.

These tests exercise durable queue and receipt boundaries without Telegram,
Firefox, ChatGPT, Runtime, Worker, or operational tools.
"""
from windows.TelegramReplyWatcher.bridge import event_queue as event_queue_module
from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue

CHAT_ID = "-1004416890064"


class FakeClock:
    def __init__(self, value=1_800_000_000.0):
        self.value = value

    def time(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


def event_count(queue):
    with queue._connect() as db:
        return db.execute("SELECT COUNT(*) FROM events").fetchone()[0]


def receipts(queue):
    with queue._connect() as db:
        return [dict(row) for row in db.execute(
            "SELECT event_key, outcome, detail FROM delivery_receipts ORDER BY event_key"
        )]


def test_poll_batch_deduplicates_events_and_advances_offset_atomically(tmp_path):
    queue = EventQueue(tmp_path / "events.sqlite3")
    updates = [{"update_id": 40}, {"update_id": 41}]
    events = [{"chat_id": CHAT_ID, "message_id": "501", "payload": {
        "schema_version": 1, "event": "telegram_reply",
        "chat_id": CHAT_ID, "message_id": "501",
    }}]
    assert queue.commit_poll_batch(updates, events) == 42
    assert queue.commit_poll_batch(updates, events) == 42
    assert queue.get_update_offset() == 42
    assert event_count(queue) == 1


def test_poll_batch_rolls_back_offset_when_event_persistence_fails(tmp_path):
    queue = EventQueue(tmp_path / "events.sqlite3")
    try:
        queue.commit_poll_batch([{"update_id": 77}], [{"chat_id": CHAT_ID}])
    except KeyError:
        pass
    else:
        raise AssertionError("malformed event must abort the poll transaction")
    assert queue.get_update_offset() == 0
    assert event_count(queue) == 0


def test_event_retries_after_lease_expiry_and_ack_requires_observed_response(
    tmp_path, monkeypatch
):
    clock = FakeClock()
    monkeypatch.setattr(event_queue_module.time, "time", clock.time)
    queue = EventQueue(tmp_path / "events.sqlite3")
    assert queue.enqueue(CHAT_ID, "502", {"event": "telegram_reply"})

    first = queue.lease_next(lease_seconds=5)
    assert first["attempts"] == 1
    assert queue.ack(first["id"], first["lease_token"], "message_inserted") is False
    assert queue.ack(first["id"], "wrong-token", "assistant_response_observed") is False
    assert event_count(queue) == 1

    clock.advance(6)
    second = queue.lease_next(lease_seconds=5)
    assert second["attempts"] == 2
    assert second["lease_token"] != first["lease_token"]
    assert queue.ack(first["id"], first["lease_token"], "assistant_response_observed") is False
    assert queue.ack(second["id"], second["lease_token"], "assistant_response_observed",
                     detail="assistant response observed by test") is True
    assert event_count(queue) == 0
    assert len(receipts(queue)) == 1
    assert receipts(queue)[0]["outcome"] == "assistant_response_observed"


def test_chatgpt_message_observed_retires_event_without_waiting_for_assistant(
    tmp_path, monkeypatch
):
    clock = FakeClock()
    monkeypatch.setattr(event_queue_module.time, "time", clock.time)
    queue = EventQueue(tmp_path / "events.sqlite3")
    assert queue.enqueue(CHAT_ID, "506", {"event": "telegram_reply"})
    leased = queue.lease_next(lease_seconds=180)
    assert queue.ack(
        leased["id"], leased["lease_token"], "chatgpt_message_observed",
        detail="user message visible in ChatGPT",
    ) is True
    assert event_count(queue) == 0
    assert receipts(queue)[0]["outcome"] == "chatgpt_message_observed"
    clock.advance(600)
    assert queue.lease_next(lease_seconds=180) is None


def test_message_observed_ack_requires_current_lease_token(tmp_path):
    queue = EventQueue(tmp_path / "events.sqlite3")
    assert queue.enqueue(CHAT_ID, "507", {"event": "telegram_reply"})
    leased = queue.lease_next(lease_seconds=180)
    assert queue.ack(
        leased["id"], "not-the-current-token", "chatgpt_message_observed"
    ) is False
    assert event_count(queue) == 1


def test_extension_receipt_does_not_ack_independent_chatgpt_event(tmp_path, monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(event_queue_module.time, "time", clock.time)
    queue = EventQueue(tmp_path / "events.sqlite3")
    request = queue.create_approval_request(
        request_id="c" * 32, mission_id="delivery-independence",
        tool_name="approval_transport_test", details={"transport_only": True},
        timeout_seconds=60, origin={"chat_id": CHAT_ID, "message_id": "503"},
    )
    assert queue.record_approval_delivery_receipt(
        request["request_id"], "extension", "extension_displayed"
    )
    assert queue.record_approval_delivery_receipt(
        request["request_id"], "extension", "extension_displayed"
    )
    assert event_count(queue) == 1

    leased = queue.lease_next()
    assert leased["payload"]["approval_packet"]["request_id"] == request["request_id"]
    assert event_count(queue) == 1
    assert queue.ack(leased["id"], leased["lease_token"],
                     "assistant_response_observed") is True
    with queue._connect() as db:
        found = {(row["destination"], row["outcome"]) for row in db.execute(
            "SELECT destination, outcome FROM approval_delivery_receipts"
        )}
    assert ("extension", "extension_displayed") in found
    assert ("chatgpt", "assistant_response_observed") in found
    assert event_count(queue) == 0


def test_expired_approval_is_not_dispatched_and_packet_identity_is_required(
    tmp_path, monkeypatch
):
    clock = FakeClock()
    monkeypatch.setattr(event_queue_module.time, "time", clock.time)
    queue = EventQueue(tmp_path / "events.sqlite3")
    request = queue.create_approval_request(
        request_id="d" * 32, mission_id="expiry-boundary",
        tool_name="approval_transport_test", details={"transport_only": True},
        timeout_seconds=10, origin={"chat_id": CHAT_ID, "message_id": "504"},
    )
    leased = queue.lease_next()
    assert queue.ack_approval_not_pending(
        leased["id"], leased["lease_token"], "e" * 32, request["payload_hash"]
    ) is False
    assert event_count(queue) == 1

    clock.advance(11)
    assert queue.ack_approval_not_pending(
        leased["id"], leased["lease_token"], request["request_id"],
        request["payload_hash"], detail="expired before dispatch",
    ) is True
    assert event_count(queue) == 0
    assert receipts(queue)[0]["outcome"] == "approval_not_pending_not_dispatched"
    assert "expired before dispatch" in receipts(queue)[0]["detail"]
    assert queue.get_approval_request(request["request_id"])["status"] == "expired"


def test_approval_packet_is_durable_with_its_request(tmp_path):
    queue = EventQueue(tmp_path / "events.sqlite3")
    request = queue.create_approval_request(
        request_id="f" * 32, mission_id="atomic-packet",
        tool_name="approval_transport_test", details={"transport_only": True},
        timeout_seconds=60, origin={"chat_id": CHAT_ID, "message_id": "505"},
    )
    with queue._connect() as db:
        row = db.execute("SELECT payload FROM events WHERE event_key = ?",
                         (f"approval:{request['request_id']}",)).fetchone()
    assert row is not None
    import json
    packet = json.loads(row["payload"])["approval_packet"]
    assert packet["request_id"] == request["request_id"]
    assert packet["payload_hash"] == request["payload_hash"]
    assert packet["telegram"]["bindings_pending"] is True
