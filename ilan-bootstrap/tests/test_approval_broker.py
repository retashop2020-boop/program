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
    )))
    worker.start()
    request = wait_for_pending(queue)
    assert request['mission_id'] == 'mission-123'
    assert request['tool_name'] == 'apply_patch'
    assert request['details']['path'] == 'sample.py'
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
