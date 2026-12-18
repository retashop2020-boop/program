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
        outcome="assistant_response_observed", detail="unit-test receipt",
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



def test_ack_rejects_packet_unavailable_and_preserves_the_leased_event(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    queue.enqueue("-100123", "102", {"message_id": 102})
    event = queue.lease_next()

    assert not queue.ack(
        event["id"], event["lease_token"],
        outcome="packet_unavailable", detail="approval packet mismatch",
    )
    assert queue.pending_count() == 1
    with queue._connect() as db:
        row = db.execute(
            "SELECT status, lease_token FROM events WHERE id = ?", (event["id"],)
        ).fetchone()
    assert row["status"] == "leased"
    assert row["lease_token"] == event["lease_token"]
    with queue._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM delivery_receipts").fetchone()[0] == 0
