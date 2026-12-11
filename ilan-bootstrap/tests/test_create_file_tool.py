import pytest

from core.file_tools import FileTools
from core.workspace import WorkspaceBoundary
from tools.create_file import register_create_file
from tools.registry import ToolRegistry


@pytest.fixture
def create_file_tool(tmp_path):
    with WorkspaceBoundary(tmp_path) as workspace:
        file_tools = FileTools(workspace)
        registry = ToolRegistry()
        register_create_file(registry, file_tools)
        yield registry.get("create_file"), tmp_path


def test_create_file_tool_is_registered_with_required_arguments(create_file_tool):
    tool, _ = create_file_tool

    assert tool["name"] == "create_file"
    assert tool["parameters"]["required"] == ["path", "content"]
    assert tool["parameters"]["additionalProperties"] is False
    assert set(tool["parameters"]["properties"]) == {"path", "content"}


def test_create_file_creates_a_new_file(create_file_tool):
    tool, tmp_path = create_file_tool

    result = tool["execute"]({
        "path": "nested/new_file.py",
        "content": "value = 42\n",
    })

    assert (tmp_path / "nested" / "new_file.py").read_text() == "value = 42\n"
    assert result["path"] == "nested/new_file.py"
    assert result["created"] is True
    assert result["overwritten"] is False


def test_create_file_does_not_overwrite_an_existing_file(create_file_tool):
    tool, tmp_path = create_file_tool
    target = tmp_path / "existing.py"
    target.write_text("original = True\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        tool["execute"]({
            "path": "existing.py",
            "content": "replacement = True\n",
        })

    assert target.read_text(encoding="utf-8") == "original = True\n"
