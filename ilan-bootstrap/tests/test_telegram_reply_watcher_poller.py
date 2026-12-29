from urllib.error import HTTPError, URLError

from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue
from windows.TelegramReplyWatcher.bridge.telegram_poller import TelegramReplyPoller


def test_poller_queues_only_replies_to_target_bot_and_advances_offset(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    poller = TelegramReplyPoller("unused", queue, "-100123", 9001)
    updates = [
        {
            "update_id": 40,
            "message": {
                "message_id": 501,
                "chat": {"id": -100123},
                "from": {"id": 7001},
                "reply_to_message": {
                    "message_id": 400,
                    "from": {"id": 9001},
                },
                "text": "must not be stored",
            },
        },
        {
            "update_id": 41,
            "message": {
                "message_id": 502,
                "chat": {"id": -100123},
                "from": {"id": 7002},
                "reply_to_message": {
                    "message_id": 401,
                    "from": {"id": 8000},
                },
            },
        },
        {
            "update_id": 42,
            "message": {
                "message_id": 503,
                "chat": {"id": -100123},
                # A message authored by the target bot is not sufficient:
                # the replied-to parent must be authored by the target bot.
                "from": {"id": 9001},
                "reply_to_message": {
                    "message_id": 402,
                    "from": {"id": 8000},
                },
            },
        },
    ]

    assert poller.process_updates(updates) == 43
    event = queue.lease_next()
    assert event["payload"] == {
        "schema_version": 1,
        "event": "telegram_reply",
        "chat_id": "-100123",
        "message_id": "501",
        "original_message_id": "400",
        "sender_id": "7001",
        "approval_candidate": False,
    }
    assert queue.get_update_offset() == 43


def test_poll_batch_commits_events_and_offset_as_one_unit(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    updates = [{"update_id": 8}, {"update_id": 9}]
    event = {
        "chat_id": "-100123",
        "message_id": "77",
        "event": "telegram_reply",
    }

    assert queue.commit_poll_batch(updates, [event]) == 10
    assert queue.commit_poll_batch(updates, [event]) == 10
    assert queue.pending_count() == 1
    assert queue.get_update_offset() == 10


def test_empty_poll_does_not_change_offset(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    assert queue.commit_poll_batch([], []) == 0
    assert queue.get_update_offset() == 0


def test_poller_sends_chatgpt_decision_as_reply_and_marks_outbox_sent(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    created = queue.create_approval_request(
        request_id="b" * 32,
        mission_id="mission-poller",
        tool_name="run_tests",
        details={"profile": "unit"},
        timeout_seconds=30,
    )
    assert queue.record_approval_notification("b" * 32, "-100123", "777")
    assert queue.queue_chatgpt_approval_reply(
        "b" * 32, created["payload_hash"], "rejected"
    )
    poller = TelegramReplyPoller("unused", queue, "-100123", 9001)
    sent = []

    def fake_send(chat_id, reply_to_message_id, text):
        sent.append((chat_id, reply_to_message_id, text))
        return "778"

    poller._send_message = fake_send
    assert poller.flush_outbox() == 1
    assert sent == [(
        "-100123",
        "777",
        f"/ilan_reject@IlanForChatBot {'b' * 32} {created['payload_hash']}",
    )]
    assert queue.pending_telegram_outbox() == []



def test_user_decision_cancels_unsent_chatgpt_reply_before_poller_flush(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    request_id = "c" * 32
    created = queue.create_approval_request(
        request_id=request_id,
        mission_id="mission-racing-decisions",
        tool_name="run_tests",
        details={"profile": "unit"},
        timeout_seconds=30,
    )
    assert queue.record_approval_notification(request_id, "-100123", "777")
    assert queue.queue_chatgpt_approval_reply(
        request_id, created["payload_hash"], "approved"
    )

    # Firefox wins before the Tower poller has sent ChatGPT's queued reply.
    assert queue.decide_approval(
        request_id, created["payload_hash"], "rejected"
    )
    assert queue.pending_telegram_outbox() == []

    poller = TelegramReplyPoller("unused", queue, "-100123", 9001)
    sent = []
    poller._send_message = lambda *args: sent.append(args) or "778"

    assert poller.flush_outbox() == 0
    assert sent == []
    assert queue.get_approval_request(request_id)["status"] == "rejected"
    assert queue.get_approval_request(request_id)["decision_source"] == "user"


def test_poller_does_not_duplicate_immediate_approval_packet_events(tmp_path):
    queue = EventQueue(tmp_path / "events.db")
    poller = TelegramReplyPoller("unused", queue, "-100123", 9001)
    update = {
        "update_id": 50,
        "message": {
            "message_id": 600,
            "chat": {"id": -100123},
            "from": {"id": 8001},
            "reply_to_message": {
                "message_id": 500,
                "from": {"id": 9001},
            },
            "text": "ILAN APPROVAL REQUEST\\nRequest ID: secret-request-data",
        },
    }

    assert poller.process_updates([update]) == 51
    assert queue.lease_next() is None
    assert queue.get_update_offset() == 51


def test_poll_error_logging_exposes_status_and_redacts_bot_token(caplog):
    token = "123456:secret-token"
    poller = TelegramReplyPoller(token, EventQueue(":memory:"), "-100123", 9001)

    poller._log_api_error(
        "polling",
        HTTPError(
            f"https://api.telegram.org/bot{token}/getUpdates",
            409, "Conflict", None, None,
        ),
    )
    assert "status=409" in caplog.text
    assert token not in caplog.text
    assert "/bot" not in caplog.text

    caplog.clear()
    poller._log_api_error("polling", URLError(f"connection reset {token}"))
    assert "network error" in caplog.text
    assert token not in caplog.text
