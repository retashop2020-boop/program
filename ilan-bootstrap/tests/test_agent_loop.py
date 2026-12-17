import pytest

from agent.loop import AgentLoop
from model.openrouter import OpenRouterError
from core.mission_context import get_current_mission_id


class FakeRegistry:
    def definitions(self):
        return [{"type": "function", "function": {"name": "fake_tool"}}]


class FakeDispatcher:
    def __init__(self):
        self.calls = []
        self.mission_ids = []

    def execute(self, name, arguments):
        self.calls.append((name, arguments))
        self.mission_ids.append(get_current_mission_id())
        return {"value": "tool_result"}


class FakeModel:
    def __init__(self, responses=None, error=None):
        self.responses = list(responses or [])
        self.error = error
        self.calls = []

    def chat(self, messages, tools=None):
        self.calls.append({"messages": messages, "tools": tools})

        if self.error:
            raise self.error

        if not self.responses:
            raise AssertionError("Unexpected model call")

        return self.responses.pop(0)


def make_response(message):
    return {"choices": [{"message": message}]}


def test_normal_response_uses_one_model_call():
    model = FakeModel([
        make_response({"role": "assistant", "content": "Hello"})
    ])
    dispatcher = FakeDispatcher()

    agent = AgentLoop(model, FakeRegistry(), dispatcher)

    result = agent.run("Say hello")

    assert result == "Hello"
    assert len(model.calls) == 1
    assert model.calls[0]["tools"] == FakeRegistry().definitions()
    assert dispatcher.calls == []


def test_tool_call_executes_without_second_model_call():
    model = FakeModel([
        make_response({
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call-1",
                "function": {
                    "name": "fake_tool",
                    "arguments": "{}",
                },
            }],
        }),
        make_response({
            "role": "assistant",
            "content": "This response must not be requested",
        }),
    ])
    dispatcher = FakeDispatcher()

    agent = AgentLoop(model, FakeRegistry(), dispatcher)

    result = agent.run("Use the tool")

    assert "fake_tool" in result
    assert "tool_result" in result
    assert len(model.calls) == 1
    assert len(dispatcher.calls) == 1
    assert dispatcher.calls[0][0] == "fake_tool"
    assert len(dispatcher.mission_ids) == 1 and dispatcher.mission_ids[0]
    assert len(model.responses) == 1


def test_only_first_tool_call_executes_per_mission():
    model = FakeModel([
        make_response({
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "function": {
                        "name": "fake_tool",
                        "arguments": "{}",
                    },
                },
                {
                    "id": "call-2",
                    "function": {
                        "name": "fake_tool",
                        "arguments": '{"second": true}',
                    },
                },
            ],
        }),
    ])
    dispatcher = FakeDispatcher()

    result = AgentLoop(model, FakeRegistry(), dispatcher).run("Use two tools")

    assert len(model.calls) == 1
    assert len(dispatcher.calls) == 1
    assert "call-1" in result
    assert "call-2" in result
    assert "ToolCallLimitExceeded" in result


def test_api_error_is_not_retried():
    rate_limit_error = OpenRouterError(
        "OpenRouter HTTP error 429: Rate limit exceeded"
    )
    model = FakeModel(error=rate_limit_error)
    dispatcher = FakeDispatcher()

    agent = AgentLoop(model, FakeRegistry(), dispatcher)

    with pytest.raises(OpenRouterError, match="429"):
        agent.run("Test rate limit")

    assert len(model.calls) == 1
    assert dispatcher.calls == []

def test_list_files_normalizes_missing_path_for_single_call():
    model = FakeModel([
        make_response({
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "function": {
                        "name": "list_files",
                        "arguments": "{}",
                    },
                },
                {
                    "id": "call-2",
                    "function": {
                        "name": "list_files",
                        "arguments": '{"path": ""}',
                    },
                },
            ],
        }),
    ])
    dispatcher = FakeDispatcher()

    AgentLoop(model, FakeRegistry(), dispatcher).run("List workspace files")

    assert dispatcher.calls == [("list_files", {"path": "."})]
