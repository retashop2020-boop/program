from core.file_tools import FileTools
from core.workspace import WorkspaceBoundary
from tools.dispatcher import ToolDispatcher
from tools.read_file import register_read_file
from tools.registry import ToolRegistry


def test_read_file_default_mode_omits_hash(tmp_path):
    with WorkspaceBoundary(tmp_path) as workspace:
        file_tools = FileTools(workspace)
        file_tools.write_file("note.txt", "hello")
        registry = ToolRegistry()
        register_read_file(registry, file_tools)
        result = ToolDispatcher(registry).execute("read_file", {"path": "note.txt"})
    assert result == {"path": "note.txt", "content": "hello"}


def test_read_file_hash_marker_returns_sha256(tmp_path):
    with WorkspaceBoundary(tmp_path) as workspace:
        file_tools = FileTools(workspace)
        file_tools.write_file("note.txt", "hello")
        registry = ToolRegistry()
        register_read_file(registry, file_tools)
        result = ToolDispatcher(registry).execute(
            "read_file", {"path": "note.txt"}, marker="HASH"
        )
    assert result["content"] == "hello"
    assert result["sha256"] == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
