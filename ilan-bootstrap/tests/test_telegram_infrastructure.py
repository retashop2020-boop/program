import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs

import pytest

from core.mission_context import get_current_telegram_origin
from core.approval_broker import ApprovalBroker
from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue

from telegram_infrastructure import (
    IlanMessageHandler,
    TelegramBotPoller,
    TelegramEvent,
    TelegramEventQueue,
    TelegramEventWorker,
    TelegramPollingError,
    TelegramUpdateAdapter,
)


def make_event(message_id="10", text="hello"):
    event = TelegramEvent(
        chat_id="-100123", message_id=message_id, text=text,
        sender_id="700", reply_to_message_id="9",
    )
    return event, event.to_dict()


def test_event_round_trip_and_validation():
    event, payload = make_event()
    assert payload["schema_version"] == 2
    assert TelegramEvent.from_dict(payload) == event
    payload["schema_version"] = 99
    with pytest.raises(ValueError):
        TelegramEvent.from_dict(payload)


def test_legacy_v1_payload_remains_readable():
    event = TelegramEvent(chat_id="-100123", message_id="10", text="hello")
    payload = {
        "event_id": event.event_id, "schema_version": 1,
        "event": "telegram_message", "chat_id": "-100123",
        "message_id": "10", "sender_id": None,
        "reply_to_message_id": None, "text": "hello",
    }
    assert TelegramEvent.from_dict(payload) == event


def test_from_update_extracts_bot_message_and_thread_metadata():
    update = {
        "update_id": 501,
        "message": {
            "message_id": 42, "message_thread_id": 17,
            "from": {"id": 9226165876, "is_bot": True},
            "chat": {"id": -1004416890064, "type": "supergroup"},
            "reply_to_message": {"message_id": 40},
            "text": "Run the test suite",
        },
    }
    event = TelegramEvent.from_update(update, allowed_sender_id=9226165876)
    assert event is not None
    assert event.to_dict() == {
        "event_id": "-1004416890064:42", "schema_version": 2,
        "event": "telegram_message", "update_id": 501,
        "update_type": "message", "chat_id": "-1004416890064",
        "chat_type": "supergroup", "message_id": "42",
        "sender_id": "9226165876", "sender_chat_id": None,
        "message_thread_id": "17", "reply_to_message_id": "40",
        "text": "Run the test suite",
    }


def test_from_update_filters_other_senders_and_non_text_updates():
    base = {
        "update_id": 502,
        "message": {
            "message_id": 43, "from": {"id": 172924761},
            "chat": {"id": -1004416890064, "type": "supergroup"},
            "text": "human message",
        },
    }
    assert TelegramEvent.from_update(base, 9226165876) is None
    assert TelegramEvent.from_update({"update_id": 503, "message": {"message_id": 44}}, 9226165876) is None
    assert TelegramEvent.from_update({"update_id": 504, "channel_post": {"text": "ignored"}}, 9226165876) is None


def test_from_update_rejects_messages_without_text():
    update = {
        "update_id": 505,
        "message": {
            "message_id": 45, "from": {"id": 9226165876},
            "chat": {"id": -1004416890064, "type": "supergroup"},
            "photo": [{"file_id": "abc"}],
        },
    }
    assert TelegramEvent.from_update(update, 9226165876) is None


def test_enqueue_deduplicates_by_chat_and_message(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    _, payload = make_event()
    assert queue.enqueue(payload)
    assert not queue.enqueue(payload)
    assert queue.count() == 1


def test_worker_hands_event_to_existing_agent_once(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    _, payload = make_event(text="run this through Ilan")
    queue.enqueue(payload)

    class FakeAgent:
        def __init__(self):
            self.messages = []

        def run(self, message):
            self.messages.append(message)
            return "ok"

    agent = FakeAgent()
    result = TelegramEventWorker(queue, IlanMessageHandler(agent)).run_once()
    assert result["status"] == "processed"
    assert agent.messages == ["run this through Ilan"]
    assert queue.count() == 0


def test_worker_marks_uncertain_failure_interrupted_for_manual_retry(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    event, payload = make_event()
    queue.enqueue(payload)

    def fail(_event):
        raise RuntimeError("temporary")

    result = TelegramEventWorker(queue, fail).run_once()
    assert result["status"] == "failed"
    assert result["interrupted"] is True
    assert queue.count() == 1
    assert queue.lease_next() is None
    assert queue.requeue_interrupted(event.event_id) is True
    assert TelegramEventWorker(queue, lambda _event: "ok").run_once()["status"] == "processed"


def test_concurrent_workers_claim_distinct_events(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    for number in range(8):
        _, payload = make_event(str(number), f"message {number}")
        queue.enqueue(payload)
    with ThreadPoolExecutor(max_workers=8) as pool:
        items = list(pool.map(lambda _: queue.lease_next(), range(8)))
    assert len({item["id"] for item in items if item}) == 8
    assert all(items)


def test_stale_lease_cannot_ack_reclaimed_item(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    _, payload = make_event()
    queue.enqueue(payload)
    first = queue.lease_next(lease_seconds=1)
    with queue._connect() as db:
        db.execute("UPDATE telegram_events SET lease_until=0 WHERE id=?", (first["id"],))
    second = queue.lease_next()
    assert second["lease_token"] != first["lease_token"]
    assert not queue.ack(first["id"], first["lease_token"])
    assert queue.mark_started(second["id"], second["lease_token"])
    assert queue.ack(second["id"], second["lease_token"])


def test_recovery_marks_abandoned_processing_as_interrupted(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    _, payload = make_event()
    queue.enqueue(payload)
    item = queue.lease_next()
    assert queue.mark_started(item["id"], item["lease_token"])
    assert queue.recover_interrupted() == 1
    assert queue.lease_next() is None
    assert queue.requeue_interrupted(item["event_id"])
    assert queue.lease_next() is not None


def test_poll_batch_persists_events_and_offset_atomically(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    _, payload = make_event()
    updates = [{"update_id": 4}, {"update_id": 5}]
    assert queue.commit_poll_batch(updates, [payload]) == 6
    assert queue.commit_poll_batch(updates, [payload]) == 6
    assert queue.get_update_offset() == 6
    assert queue.count() == 1


def test_empty_poll_batch_keeps_offset(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    assert queue.commit_poll_batch([], []) == 0


def test_adapter_accepts_only_configured_chat_and_igor_sender():
    adapter = TelegramUpdateAdapter(allowed_sender_id=9226165876, allowed_chat_id=-1004416890064)
    update = {
        "update_id": 601,
        "message": {
            "message_id": 51, "from": {"id": 9226165876, "is_bot": True},
            "chat": {"id": -1004416890064, "type": "supergroup"},
            "message_thread_id": 17, "text": "Please run the tests",
        },
    }
    event = adapter.adapt(update)
    assert event is not None
    assert event.sender_id == "9226165876"
    assert event.chat_id == "-1004416890064"
    assert event.message_thread_id == "17"
    assert event.update_id == 601


def test_adapter_rejects_other_chat_and_other_sender():
    adapter = TelegramUpdateAdapter(allowed_sender_id=9226165876, allowed_chat_id=-1004416890064)
    wrong_chat = {"update_id": 602, "message": {"message_id": 52, "from": {"id": 9226165876}, "chat": {"id": -100999, "type": "supergroup"}, "text": "wrong chat"}}
    wrong_sender = {"update_id": 603, "message": {"message_id": 53, "from": {"id": 172924761}, "chat": {"id": -1004416890064, "type": "supergroup"}, "text": "human message"}}
    assert adapter.adapt(wrong_chat) is None
    assert adapter.adapt(wrong_sender) is None


def make_igor_update(update_id=701, message_id=71, text="run tests", sender_id=9226165876, chat_id=-1004416890064):
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "from": {"id": sender_id, "is_bot": sender_id == 9226165876},
            "chat": {"id": chat_id, "type": "supergroup"},
            "message_thread_id": 17,
            "text": text,
        },
    }


def make_poller(tmp_path, response, captured=None):
    queue = TelegramEventQueue(tmp_path / "poller.sqlite3")
    adapter = TelegramUpdateAdapter(allowed_sender_id=9226165876, allowed_chat_id=-1004416890064)

    def transport(url, data, timeout):
        if captured is not None:
            captured.update(url=url, params=parse_qs(data.decode()), timeout=timeout)
        if isinstance(response, Exception):
            raise response
        return json.dumps(response).encode()

    poller = TelegramBotPoller(token="test-token", adapter=adapter, queue=queue, poll_timeout=3, transport=transport)
    return poller, queue


def test_poller_persists_accepted_event_and_advances_offset(tmp_path):
    captured = {}
    response = {"ok": True, "result": [make_igor_update(), make_igor_update(702, 72, sender_id=172924761)]}
    poller, queue = make_poller(tmp_path, response, captured)
    result = poller.poll_once()
    assert result == {"received": 2, "accepted": 1, "rejected": 1, "next_offset": 703}
    assert queue.get_update_offset() == 703
    assert queue.count() == 1
    assert captured["params"] == {"offset": ["0"], "timeout": ["3"]}
    assert captured["timeout"] == 13
    assert "test-token" in captured["url"]


def test_poller_advances_offset_when_every_update_is_rejected(tmp_path):
    poller, queue = make_poller(tmp_path, {"ok": True, "result": [make_igor_update(sender_id=172924761)]})
    result = poller.poll_once()
    assert result == {"received": 1, "accepted": 0, "rejected": 1, "next_offset": 702}
    assert queue.count() == 0
    assert queue.get_update_offset() == 702


def test_poller_empty_response_does_not_change_offset(tmp_path):
    poller, queue = make_poller(tmp_path, {"ok": True, "result": []})
    assert poller.poll_once() == {"received": 0, "accepted": 0, "rejected": 0, "next_offset": 0}
    assert queue.get_update_offset() == 0


def test_poller_uses_saved_offset_on_next_request(tmp_path):
    captured = {}
    poller, queue = make_poller(tmp_path, {"ok": True, "result": [make_igor_update()]}, captured)
    poller.poll_once()
    poller._transport = lambda _url, data, _timeout: (
        captured.update(second_params=parse_qs(data.decode())) or b'{"ok":true,"result":[]}'
    )
    poller.poll_once()
    assert captured["second_params"] == {"offset": ["702"], "timeout": ["3"]}


def test_poller_api_error_does_not_advance_offset(tmp_path):
    poller, queue = make_poller(tmp_path, {"ok": False, "description": "Unauthorized"})
    with pytest.raises(TelegramPollingError, match="Unauthorized"):
        poller.poll_once()
    assert queue.get_update_offset() == 0


def test_poller_transport_error_does_not_advance_offset(tmp_path):
    poller, queue = make_poller(tmp_path, OSError("network unavailable"))
    with pytest.raises(OSError):
        poller.poll_once()
    assert queue.get_update_offset() == 0


def test_poller_rejects_malformed_update_before_advancing_offset(tmp_path):
    poller, queue = make_poller(tmp_path, {"ok": True, "result": [{"message": {}}]})
    with pytest.raises(TelegramPollingError, match="update_id"):
        poller.poll_once()
    assert queue.get_update_offset() == 0


def test_poller_rejects_invalid_result_shape(tmp_path):
    poller, queue = make_poller(tmp_path, {"ok": True, "result": {}})
    with pytest.raises(TelegramPollingError, match="must be a list"):
        poller.poll_once()
    assert queue.get_update_offset() == 0


def test_telegram_origin_is_available_during_agent_tool_authorization(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    event, payload = make_event(message_id="77", text="approve this tool")
    queue.enqueue(payload)

    class FakeAgent:
        def __init__(self):
            self.origin = None

        def run(self, message):
            self.origin = get_current_telegram_origin()
            return "ok"

    agent = FakeAgent()
    result = TelegramEventWorker(queue, IlanMessageHandler(agent)).run_once()
    assert result["status"] == "processed"
    assert agent.origin == {
        "chat_id": event.chat_id,
        "message_id": event.message_id,
        "sender_id": event.sender_id,
    }
    assert get_current_telegram_origin() is None



def test_worker_retains_original_telegram_event_when_approval_expires(tmp_path):
    queue = TelegramEventQueue(tmp_path / "queue.sqlite3")
    event, payload = make_event(message_id="approval-timeout", text="run a gated operation")
    queue.enqueue(payload)

    approval_queue = EventQueue(tmp_path / "approvals.sqlite3")

    class ExpiringAgent:
        def run(self, _message):
            return ApprovalBroker(
                approval_queue, timeout_seconds=1, poll_interval=0.01
            ).request(
                mission_id="mission-worker-timeout",
                tool_name="apply_patch",
                details={"path": "sample.py"},
                origin=get_current_telegram_origin(),
            )

    result = TelegramEventWorker(queue, IlanMessageHandler(ExpiringAgent())).run_once()
    assert result["status"] == "failed"
    assert result["interrupted"] is True
    assert queue.count() == 1
    assert queue.lease_next() is None
    with queue._connect() as db:
        row = db.execute(
            "SELECT status FROM telegram_events WHERE event_id = ?",
            (event.event_id,),
        ).fetchone()
    assert row["status"] == "interrupted"
