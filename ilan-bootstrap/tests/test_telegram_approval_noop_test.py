from pathlib import Path

from tools.telegram_approval_noop_test import (
    TEST_DETAILS,
    TEST_MISSION_PREFIX,
    TEST_TOOL_NAME,
    run_noop_approval_transport_test,
)
from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue


CHAT_ID = "-1004416890064"
SENDER_ID = "9226165876"
TOKEN = "test-token"


class FakeNotifier:
    def __init__(self, **kwargs):
        self.chat_id = str(kwargs["chat_id"])
        self.notice = None

    def __call__(self, notice):
        self.notice = notice
        assert notice["on_header_sent"](self.chat_id, "header-699")
        return {
            "chat_id": self.chat_id,
            "message_id": "prompt-700",
            "header_message_id": "header-699",
        }


class FakeDeliveryQueue:
    def __init__(self, database, *, deliver=True):
        self.store = EventQueue(database)
        self.deliver = deliver
        self.delivery_attempted = False
        self.packet = None

    def __getattr__(self, name):
        return getattr(self.store, name)

    def get_approval_delivery_receipt(self, request_id, destination="chatgpt"):
        if self.deliver and not self.delivery_attempted:
            self.delivery_attempted = True
            event = self.store.lease_next()
            assert event is not None
            assert event["payload"]["approval_candidate"] is True
            self.packet = event["payload"]["approval_packet"]
            assert self.packet["request_id"] == request_id
            assert self.packet["transport_only"] is True
            assert len(self.packet["payload_hash"]) == 64
            assert self.store.ack(
                event["id"],
                event["lease_token"],
                outcome="chatgpt_message_observed",
                detail="Exact NO-OP trigger observed in active ChatGPT conversation",
            )
        return self.store.get_approval_delivery_receipt(request_id, destination)


def _environment():
    return {
        "ILAN_TELEGRAM_BOT_TOKEN": TOKEN,
        "ILAN_RELAY_TOKEN": "relay-test-token",
        "ILAN_TELEGRAM_ALLOWED_CHAT_ID": CHAT_ID,
        "ILAN_TELEGRAM_ALLOWED_SENDER_ID": SENDER_ID,
        "ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS": "30",
        "ILAN_TELEGRAM_ORIGIN_MESSAGE_ID": "699",
    }


def test_noop_transport_succeeds_on_chatgpt_message_receipt_without_telegram_decision(tmp_path):
    approval_db = tmp_path / "approval.sqlite3"
    queue_instances = []
    notifier_instances = []

    def queue_factory():
        item = FakeDeliveryQueue(approval_db)
        queue_instances.append(item)
        return item

    def notifier_factory(**kwargs):
        item = FakeNotifier(**kwargs)
        notifier_instances.append(item)
        return item

    result = run_noop_approval_transport_test(
        environ=_environment(),
        approval_queue_factory=queue_factory,
        notifier_factory=notifier_factory,
        emit=lambda _message: None,
    )

    assert result["status"] == "delivered"
    request = EventQueue(approval_db).get_approval_request(result["request_id"])
    assert request["tool_name"] == TEST_TOOL_NAME
    assert request["mission_id"].startswith(TEST_MISSION_PREFIX)
    assert request["details"] == TEST_DETAILS
    assert request["status"] == "expired"
    assert request["decision_source"] is None
    assert request["origin_chat_id"] == CHAT_ID
    assert request["origin_message_id"] == "699"
    assert notifier_instances[0].notice["payload_hash"] == request["payload_hash"]
    assert notifier_instances[0].notice["origin_chat_id"] == CHAT_ID
    assert notifier_instances[0].notice["origin_message_id"] == "699"
    assert queue_instances[0].packet["transport_only"] is True
    assert queue_instances[0].packet["request_id"] == result["request_id"]
    receipt = EventQueue(approval_db).get_approval_delivery_receipt(result["request_id"])
    assert receipt["outcome"] == "chatgpt_message_observed"
    assert EventQueue(approval_db).pending_count() == 0
    with EventQueue(approval_db)._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM approval_decisions").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM chatgpt_approval_decisions").fetchone()[0] == 0


def test_noop_transport_expires_when_chatgpt_receipt_never_arrives(tmp_path):
    approval_db = tmp_path / "approval.sqlite3"
    queue = FakeDeliveryQueue(approval_db, deliver=False)
    ticks = {"now": 0}

    def clock():
        return ticks["now"]

    def sleep(seconds):
        ticks["now"] += seconds

    env = _environment()
    env["ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS"] = "15"
    result = run_noop_approval_transport_test(
        environ=env,
        approval_queue_factory=lambda: queue,
        notifier_factory=FakeNotifier,
        clock=clock,
        sleep=sleep,
        emit=lambda _message: None,
    )

    assert result["status"] == "expired"
    assert EventQueue(approval_db).get_approval_delivery_receipt(result["request_id"]) is None
    assert EventQueue(approval_db).get_approval_request(result["request_id"])["decision_source"] is None


def test_noop_transport_ignores_expired_approval_history(tmp_path):
    approval_db = tmp_path / "approval.sqlite3"
    queue = EventQueue(approval_db)
    queue.create_approval_request(
        request_id="b" * 32,
        mission_id="expired-history",
        tool_name="approval_transport_test",
        details={"operation": "old NO-OP"},
        timeout_seconds=60,
    )
    with queue._connect() as db:
        db.execute(
            "UPDATE approval_requests SET status = 'expired' WHERE request_id = ?",
            ("b" * 32,),
        )

    active_queue = FakeDeliveryQueue(approval_db)
    result = run_noop_approval_transport_test(
        environ=_environment(),
        approval_queue_factory=lambda: active_queue,
        notifier_factory=FakeNotifier,
        emit=lambda _message: None,
    )

    assert result["status"] == "delivered"
    history = EventQueue(approval_db).pending_approvals()
    assert any(item["request_id"] == "b" * 32 and item["status"] == "expired" for item in history)


def test_noop_transport_refuses_to_mix_with_an_existing_pending_approval(tmp_path):
    approval_db = tmp_path / "approval.sqlite3"
    queue = EventQueue(approval_db)
    queue.create_approval_request(
        request_id="a" * 32,
        mission_id="existing-mission",
        tool_name="apply_patch",
        details={"path": "protected.py"},
        timeout_seconds=60,
    )
    try:
        run_noop_approval_transport_test(
            environ=_environment(),
            approval_queue_factory=lambda: queue,
            notifier_factory=FakeNotifier,
            emit=lambda _message: None,
        )
    except RuntimeError as exc:
        assert "already pending" in str(exc)
    else:
        raise AssertionError("The NO-OP test must not mix with another approval")


def test_noop_transport_requires_telegram_and_relay_credentials():
    try:
        run_noop_approval_transport_test(environ={})
    except RuntimeError as exc:
        assert "required" in str(exc)
    else:
        raise AssertionError("Missing credentials must fail closed")


def test_noop_powershell_wrapper_preserves_token_and_uses_wslenv_colons():
    wrapper = (
        Path(__file__).resolve().parents[1]
        / "windows"
        / "run_telegram_approval_noop_test.ps1"
    )
    source = wrapper.read_text(encoding="utf-8")

    assert "$env:WSLENV -split ':'" in source
    assert ") -join ':'" in source
    assert "'ILAN_TELEGRAM_BOT_TOKEN/u'" in source
    assert "'ILAN_APPROVAL_DB/u'" not in source
    assert "wslpath" not in source
    assert "Initialize-IlanTokenEnvironment" in source
    assert "'ILAN_RELAY_TOKEN/u'" in source
    assert "'ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS/u'" in source
    assert "'ILAN_TELEGRAM_ORIGIN_MESSAGE_ID/u'" in source
    assert "$OriginMessageId" in source


def test_noop_transport_requires_igor_origin_message_id():
    env = {
        "ILAN_TELEGRAM_BOT_TOKEN": TOKEN,
        "ILAN_RELAY_TOKEN": "relay-test-token",
    }
    try:
        run_noop_approval_transport_test(environ=env)
    except RuntimeError as exc:
        assert "origin message ID" in str(exc)
    else:
        raise AssertionError("The NO-OP test must require an Igor Bot origin message")


def test_noop_transport_does_not_poll_for_or_create_telegram_decisions():
    source = (
        Path(__file__).resolve().parents[1]
        / "tools"
        / "telegram_approval_noop_test.py"
    ).read_text(encoding="utf-8")
    assert "TelegramBotPoller" not in source
    assert "TelegramApprovalCommandParser" not in source
    assert "get_approval_delivery_receipt" in source
    assert 'receipt.get("outcome") == "chatgpt_message_observed"' in source
