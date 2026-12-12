import pytest
from agent.loop import AgentLoop
from model.openrouter import OpenRouterError


class FakeRegistry:
    def __init__(self):
        self.tools = {
            "fake_tool": {"markers": {}},
            "other_tool": {"markers": {}},
            "patch_apply": {"markers": {}},
        }

    def definitions(self):
        return [
            {"type": "function", "function": {"name": name}}
            for name in self.tools
        ]

    def get(self, name):
        return self.tools[name]

    def get_marker(self, name, marker):
        return self.tools[name]["markers"][marker]


class FakeDispatcher:
    def __init__(self):
        self.calls = []

    def execute(self, name, arguments, *, marker=None, authorization=None):
        self.calls.append((name, arguments, marker, authorization or {}))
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


def response(message):
    return {"choices": [{"message": message}]}


def call(name="fake_tool", arguments="{}", call_id="call-1"):
    return {"id": call_id, "function": {"name": name, "arguments": arguments}}


def test_normal_response_uses_one_model_call():
    model = FakeModel([response({"role": "assistant", "content": "Hello"})])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run("Say hello")
    assert result == "Hello"
    assert len(model.calls) == 1
    assert model.calls[0]["tools"] == []
    assert dispatcher.calls == []


def test_one_tool_call_executes_without_second_model_call():
    model = FakeModel([response({"role": "assistant", "tool_calls": [call()]})])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run(
        "Use a tool", requested_tool="fake_tool"
    )
    assert "tool_result" in result
    assert len(model.calls) == 1
    assert len(dispatcher.calls) == 1


def test_multiple_tool_calls_are_rejected_without_execution(capsys):
    model = FakeModel([response({
        "role": "assistant",
        "tool_calls": [call(), call(arguments='{"second":true}', call_id="call-2")],
    })])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run(
        "Use two tools", requested_tool="fake_tool"
    )
    assert "tool_selection_mismatch" in capsys.readouterr().err
    assert "No tools were executed" in result
    assert len(model.calls) == 1
    assert dispatcher.calls == []


def test_unknown_selected_tool_is_rejected(capsys):
    model = FakeModel([response({"role": "assistant", "tool_calls": [call("unknown")]})])
    dispatcher = FakeDispatcher()
    AgentLoop(model, FakeRegistry(), dispatcher).run("Use a tool")
    assert "tool_selection_mismatch" in capsys.readouterr().err
    assert dispatcher.calls == []


def test_api_error_is_not_retried():
    error = OpenRouterError("OpenRouter HTTP error 429: Rate limit exceeded")
    model = FakeModel(error=error)
    dispatcher = FakeDispatcher()
    with pytest.raises(OpenRouterError, match="429"):
        AgentLoop(model, FakeRegistry(), dispatcher).run("Test rate limit")
    assert len(model.calls) == 1
    assert dispatcher.calls == []


def test_requested_marker_is_described_to_model_and_dispatched():
    registry = FakeRegistry()
    registry.tools["fake_tool"]["markers"]["SPECIAL"] = {
        "description": "Special mode."
    }
    model = FakeModel([response({"role": "assistant", "tool_calls": [call()]})])
    dispatcher = FakeDispatcher()
    AgentLoop(model, registry, dispatcher).run(
        "Do it", requested_tool="fake_tool", requested_marker="SPECIAL"
    )
    instruction = model.calls[0]["messages"][1]["content"]
    assert "SPECIAL" in instruction and "Special mode" in instruction
    assert dispatcher.calls[0][2] == "SPECIAL"


def test_text_only_answer_for_explicit_request_is_rejected(capsys):
    model = FakeModel([response({"role": "assistant", "content": "No tool"})])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run(
        "Do it", requested_tool="fake_tool"
    )
    assert "tool_selection_mismatch" in capsys.readouterr().err
    assert "No tool" in result
    assert dispatcher.calls == []


def test_patch_apply_can_ask_for_missing_required_information():
    model = FakeModel([response({"role": "assistant", "content": "لطفاً متن قدیمی را مشخص کن."})])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run("Change a file", requested_tool="patch_apply")
    assert result == "لطفاً متن قدیمی را مشخص کن."
    assert len(model.calls) == 1
    assert dispatcher.calls == []


def test_patch_apply_rejects_empty_old_text_before_dispatch(capsys):
    model = FakeModel([response({"role": "assistant", "tool_calls": [
        call("patch_apply", '{"path":"patch-mode-test.txt","changes":[{"old_text":"","new_text":"after"}]}')
    ]})])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run(
        "در فایل patch-mode-test.txt مقدار را به after تغییر بده.",
        requested_tool="patch_apply",
    )
    assert "متن دقیق و فعلی" in result
    assert "patch_arguments_rejected" in capsys.readouterr().err
    assert len(model.calls) == 1
    assert dispatcher.calls == []


def test_patch_apply_rejects_invented_old_text_before_dispatch(capsys):
    model = FakeModel([response({"role": "assistant", "tool_calls": [
        call("patch_apply", '{"path":"patch-mode-test.txt","changes":[{"old_text":"invented","new_text":"after"}]}')
    ]})])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run(
        "در فایل patch-mode-test.txt مقدار را به after تغییر بده.",
        requested_tool="patch_apply",
    )
    assert "متن دقیق و فعلی" in result
    assert "patch_arguments_rejected" in capsys.readouterr().err
    assert dispatcher.calls == []


def test_patch_apply_dispatches_when_exact_values_are_in_user_request():
    model = FakeModel([response({"role": "assistant", "tool_calls": [
        call("patch_apply", '{"path":"patch-mode-test.txt","changes":[{"old_text":"before","new_text":"after"}]}')
    ]})])
    dispatcher = FakeDispatcher()
    AgentLoop(model, FakeRegistry(), dispatcher).run(
        "در فایل patch-mode-test.txt مقدار before را دقیقاً به after تغییر بده.",
        requested_tool="patch_apply",
    )
    assert len(model.calls) == 1
    assert len(dispatcher.calls) == 1


def test_unknown_marker_is_rejected_before_model_call(capsys):
    model = FakeModel([])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run(
        "Do it", requested_tool="fake_tool", requested_marker="BAD"
    )
    assert "invalid_tool_request" in capsys.readouterr().err
    assert "rejected" in result
    assert model.calls == []
    assert dispatcher.calls == []


def test_authorization_is_separate_from_marker_selection():
    registry = FakeRegistry()
    registry.tools["fake_tool"]["markers"]["MODE"] = {"description": "Mode."}
    model = FakeModel([response({"role": "assistant", "tool_calls": [call()]})])
    dispatcher = FakeDispatcher()
    trusted = {"trusted.permission": True}
    AgentLoop(model, registry, dispatcher).run(
        "Do it", requested_tool="fake_tool", requested_marker="MODE",
        authorization=trusted,
    )
    assert dispatcher.calls[0][3] == trusted


def test_wrong_tool_for_explicit_request_is_rejected(capsys):
    model = FakeModel([response({
        "role": "assistant", "tool_calls": [call("another_tool")]
    })])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run(
        "Use fake_tool", requested_tool="fake_tool"
    )
    assert "tool_selection_mismatch" in capsys.readouterr().err
    assert "another_tool" in result
    assert dispatcher.calls == []
    assert len(model.calls) == 1


def test_multiple_calls_for_explicit_request_are_all_rejected(capsys):
    model = FakeModel([response({
        "role": "assistant",
        "tool_calls": [call(), call(arguments='{"x":1}', call_id="call-2")],
    })])
    dispatcher = FakeDispatcher()
    AgentLoop(model, FakeRegistry(), dispatcher).run(
        "Use exactly one tool", requested_tool="fake_tool"
    )
    assert "tool_selection_mismatch" in capsys.readouterr().err
    assert dispatcher.calls == []
    assert len(model.calls) == 1


def test_explicit_request_only_exposes_requested_tool():
    model = FakeModel([response({"role": "assistant", "tool_calls": [call()]})])
    dispatcher = FakeDispatcher()
    AgentLoop(model, FakeRegistry(), dispatcher).run(
        "Use fake_tool", requested_tool="fake_tool"
    )
    names = [
        item["function"]["name"] for item in model.calls[0]["tools"]
    ]
    assert names == ["fake_tool"]
    assert len(dispatcher.calls) == 1


def test_model_tool_call_without_explicit_request_is_rejected(capsys):
    model = FakeModel([response({"role": "assistant", "tool_calls": [call()]})])
    dispatcher = FakeDispatcher()
    result = AgentLoop(model, FakeRegistry(), dispatcher).run("Please help")
    assert model.calls[0]["tools"] == []
    assert "tool_selection_mismatch" in capsys.readouterr().err
    assert "No tools were executed" in result
    assert dispatcher.calls == []
    assert len(model.calls) == 1
