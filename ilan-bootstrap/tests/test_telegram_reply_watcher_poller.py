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
    ]

    assert poller.process_updates(updates) == 42
    event = queue.lease_next()
    assert event["payload"] == {
        "schema_version": 1,
        "event": "telegram_reply",
        "chat_id": "-100123",
        "message_id": "501",
        "original_message_id": "400",
        "sender_id": "7001",
    }
    assert queue.get_update_offset() == 42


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
