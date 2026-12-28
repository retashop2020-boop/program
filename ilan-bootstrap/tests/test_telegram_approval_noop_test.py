import json
from pathlib import Path

from telegram_infrastructure.events import TelegramEvent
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


class FakePoller:
    packet = None

    def __init__(self, **kwargs):
        self.parser = kwargs["approval_command_parser"]
        self.queue = kwargs["approval_queue"]

    def poll_once(self):
        queued = self.queue.lease_next()
        assert queued is not None
        assert queued["payload"]["approval_candidate"] is True
        assert queued["payload"]["message_id"] == "699"
        # This fake poller inspects the atomically queued packet but does not
        # deliver it to ChatGPT. Leave it leased; only the browser content
        # script can issue an assistant_response_observed receipt.
        request = self.queue.pending_approvals()[0]
        type(self).packet = queued["payload"]["approval_packet"]
        assert type(self).packet["request_id"] == request["request_id"]
        assert type(self).packet["transport_only"] is True
        assert type(self).packet["request_id"] == request["request_id"]
        assert type(self).packet["payload_hash"] == request["payload_hash"]
        assert type(self).packet["telegram"]["header_message_id"] == "header-699"
        assert type(self).packet["telegram"]["final_prompt_message_id"] == "prompt-700"
        command_text = (
            f"/ilan_reject@IlanForChatBot {request['request_id']} "
            f"{request['payload_hash']}"
        )
        event = TelegramEvent(
            chat_id=CHAT_ID,
            message_id="701",
            sender_id=SENDER_ID,
            reply_to_message_id="prompt-700",
            text=command_text,
        )
        command = self.parser.parse(event)
        assert command["valid"] is True
        assert self.queue.enqueue_approval_decision(command)
        self.queue.process_pending_approval_decisions()
        return {"received": 1, "approval_decisions": 1}


def test_noop_transport_test_sends_fixed_request_and_waits_for_explicit_igor_reply(tmp_path):
    approval_db = tmp_path / "approval.sqlite3"
    telegram_db = tmp_path / "telegram.sqlite3"
    env = {
        "ILAN_TELEGRAM_BOT_TOKEN": TOKEN,
        "ILAN_RELAY_TOKEN": "relay-test-token",
        "ILAN_TELEGRAM_QUEUE_DB": str(telegram_db),
        "ILAN_TELEGRAM_ALLOWED_CHAT_ID": CHAT_ID,
        "ILAN_TELEGRAM_ALLOWED_SENDER_ID": SENDER_ID,
        "ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS": "30",
        "ILAN_TELEGRAM_ORIGIN_MESSAGE_ID": "699",
    }
    notifier_instances = []

    def notifier_factory(**kwargs):
        item = FakeNotifier(**kwargs)
        notifier_instances.append(item)
        return item

    result = run_noop_approval_transport_test(
        environ=env,
            approval_queue_factory=lambda: EventQueue(approval_db),
        notifier_factory=notifier_factory,
        poller_factory=FakePoller,
        emit=lambda _message: None,
    )

    assert result["status"] == "rejected"
    request = EventQueue(approval_db).get_approval_request(result["request_id"])
    assert request["tool_name"] == TEST_TOOL_NAME
    assert request["mission_id"].startswith(TEST_MISSION_PREFIX)
    assert request["details"] == TEST_DETAILS
    assert notifier_instances[0].notice["payload_hash"] == request["payload_hash"]
    assert request["origin_chat_id"] == CHAT_ID
    assert request["origin_message_id"] == "699"
    assert notifier_instances[0].notice["origin_chat_id"] == CHAT_ID
    assert notifier_instances[0].notice["origin_message_id"] == "699"
    assert FakePoller.packet["transport_only"] is True
    assert FakePoller.packet["request_id"] == result["request_id"]
    assert FakePoller.packet["payload_hash"] == request["payload_hash"]
    assert FakePoller.packet["telegram"]["header_message_id"] == "header-699"
    assert FakePoller.packet["telegram"]["final_prompt_message_id"] == "prompt-700"
    assert EventQueue(approval_db).get_approval_packet_for_event(
        CHAT_ID, "699", "wrong-header"
    ) is None


def test_noop_transport_test_ignores_expired_approval_history(tmp_path):
    approval_db = tmp_path / "approval.sqlite3"
    telegram_db = tmp_path / "telegram.sqlite3"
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

    env = {
        "ILAN_TELEGRAM_BOT_TOKEN": TOKEN,
        "ILAN_RELAY_TOKEN": "relay-test-token",
        "ILAN_TELEGRAM_QUEUE_DB": str(telegram_db),
        "ILAN_TELEGRAM_ALLOWED_CHAT_ID": CHAT_ID,
        "ILAN_TELEGRAM_ALLOWED_SENDER_ID": SENDER_ID,
        "ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS": "30",
        "ILAN_TELEGRAM_ORIGIN_MESSAGE_ID": "699",
    }
    result = run_noop_approval_transport_test(
        environ=env,
            approval_queue_factory=lambda: EventQueue(approval_db),
        notifier_factory=FakeNotifier,
        poller_factory=FakePoller,
        emit=lambda _message: None,
    )

    assert result["status"] == "rejected"
    history = EventQueue(approval_db).pending_approvals()
    assert any(item["request_id"] == "b" * 32 and item["status"] == "expired" for item in history)


def test_noop_transport_test_refuses_to_mix_with_an_existing_pending_approval(tmp_path):
    approval_db = tmp_path / "approval.sqlite3"
    queue = EventQueue(approval_db)
    queue.create_approval_request(
        request_id="a" * 32,
        mission_id="existing-mission",
        tool_name="apply_patch",
        details={"path": "protected.py"},
        timeout_seconds=60,
    )
    env = {
        "ILAN_TELEGRAM_BOT_TOKEN": TOKEN,
        "ILAN_RELAY_TOKEN": "relay-test-token",
        "ILAN_TELEGRAM_ORIGIN_MESSAGE_ID": "699",
    }

    try:
        run_noop_approval_transport_test(
            environ=env,
            approval_queue_factory=lambda: EventQueue(approval_db),
            notifier_factory=FakeNotifier,
            poller_factory=FakePoller,
            emit=lambda _message: None,
        )
    except RuntimeError as exc:
        assert "already pending" in str(exc)
    else:
        raise AssertionError("The NO-OP test must not mix with another approval")


def test_noop_transport_test_requires_telegram_and_relay_credentials():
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


def test_noop_transport_test_requires_igor_origin_message_id(tmp_path):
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
