import pytest
from jsonschema import ValidationError

from tools.dispatcher import ToolDispatcher
from tools.registry import ToolRegistry


def make_dispatcher():
    registry = ToolRegistry()
    registry.register(
        name="sample",
        description="Sample tool",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
        execute=lambda arguments: {"path": arguments["path"]},
    )
    return ToolDispatcher(registry)


def test_valid_object_arguments_execute():
    result = make_dispatcher().execute("sample", {"path": "notes.txt"})
    assert result == {"path": "notes.txt"}


def test_valid_json_string_arguments_execute():
    result = make_dispatcher().execute("sample", '{"path": "notes.txt"}')
    assert result == {"path": "notes.txt"}


def test_missing_required_argument_is_rejected():
    with pytest.raises(ValidationError):
        make_dispatcher().execute("sample", {})


def test_additional_argument_is_rejected():
    with pytest.raises(ValidationError):
        make_dispatcher().execute("sample", {"path": "notes.txt", "extra": True})


def test_wrong_argument_type_is_rejected():
    with pytest.raises(ValidationError):
        make_dispatcher().execute("sample", {"path": 123})


def test_non_object_json_is_rejected():
    with pytest.raises(ValueError, match="JSON object"):
        make_dispatcher().execute("sample", '["notes.txt"]')


def test_malformed_json_is_rejected():
    with pytest.raises(ValueError):
        make_dispatcher().execute("sample", '{"path":')
