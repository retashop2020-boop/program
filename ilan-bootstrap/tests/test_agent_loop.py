import pytest

from agent.loop import AgentLoop
from model.openrouter import OpenRouterError


class FakeRegistry:
    def definitions(self):
        return [{"type": "function", "function": {"name": "fake_tool"}}]


class FakeDispatcher:
    def __init__(self):
        self.calls = []

    def execute(self, name, arguments, *, direct_patch_authorized=False):
        self.calls.append((name, arguments, direct_patch_authorized))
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
    assert dispatcher.calls[0][2] is False
    assert len(model.responses) == 1


def test_all_tool_calls_are_executed_in_one_model_turn():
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

    agent = AgentLoop(model, FakeRegistry(), dispatcher)

    result = agent.run("Use two tools")

    assert len(model.calls) == 1
    assert len(dispatcher.calls) == 2
    assert "call-1" in result
    assert "call-2" in result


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

def test_list_files_normalizes_missing_and_empty_path():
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

    assert dispatcher.calls == [
        ("list_files", {"path": "."}, False),
        ("list_files", {"path": "."}, False),
    ]


def test_direct_patch_authorization_is_passed_only_for_patch_tool():
    model = FakeModel([
        make_response({
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "function": {
                        "name": "apply_patch",
                        "arguments": '{"path":"x.py"}',
                    },
                },
                {
                    "id": "call-2",
                    "function": {
                        "name": "fake_tool",
                        "arguments": '{}',
                    },
                },
            ],
        }),
    ])
    dispatcher = FakeDispatcher()
    agent = AgentLoop(model, FakeRegistry(), dispatcher)

    agent.run("Change file", direct_patch_authorized=True)

    assert dispatcher.calls[0] == (
        "apply_patch",
        {"path": "x.py"},
        True,
    )
    assert dispatcher.calls[1] == ("fake_tool", {}, False)


def test_patch_authorization_defaults_to_normal_mode():
    model = FakeModel([
        make_response({
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call-1",
                "function": {
                    "name": "apply_patch",
                    "arguments": '{"direct_patch_authorized":true}',
                },
            }],
        }),
    ])
    dispatcher = FakeDispatcher()

    AgentLoop(model, FakeRegistry(), dispatcher).run("Change file")

    assert dispatcher.calls == [
        ("apply_patch", {"direct_patch_authorized": True}, False)
    ]


def test_requested_tool_is_executed_when_model_selects_it():
    model = FakeModel([
        make_response({
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call-1",
                "function": {
                    "name": "apply_patch",
                    "arguments": "{}",
                },
            }],
        }),
    ])
    dispatcher = FakeDispatcher()
    agent = AgentLoop(model, FakeRegistry(), dispatcher)

    agent.run("Change file", requested_tool="apply_patch")

    assert len(model.calls) == 1
    assert len(model.calls[0]["tools"]) == 1
    assert dispatcher.calls == [("apply_patch", {}, False)]
    assert "explicitly requested the apply_patch tool" in model.calls[0]["messages"][1]["content"]


def test_wrong_tool_selection_is_logged_and_never_executed(capsys):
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
    ])
    dispatcher = FakeDispatcher()
    agent = AgentLoop(model, FakeRegistry(), dispatcher)

    result = agent.run("Change file", requested_tool="apply_patch")

    captured = capsys.readouterr()
    assert "tool_selection_mismatch" in captured.err
    assert "requested=apply_patch selected=fake_tool executed=none" in captured.err
    assert "model selected 'fake_tool'" in result
    assert dispatcher.calls == []
    assert len(model.calls) == 1


def test_text_only_response_to_explicit_tool_request_is_logged_and_rejected(capsys):
    model = FakeModel([
        make_response({
            "role": "assistant",
            "content": "I cannot select that tool.",
        }),
    ])
    dispatcher = FakeDispatcher()
    agent = AgentLoop(model, FakeRegistry(), dispatcher)

    result = agent.run("Change file", requested_tool="apply_patch")

    captured = capsys.readouterr()
    assert "tool_selection_mismatch" in captured.err
    assert "requested=apply_patch selected=none executed=none" in captured.err
    assert "I cannot select that tool." in result
    assert dispatcher.calls == []
    assert len(model.calls) == 1


def test_multiple_tool_calls_for_explicit_request_are_all_rejected(capsys):
    model = FakeModel([
        make_response({
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "function": {
                        "name": "apply_patch",
                        "arguments": "{}",
                    },
                },
                {
                    "id": "call-2",
                    "function": {
                        "name": "fake_tool",
                        "arguments": "{}",
                    },
                },
            ],
        }),
    ])
    dispatcher = FakeDispatcher()
    agent = AgentLoop(model, FakeRegistry(), dispatcher)

    agent.run("Change file", requested_tool="apply_patch")

    captured = capsys.readouterr()
    assert "selected=apply_patch,fake_tool executed=none" in captured.err
    assert dispatcher.calls == []
    assert len(model.calls) == 1
