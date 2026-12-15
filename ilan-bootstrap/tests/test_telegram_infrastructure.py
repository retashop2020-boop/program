from concurrent.futures import ThreadPoolExecutor

from telegram_infrastructure import (
    IlanMessageHandler,
    TelegramEvent,
    TelegramEventQueue,
    TelegramEventWorker,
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
    try:
        TelegramEvent.from_dict(payload)
    except ValueError:
        pass
    else:
        raise AssertionError("unsupported schema accepted")


def test_legacy_v1_payload_remains_readable():
    event = TelegramEvent(chat_id="-100123", message_id="10", text="hello")
    payload = {
        "event_id": event.event_id,
        "schema_version": 1,
        "event": "telegram_message",
        "chat_id": "-100123",
        "message_id": "10",
        "sender_id": None,
        "reply_to_message_id": None,
        "text": "hello",
    }
    assert TelegramEvent.from_dict(payload) == event


def test_from_update_extracts_bot_message_and_thread_metadata():
    update = {
        "update_id": 501,
        "message": {
            "message_id": 42,
            "message_thread_id": 17,
            "from": {"id": 9226165876, "is_bot": True},
            "chat": {"id": -1004416890064, "type": "supergroup"},
            "reply_to_message": {"message_id": 40},
            "text": "Run the test suite",
        },
    }
    event = TelegramEvent.from_update(update, allowed_sender_id=9226165876)
    assert event is not None
    assert event.to_dict() == {
        "event_id": "-1004416890064:42",
        "schema_version": 2,
        "event": "telegram_message",
        "update_id": 501,
        "update_type": "message",
        "chat_id": "-1004416890064",
        "chat_type": "supergroup",
        "message_id": "42",
        "sender_id": "9226165876",
        "sender_chat_id": None,
        "message_thread_id": "17",
        "reply_to_message_id": "40",
        "text": "Run the test suite",
    }


def test_from_update_filters_other_senders_and_non_text_updates():
    base = {
        "update_id": 502,
        "message": {
            "message_id": 43,
            "from": {"id": 172924761},
            "chat": {"id": -1004416890064, "type": "supergroup"},
            "text": "human message",
        },
    }
    assert TelegramEvent.from_update(base, 9226165876) is None
    assert TelegramEvent.from_update(
        {"update_id": 503, "message": {"message_id": 44}}, 9226165876
    ) is None
    assert TelegramEvent.from_update(
        {"update_id": 504, "channel_post": {"text": "not in v1 scope"}}, 9226165876
    ) is None


def test_from_update_rejects_messages_without_text():
    update = {
        "update_id": 505,
        "message": {
            "message_id": 45,
            "from": {"id": 9226165876},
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
    adapter = TelegramUpdateAdapter(
        allowed_sender_id=9226165876,
        allowed_chat_id=-1004416890064,
    )
    update = {
        "update_id": 601,
        "message": {
            "message_id": 51,
            "from": {"id": 9226165876, "is_bot": True},
            "chat": {"id": -1004416890064, "type": "supergroup"},
            "message_thread_id": 17,
            "text": "Please run the tests",
        },
    }
    event = adapter.adapt(update)
    assert event is not None
    assert event.sender_id == "9226165876"
    assert event.chat_id == "-1004416890064"
    assert event.message_thread_id == "17"
    assert event.update_id == 601


def test_adapter_rejects_other_chat_and_other_sender():
    adapter = TelegramUpdateAdapter(
        allowed_sender_id=9226165876,
        allowed_chat_id=-1004416890064,
    )
    wrong_chat = {
        "update_id": 602,
        "message": {
            "message_id": 52,
            "from": {"id": 9226165876},
            "chat": {"id": -100999, "type": "supergroup"},
            "text": "wrong chat",
        },
    }
    wrong_sender = {
        "update_id": 603,
        "message": {
            "message_id": 53,
            "from": {"id": 172924761},
            "chat": {"id": -1004416890064, "type": "supergroup"},
            "text": "human message",
        },
    }
    assert adapter.adapt(wrong_chat) is None
    assert adapter.adapt(wrong_sender) is None
