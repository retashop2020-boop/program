import json
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from core.approval_ipc import ApprovalIPCError, ApprovalQueueClient
from core.relay_server import RelayHTTPServer
from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue


@pytest.fixture
def approval_stack(tmp_path, monkeypatch):
    monkeypatch.setenv("ILAN_RELAY_TOKEN", "relay-test-secret")
    queue = EventQueue(tmp_path / "approval.sqlite3")
    server = RelayHTTPServer(
        ("127.0.0.1", 0),
        object(),
        approval_queue=queue,
    )
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    host, port = server.server_address
    client = ApprovalQueueClient(
        relay_url=f"http://{host}:{port}",
        relay_token="relay-test-secret",
        timeout=2,
    )
    try:
        yield client, queue, server
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.close()


def _decision(request, decision, message_id):
    return {
        "recognized": True,
        "valid": True,
        "request_id": request["request_id"],
        "payload_hash": request["payload_hash"],
        "decision": decision,
        "sender_id": "9226165876",
        "chat_id": "-1004416890064",
        "reply_to_message_id": "prompt-22",
        "message_id": message_id,
        "decision_source": "chatgpt_via_igor_bot",
    }


def test_authenticated_rpc_round_trip_preserves_request_hash_and_telegram_bindings(approval_stack):
    client, queue, _ = approval_stack
    created = client.create_approval_request(
        request_id="a" * 32,
        mission_id="mission-ipc",
        tool_name="apply_patch",
        details={"path": "sample.py", "diff": "+safe"},
        timeout_seconds=60,
        origin={"chat_id": "-1004416890064", "message_id": "origin-11"},
    )
    assert created["request_id"] == "a" * 32
    assert len(created["payload_hash"]) == 64
    assert client.has_pending_approvals() is True
    assert client.enqueue_approval_request_event("a" * 32) is True
    assert client.record_approval_header("a" * 32, "-1004416890064", "header-12") is True
    assert client.record_approval_notification(
        "a" * 32, "-1004416890064", "prompt-12", "header-12"
    ) is True
    request = client.get_approval_request("a" * 32)
    assert request["payload_hash"] == created["payload_hash"]
    assert request["status"] == "pending"
    assert request["origin_message_id"] == "origin-11"
    assert client.pending_approvals()[0]["request_id"] == "a" * 32



def test_transport_delivery_deadline_is_independent_over_authenticated_ipc(approval_stack):
    client, queue, _ = approval_stack
    created = client.create_approval_request(
        request_id="c" * 32,
        mission_id="mission-transport-deadline",
        tool_name="approval_transport_test",
        details={"operation": "NO-OP"},
        timeout_seconds=1,
        delivery_timeout_seconds=90,
        origin={"chat_id": "-1004416890064", "message_id": "origin-30"},
    )
    with queue._connect() as db:
        db.execute(
            "UPDATE approval_requests SET expires_at = 0 WHERE request_id = ?",
            (created["request_id"],),
        )
    request = client.get_approval_request(created["request_id"])
    assert request["status"] == "pending"
    assert request["delivery_expires_at"] > request["expires_at"]
    assert client.has_pending_approvals() is True


def test_chatgpt_message_observed_receipt_is_readable_over_authenticated_ipc(approval_stack):
    client, queue, _ = approval_stack
    created = client.create_approval_request(
        request_id="d" * 32,
        mission_id="mission-delivery-receipt",
        tool_name="approval_transport_test",
        details={"operation": "transport receipt"},
        timeout_seconds=60,
        origin={"chat_id": "-1004416890064", "message_id": "origin-31"},
    )
    event = queue.lease_next()
    assert event is not None
    assert event["payload"]["approval_packet"]["request_id"] == created["request_id"]
    assert queue.ack(
        event["id"],
        event["lease_token"],
        outcome="chatgpt_message_observed",
        detail="Exact user-side trigger observed in ChatGPT",
    ) is True

    receipt = client.get_approval_delivery_receipt(created["request_id"])
    assert receipt["destination"] == "chatgpt"
    assert receipt["outcome"] == "chatgpt_message_observed"
    assert receipt["detail"] == "Exact user-side trigger observed in ChatGPT"
    assert client.get_approval_delivery_receipt("d" * 32, "extension") is None


def test_approval_receipt_rpc_rejects_unknown_destination(approval_stack):
    client, _, _ = approval_stack
    with pytest.raises(ValueError, match="INVALID_DESTINATION"):
        client.get_approval_delivery_receipt("e" * 32, "telegram")



def test_first_valid_telegram_decision_wins_inside_windows_sqlite_transaction(approval_stack):
    client, queue, _ = approval_stack
    created = client.create_approval_request(
        request_id="b" * 32,
        mission_id="mission-first-wins",
        tool_name="run_tests",
        details={"profile": "unit"},
        timeout_seconds=60,
        origin={"chat_id": "-1004416890064", "message_id": "origin-21"},
    )
    client.record_approval_notification("b" * 32, "-1004416890064", "prompt-22")
    assert client.enqueue_approval_decision(_decision(
        {"request_id": "b" * 32, "payload_hash": "0" * 64}, "rejected", "bad-hash"
    )) is False
    assert client.enqueue_approval_decision(_decision(created, "approved", "decision-1")) is True
    assert client.enqueue_approval_decision(_decision(created, "rejected", "decision-2")) is True

    processed = queue.process_pending_approval_decisions()
    assert processed == {"accepted": 1, "rejected": 0, "ignored": 1}
    request = client.get_approval_request("b" * 32)
    assert request["status"] == "approved"
    assert request["decision_source"] == "chatgpt_via_igor_bot"


def test_approval_rpc_rejects_missing_or_wrong_relay_token(approval_stack):
    client, _, server = approval_stack
    host, port = server.server_address
    request = Request(
        f"http://{host}:{port}/__relay/approval/has_pending_approvals",
        data=b'{"arguments":{}}',
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(HTTPError) as error:
        urlopen(request, timeout=2)
    assert error.value.code == 401
    assert json.loads(error.value.read())["error"] == "RELAY_AUTH_FAILED"


def test_approval_rpc_rejects_invalid_arguments_before_touching_sqlite(approval_stack):
    client, queue, server = approval_stack
    host, port = server.server_address
    request = Request(
        f"http://{host}:{port}/__relay/approval/create_approval_request",
        data=json.dumps({"arguments": {"request_id": "bad"}}).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Relay-Token": "relay-test-secret",
        },
        method="POST",
    )
    with pytest.raises(HTTPError) as error:
        urlopen(request, timeout=2)
    assert error.value.code == 400
    payload = json.loads(error.value.read())
    assert payload == {
        "error": "INVALID_APPROVAL_RPC_ARGUMENTS",
        "operation": "create_approval_request",
        "reason": "INVALID_ARGUMENT_FIELDS",
    }
    assert client.has_pending_approvals() is False


def test_approval_rpc_fails_closed_when_relay_has_no_approval_store(monkeypatch):
    monkeypatch.setenv("ILAN_RELAY_TOKEN", "relay-test-secret")
    server = RelayHTTPServer(("127.0.0.1", 0), object())
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    host, port = server.server_address
    client = ApprovalQueueClient(
        relay_url=f"http://{host}:{port}",
        relay_token="relay-test-secret",
        timeout=2,
    )
    try:
        with pytest.raises(ApprovalIPCError, match="APPROVAL_STORE_UNAVAILABLE"):
            client.has_pending_approvals()
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.close()


def test_wsl_runtime_and_noop_sources_do_not_open_approval_sqlite():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    sources = [
        root / "main.py",
        root / "core" / "approval_broker.py",
        root / "tools" / "telegram_approval_noop_test.py",
        root / "telegram_infrastructure" / "poller.py",
    ]
    for path in sources:
        source = path.read_text(encoding="utf-8")
        assert "ILAN_APPROVAL_DB" not in source
        assert "windows.TelegramReplyWatcher.bridge.event_queue" not in source
        assert "sqlite3.connect" not in source

    orchestrator = (root / "windows" / "IlanOrchestrator.ps1").read_text(encoding="utf-8")
    noop_wrapper = (root / "windows" / "run_telegram_approval_noop_test.ps1").read_text(encoding="utf-8")
    assert "wslpath" not in orchestrator
    assert "wslpath" not in noop_wrapper
    assert "$env:WSLENV -split ':'" in orchestrator
    assert ") -join ':'" in orchestrator
    assert "'ILAN_APPROVAL_DB/u'" not in noop_wrapper
    assert "'ILAN_RELAY_TOKEN/u'" in noop_wrapper


def test_windows_relay_runner_owns_the_existing_native_host_database(monkeypatch, tmp_path):
    import core.windows_relay_runner as runner

    database = tmp_path / "events.sqlite3"
    created = {}

    class FakeQueue:
        def __init__(self, path):
            created["path"] = path

    monkeypatch.setattr(runner, "default_database_path", lambda: database)
    monkeypatch.setattr(runner, "EventQueue", FakeQueue)
    server = runner.build_server(
        config=SimpleNamespace(bind_host="127.0.0.1", port=0),
        session_manager=object(),
        on_shutdown_requested=None,
    )
    try:
        assert created["path"] == database
        assert isinstance(server.approval_queue, FakeQueue)
    finally:
        server.close()
