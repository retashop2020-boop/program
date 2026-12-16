from datetime import datetime, timedelta, timezone

import pytest

from approval_manager import (
    ApprovalManager,
    DuplicateDecisionError,
    ExecutionStateError,
    InvalidDecisionError,
    InvalidTransitionError,
    canonical_hash,
    canonical_json,
)


IGOR_ID = "9226165876"
CHAT_ID = "-1004416890064"


def future_expiry():
    return (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()


def make_manager(tmp_path):
    return ApprovalManager(
        tmp_path / "approvals.sqlite3",
        igor_sender_id=IGOR_ID,
        allowed_chat_id=CHAT_ID,
    )


def create_pending(manager):
    request = manager.create_request(
        conversation_id="mission-1",
        tool_name="patch_apply",
        tool_arguments={"path": "a.py", "changes": {"old_text": "x", "new_text": "y"}},
        preview="Replace x with y",
        expires_at=future_expiry(),
    )
    manager.transition_request(
        request["request_id"],
        expected_status="created",
        new_status="pending_delivery",
    )
    manager.mark_delivery_sent(
        request["request_id"], chat_id=CHAT_ID, message_id="100"
    )
    return manager.get_request(request["request_id"])


def test_canonical_json_ignores_object_key_order_and_preserves_array_order():
    first = {"path": "a.py", "changes": {"old_text": "x", "new_text": "y"}}
    second = {"changes": {"new_text": "y", "old_text": "x"}, "path": "a.py"}
    assert canonical_json(first) == canonical_json(second)
    assert canonical_hash(first) == canonical_hash(second)
    assert canonical_hash({"items": [1, 2]}) != canonical_hash({"items": [2, 1]})


def test_canonical_json_rejects_non_json_values():
    with pytest.raises(ValueError):
        canonical_json({"amount": float("nan")})
    with pytest.raises(TypeError):
        canonical_json({"amount": object()})
    with pytest.raises(TypeError):
        canonical_json({1: "not a JSON object key"})


def test_create_request_persists_payload_hash_and_audit_event(tmp_path):
    manager = make_manager(tmp_path)
    request = manager.create_request(
        conversation_id="mission-1",
        tool_name="run_tests",
        tool_arguments={"target": "tests"},
        preview="Run tests",
        expires_at=future_expiry(),
    )
    assert request["status"] == "created"
    assert request["tool_arguments"] == {"target": "tests"}
    assert len(request["arguments_hash"]) == 64
    assert manager.list_events(request["request_id"])[0]["event_type"] == "request_created"


def test_request_payload_is_immutable_in_database(tmp_path):
    manager = make_manager(tmp_path)
    request = manager.create_request(
        conversation_id="mission-1",
        tool_name="run_tests",
        tool_arguments={"target": "tests"},
        preview="Run tests",
        expires_at=future_expiry(),
    )
    with manager.database.transaction() as db:
        with pytest.raises(Exception):
            db.execute(
                "UPDATE approval_requests SET tool_name='other' WHERE request_id=?",
                (request["request_id"],),
            )


def test_delivery_and_igor_approval_are_bound_to_exact_request(tmp_path):
    manager = make_manager(tmp_path)
    request = create_pending(manager)
    decision_id = manager.record_decision(
        request["request_id"],
        sender_id=IGOR_ID,
        chat_id=CHAT_ID,
        message_id="101",
        reply_to_message_id="100",
        decision="approve",
        arguments_hash=request["arguments_hash"],
    )
    assert decision_id
    assert manager.get_request(request["request_id"])["status"] == "approved"


def test_wrong_sender_chat_reply_or_hash_is_rejected(tmp_path):
    cases = [
        {"sender_id": "172924761"},
        {"chat_id": "-100999"},
        {"reply_to_message_id": "999"},
        {"arguments_hash": "0" * 64},
    ]
    for index, override in enumerate(cases):
        manager = make_manager(tmp_path / str(index))
        request = create_pending(manager)
        values = {
            "sender_id": IGOR_ID,
            "chat_id": CHAT_ID,
            "message_id": "102",
            "reply_to_message_id": "100",
            "decision": "approve",
            "arguments_hash": request["arguments_hash"],
        }
        values.update(override)
        with pytest.raises(InvalidDecisionError):
            manager.record_decision(request["request_id"], **values)


def test_request_info_is_not_approval_and_final_decision_is_unique(tmp_path):
    manager = make_manager(tmp_path)
    request = create_pending(manager)
    manager.record_decision(
        request["request_id"], sender_id=IGOR_ID, chat_id=CHAT_ID,
        message_id="101", reply_to_message_id="100",
        decision="request_info", arguments_hash=request["arguments_hash"],
    )
    assert manager.get_request(request["request_id"])["status"] == "needs_information"
    with pytest.raises(InvalidTransitionError):
        manager.transition_request(
            request["request_id"],
            expected_status="needs_information",
            new_status="approved",
        )


def test_duplicate_telegram_decision_message_is_rejected(tmp_path):
    manager = make_manager(tmp_path)
    request = create_pending(manager)
    values = dict(
        sender_id=IGOR_ID, chat_id=CHAT_ID, message_id="101",
        reply_to_message_id="100", decision="approve",
        arguments_hash=request["arguments_hash"],
    )
    manager.record_decision(request["request_id"], **values)
    with pytest.raises(DuplicateDecisionError):
        manager.record_decision(request["request_id"], **values)


def test_execution_requires_approval_and_records_result(tmp_path):
    manager = make_manager(tmp_path)
    request = create_pending(manager)
    with pytest.raises(ExecutionStateError):
        manager.start_execution(request["request_id"])

    manager.record_decision(
        request["request_id"], sender_id=IGOR_ID, chat_id=CHAT_ID,
        message_id="101", reply_to_message_id="100",
        decision="approve", arguments_hash=request["arguments_hash"],
    )
    execution_id = manager.start_execution(request["request_id"])
    manager.finish_execution(execution_id, outcome="completed", result="ok")
    assert manager.get_request(request["request_id"])["status"] == "completed"


def test_interrupted_execution_requires_recovery_review(tmp_path):
    manager = make_manager(tmp_path)
    request = create_pending(manager)
    manager.record_decision(
        request["request_id"], sender_id=IGOR_ID, chat_id=CHAT_ID,
        message_id="101", reply_to_message_id="100",
        decision="approve", arguments_hash=request["arguments_hash"],
    )
    execution_id = manager.start_execution(request["request_id"])
    manager.finish_execution(execution_id, outcome="interrupted")
    assert manager.get_request(request["request_id"])["status"] == "interrupted"
    with manager.database.connection() as db:
        row = db.execute(
            "SELECT status, recovery_status FROM approval_executions WHERE execution_id=?",
            (execution_id,),
        ).fetchone()
    assert row["status"] == "recovery_required"
    assert row["recovery_status"] == "inspection_required"


def test_illegal_transition_is_rejected(tmp_path):
    manager = make_manager(tmp_path)
    request = manager.create_request(
        conversation_id="mission-1", tool_name="run_tests",
        tool_arguments={}, preview="Run tests", expires_at=future_expiry(),
    )
    with pytest.raises(InvalidTransitionError):
        manager.transition_request(
            request["request_id"],
            expected_status="created",
            new_status="completed",
        )
