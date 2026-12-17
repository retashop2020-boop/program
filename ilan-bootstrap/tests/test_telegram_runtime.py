import threading

from telegram_infrastructure import TelegramEvent, TelegramRuntime


class FakeAgent:
    def __init__(self):
        self.messages = []

    def run(self, message):
        self.messages.append(message)
        return "controlled response"


def build_runtime(tmp_path, *, ready, lock=None):
    agent = FakeAgent()
    runtime = TelegramRuntime(
        agent=agent,
        token="telegram-test-token",
        relay_url="http://127.0.0.1:18765",
        relay_token="relay-test-token",
        database=tmp_path / "telegram.sqlite3",
        allowed_sender_id="9226165876",
        allowed_chat_id="-1004416890064",
        mission_lock=lock or threading.Lock(),
        relay_ready=lambda: ready["value"],
        poll_timeout=0,
        transport=lambda _url, _data, _timeout: b'{"ok":true,"result":[]}',
    )
    return runtime, agent


def enqueue_message(runtime):
    event = TelegramEvent(
        chat_id="-1004416890064",
        message_id="501",
        sender_id="9226165876",
        text="run the controlled mission",
    )
    assert runtime.queue.enqueue(event.to_dict())


def test_worker_leaves_message_queued_until_relay_is_ready(tmp_path):
    ready = {"value": False}
    runtime, agent = build_runtime(tmp_path, ready=ready)
    enqueue_message(runtime)

    assert runtime.process_one_if_ready() is None
    assert runtime.queue.count() == 1
    assert agent.messages == []

    ready["value"] = True
    result = runtime.process_one_if_ready()

    assert result["status"] == "processed"
    assert agent.messages == ["run the controlled mission"]
    assert runtime.queue.count() == 0


def test_worker_does_not_claim_message_while_cli_mission_owns_agent(tmp_path):
    ready = {"value": True}
    mission_lock = threading.Lock()
    runtime, agent = build_runtime(tmp_path, ready=ready, lock=mission_lock)
    enqueue_message(runtime)

    mission_lock.acquire()
    try:
        assert runtime.process_one_if_ready() is None
        assert runtime.queue.count() == 1
        assert agent.messages == []
    finally:
        mission_lock.release()

    result = runtime.process_one_if_ready()
    assert result["status"] == "processed"
    assert runtime.queue.count() == 0
