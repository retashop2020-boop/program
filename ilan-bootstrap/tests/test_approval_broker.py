from core.approval_broker import ApprovalBroker


def test_approval_is_bound_to_exact_payload_and_single_use():
    broker = ApprovalBroker()
    item = broker.create("apply_patch", "Update file", {"path": "a.py", "diff": "+x"})
    assert broker.pending() == [item]
    assert not broker.decide(item["request_id"], "wrong-digest", "approve")
    assert broker.decide(item["request_id"], item["digest"], "approve")
    assert broker.result(item["request_id"])["status"] == "approved"
    assert not broker.decide(item["request_id"], item["digest"], "reject")


def test_reject_is_a_terminal_decision():
    broker = ApprovalBroker()
    item = broker.create("run_tests", "Run tests", {"profile": "unit"})
    assert broker.decide(item["request_id"], item["digest"], "reject")
    assert broker.result(item["request_id"])["status"] == "rejected"
    assert broker.pending() == []


def test_expired_request_cannot_be_approved():
    now = [100.0]
    broker = ApprovalBroker(clock=lambda: now[0])
    item = broker.create("run_tests", "Run tests", {}, ttl=2)
    now[0] = 103.0
    assert broker.result(item["request_id"])["status"] == "expired"
    assert not broker.decide(item["request_id"], item["digest"], "approve")


def test_request_validation_and_pending_limit():
    broker = ApprovalBroker(max_pending=1)
    broker.create("apply_patch", "Patch", {})
    import pytest
    with pytest.raises(RuntimeError):
        broker.create("run_tests", "Tests", {})
    with pytest.raises(ValueError):
        broker.create("run_tests", "Tests", [], ttl=30)
