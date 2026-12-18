from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue


def test_enqueue_and_deduplicate(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    payload = {"event": "telegram_reply", "message_id": 101}

    assert queue.enqueue("-100123", "101", payload)
    assert not queue.enqueue("-100123", "101", payload)
    assert queue.pending_count() == 1


def test_lease_and_ack(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    queue.enqueue("-100123", "101", {"message_id": 101})

    event = queue.lease_next()
    assert event is not None
    assert event["payload"]["message_id"] == 101
    assert event["attempts"] == 1
    assert queue.pending_count() == 1

    assert queue.ack(
        event["id"], event["lease_token"],
        outcome="chat_message_observed", detail="unit-test receipt",
    )
    assert queue.pending_count() == 0
    assert not queue.ack(event["id"], event["lease_token"])


def test_nack_allows_retry(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    queue.enqueue("-100123", "101", {"message_id": 101})

    first = queue.lease_next()
    assert queue.nack(first["id"], first["lease_token"])

    second = queue.lease_next()
    assert second is not None
    assert second["attempts"] == 2
    assert second["lease_token"] != first["lease_token"]


def test_expired_lease_can_be_reclaimed(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    queue.enqueue("-100123", "101", {"message_id": 101})

    first = queue.lease_next(lease_seconds=0)
    second = queue.lease_next()

    assert second is not None
    assert second["id"] == first["id"]
    assert second["lease_token"] != first["lease_token"]
