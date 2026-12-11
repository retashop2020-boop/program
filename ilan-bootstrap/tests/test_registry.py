import pytest
from tools.registry import ToolRegistry


def test_registry_stores_marker_definition():
    registry = ToolRegistry()
    registry.register("sample", "Sample", {}, lambda args: args, markers={
        "HASH": {"description": "Digest mode.", "execute": lambda args, authorization=None: args}
    })
    assert registry.get_marker("sample", "HASH")["description"] == "Digest mode."


def test_marker_names_are_scoped_to_each_tool():
    registry = ToolRegistry()
    registry.register("first", "First", {}, lambda args: args, markers={
        "MODE": {"description": "First meaning.", "execute": lambda args, authorization=None: 1}
    })
    registry.register("second", "Second", {}, lambda args: args, markers={
        "MODE": {"description": "Second meaning.", "execute": lambda args, authorization=None: 2}
    })
    assert registry.get_marker("first", "MODE")["description"] == "First meaning."
    assert registry.get_marker("second", "MODE")["description"] == "Second meaning."


def test_tool_can_register_without_markers():
    registry = ToolRegistry()
    registry.register("plain", "Plain", {}, lambda args: args)
    assert registry.get("plain")["markers"] == {}


def test_marker_requires_description_and_executor():
    registry = ToolRegistry()
    with pytest.raises(ValueError):
        registry.register("sample", "Sample", {}, lambda args: args, markers={
            "BAD": {"execute": lambda args: args}
        })
