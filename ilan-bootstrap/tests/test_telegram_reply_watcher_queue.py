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

def test_transport_only_request_is_not_expired_by_decision_ttl(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    created = queue.create_approval_request(
        request_id="c" * 32,
        mission_id="transport-only",
        tool_name="approval_transport_test",
        details={"operation": "NO-OP"},
        timeout_seconds=1,
        origin={"chat_id": "-100123", "message_id": "303"},
        delivery_timeout_seconds=600,
    )
    with queue._connect() as db:
        db.execute(
            "UPDATE approval_requests SET expires_at = 0 WHERE request_id = ?",
            (created["request_id"],),
        )

    request = queue.get_approval_request(created["request_id"])
    assert request["status"] == "pending"
    assert queue.has_pending_approvals() is True
    assert any(
        item["request_id"] == created["request_id"] and item["status"] == "pending"
        for item in queue.pending_approvals()
    )
    event = queue.lease_next()
    assert event is not None
    assert event["payload"]["approval_packet"]["transport_only"] is True
    assert event["payload"]["approval_packet"]["request_status"] == "pending"
    assert not queue.ack_approval_not_pending(
        event["id"], event["lease_token"], created["request_id"],
        created["payload_hash"], detail="must remain pending for transport",
    )
    assert queue.get_approval_request(created["request_id"])["status"] == "pending"


def test_transport_only_request_cannot_accept_approval_decisions(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    created = queue.create_approval_request(
        request_id="d" * 32,
        mission_id="transport-only",
        tool_name="approval_transport_test",
        details={"operation": "NO-OP"},
        timeout_seconds=60,
        origin={"chat_id": "-100123", "message_id": "304"},
    )
    assert not queue.queue_chatgpt_approval_reply(
        created["request_id"], created["payload_hash"], "approved"
    )
    assert not queue.decide_approval(
        created["request_id"], created["payload_hash"], "approved"
    )
    assert not queue.enqueue_approval_decision({
        "request_id": created["request_id"],
        "payload_hash": created["payload_hash"],
        "decision": "approved",
        "sender_id": "1",
        "chat_id": "-100123",
        "reply_to_message_id": "305",
        "message_id": "306",
    })
    assert queue.get_approval_request(created["request_id"])["status"] == "pending"
    with queue._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM approval_decisions").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM chatgpt_approval_decisions").fetchone()[0] == 0


def test_delivery_stage_diagnostics_are_durable_and_validated(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    assert queue.record_delivery_stage(
        "content-script-dispatch", "failed", "editor was unavailable",
        request_id="e" * 32, event_key="approval:" + "e" * 32,
    )
    assert not queue.record_delivery_stage(
        "worker-execution", "succeeded", "must be rejected",
        request_id="e" * 32,
    )
    history = queue.get_delivery_stage_history("e" * 32)
    assert len(history) == 1
    assert history[0]["stage"] == "content-script-dispatch"
    assert history[0]["outcome"] == "failed"
    assert history[0]["detail"] == "editor was unavailable"

def test_transport_only_request_expires_at_its_delivery_deadline(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    created = queue.create_approval_request(
        request_id="g" * 32,
        mission_id="transport-deadline",
        tool_name="approval_transport_test",
        details={"operation": "NO-OP"},
        timeout_seconds=600,
        origin={"chat_id": "-100123", "message_id": "307"},
        delivery_timeout_seconds=1,
    )
    with queue._connect() as db:
        db.execute(
            "UPDATE approval_requests SET delivery_expires_at = 0 WHERE request_id = ?",
            (created["request_id"],),
        )
    event = queue.lease_next()
    assert event is not None
    assert event["payload"]["approval_packet"]["request_status"] == "expired"
    assert queue.get_approval_request(created["request_id"])["status"] == "expired"

