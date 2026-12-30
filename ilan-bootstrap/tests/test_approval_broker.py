import threading
import time

from core.approval_broker import ApprovalBroker
from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue


def wait_for_pending(queue):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        items = queue.pending_approvals()
        if items:
            return items[0]
        time.sleep(0.01)
    raise AssertionError('approval request was not queued')


def test_approval_round_trip_is_bound_to_exact_request(tmp_path):
    queue = EventQueue(tmp_path / 'events.sqlite3')
    broker = ApprovalBroker(queue, timeout_seconds=3, poll_interval=0.01)
    result = []
    worker = threading.Thread(target=lambda: result.append(broker.request(
        mission_id='mission-123', tool_name='apply_patch',
        details={'path': 'sample.py', 'diff': '+approved'},
        origin={'chat_id': '-1004416890064', 'message_id': '321', 'sender_id': '9226165876'},
    )))
    worker.start()
    request = wait_for_pending(queue)
    assert request['mission_id'] == 'mission-123'
    assert request['tool_name'] == 'apply_patch'
    assert request['details']['path'] == 'sample.py'
    assert request['origin_chat_id'] == '-1004416890064'
    assert request['origin_message_id'] == '321'
    assert queue.decide_approval(request['request_id'], request['payload_hash'], 'approved')
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert result == [True]


def test_wrong_hash_cannot_approve_request(tmp_path):
    queue = EventQueue(tmp_path / 'events.sqlite3')
    broker = ApprovalBroker(queue, timeout_seconds=2, poll_interval=0.01)
    result = []
    worker = threading.Thread(target=lambda: result.append(broker.request(
        mission_id='mission-456', tool_name='run_tests', details={'profile': 'unit'},
    )))
    worker.start()
    request = wait_for_pending(queue)
    assert not queue.decide_approval(request['request_id'], 'wrong-hash', 'approved')
    assert queue.decide_approval(request['request_id'], request['payload_hash'], 'rejected')
    worker.join(timeout=2)
    assert result == [False]


def test_expired_request_is_not_approvable(tmp_path):
    queue = EventQueue(tmp_path / 'events.sqlite3')
    broker = ApprovalBroker(queue, timeout_seconds=1, poll_interval=0.01)
    result = []
    worker = threading.Thread(target=lambda: result.append(broker.request(
        mission_id='mission-expired', tool_name='apply_patch', details={'path': 'sample.py'},
    )))
    worker.start()
    request = wait_for_pending(queue)
    worker.join(timeout=2)
    assert result == [False]
    assert not queue.decide_approval(request['request_id'], request['payload_hash'], 'approved')


def test_native_host_and_ilan_share_approval_database(tmp_path):
    database = tmp_path / "shared-events.sqlite3"
    ilan_queue = EventQueue(database)
    native_queue = EventQueue(database)
    broker = ApprovalBroker(ilan_queue, timeout_seconds=3, poll_interval=0.01)
    from windows.TelegramReplyWatcher.bridge.native_host import NativeHost

    host = NativeHost(native_queue)
    result = []
    worker = threading.Thread(target=lambda: result.append(broker.request(
        mission_id="mission-shared", tool_name="apply_patch",
        details={"path": "module.py", "diff": "+shared"},
    )))
    worker.start()
    request = wait_for_pending(native_queue)
    response = host.handle({
        "command": "decide_approval",
        "request_id": request["request_id"],
        "payload_hash": request["payload_hash"],
        "decision": "approved",
    })
    worker.join(timeout=2)

    assert response == {"ok": True, "accepted": True}
    assert result == [True]


def test_approval_digest_binds_mission_and_tool(tmp_path):
    queue = EventQueue(tmp_path / "events.sqlite3")
    first = queue.create_approval_request(
        request_id="r1", mission_id="mission-a", tool_name="apply_patch",
        details={"same": "details"}, timeout_seconds=30,
    )
    second = queue.create_approval_request(
        request_id="r2", mission_id="mission-b", tool_name="run_tests",
        details={"same": "details"}, timeout_seconds=30,
    )
    assert first["payload_hash"] != second["payload_hash"]



def test_chatgpt_packet_is_queued_before_telegram_notification_finishes(tmp_path):
    queue = EventQueue(tmp_path / "events.sqlite3")
    notifier_entered = threading.Event()
    release_notifier = threading.Event()

    def notifier(_approval):
        notifier_entered.set()
        assert release_notifier.wait(timeout=2)
        return {"chat_id": "-1004416890064", "message_id": "prompt-9", "header_message_id": "header-8"}

    broker = ApprovalBroker(queue, timeout_seconds=3, poll_interval=0.01, notifier=notifier)
    result = []
    worker = threading.Thread(target=lambda: result.append(broker.request(
        mission_id="mission-parallel",
        tool_name="apply_patch",
        details={"path": "sample.py"},
        origin={"chat_id": "-1004416890064", "message_id": "origin-7"},
    )))
    worker.start()
    assert notifier_entered.wait(timeout=2)
    event = queue.lease_next()
    assert event is not None
    packet = event["payload"]["approval_packet"]
    assert packet["mission_id"] == "mission-parallel"
    assert packet["telegram"]["bindings_pending"] is True
    assert queue.record_approval_delivery_receipt(
        packet["request_id"], "extension", "extension_displayed"
    )
    release_notifier.set()
    assert queue.decide_approval(packet["request_id"], packet["payload_hash"], "approved")
    worker.join(timeout=2)
    assert result == [True]
