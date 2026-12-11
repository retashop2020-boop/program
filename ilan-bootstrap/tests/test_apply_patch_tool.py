import hashlib
import pytest
from core.file_tools import FileTools, PatchStaleError
from core.workspace import WorkspaceBoundary
from tools.apply_patch import register_apply_patch
from tools.dispatcher import ToolDispatcher
from tools.registry import ToolRegistry


@pytest.fixture
def setup_tool(tmp_path):
    with WorkspaceBoundary(tmp_path) as workspace:
        file_tools = FileTools(workspace)
        registry = ToolRegistry()
        approvals = []
        register_apply_patch(
            registry, file_tools,
            lambda preview: approvals.append(preview) or True,
        )
        yield registry, file_tools, approvals, tmp_path


def make_patch(original):
    return {
        "path": "sample.py",
        "expected_sha256": hashlib.sha256(original.encode()).hexdigest(),
        "changes": [{"old_text": "value = 1", "new_text": "value = 2"}],
    }


def test_default_patch_mode_requires_approval(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)
    result = ToolDispatcher(registry).execute("apply_patch", make_patch(original))
    assert result["status"] == "applied"
    assert (tmp_path / "sample.py").read_text() == "value = 2\n"
    assert len(approvals) == 1


def test_patch_marker_selects_preview_and_approval(setup_tool):
    registry, file_tools, approvals, _ = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)
    result = ToolDispatcher(registry).execute(
        "apply_patch", make_patch(original), marker="PATCH"
    )
    assert result["status"] == "applied"
    assert len(approvals) == 1


def test_direct_marker_requires_separate_trusted_authorization(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)
    with pytest.raises(PermissionError):
        ToolDispatcher(registry).execute(
            "apply_patch", make_patch(original), marker="PATCH✓"
        )
    assert (tmp_path / "sample.py").read_text() == original
    assert approvals == []


def test_direct_marker_applies_only_with_trusted_authorization(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)
    result = ToolDispatcher(registry).execute(
        "apply_patch", make_patch(original), marker="PATCH✓",
        authorization={"apply_patch.direct": True},
    )
    assert result["status"] == "applied"
    assert (tmp_path / "sample.py").read_text() == "value = 2\n"
    assert approvals == []


def test_model_arguments_cannot_enable_direct_patch_mode(setup_tool):
    registry, file_tools, approvals, _ = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)
    arguments = make_patch(original)
    arguments["direct_patch_authorized"] = True
    result = ToolDispatcher(registry).execute("apply_patch", arguments)
    assert result["status"] == "applied"
    assert len(approvals) == 1


def test_rejected_preview_does_not_modify_file(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\\n"
    file_tools.write_file("sample.py", original)

    rejected_registry = ToolRegistry()
    register_apply_patch(
        rejected_registry,
        file_tools,
        lambda preview: approvals.append(preview) or False,
    )
    result = ToolDispatcher(rejected_registry).execute(
        "apply_patch", make_patch(original)
    )
    assert result["status"] == "rejected"
    assert (tmp_path / "sample.py").read_text() == original
    assert len(approvals) == 1


def test_stale_patch_is_not_applied_after_approval_callback(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\\n"
    file_tools.write_file("sample.py", original)

    stale_registry = ToolRegistry()

    def change_file_during_approval(preview):
        approvals.append(preview)
        file_tools.write_file("sample.py", "value = 3\\n", overwrite=True)
        return True

    register_apply_patch(stale_registry, file_tools, change_file_during_approval)
    with pytest.raises(PatchStaleError):
        ToolDispatcher(stale_registry).execute(
            "apply_patch", make_patch(original)
        )
    assert (tmp_path / "sample.py").read_text() == "value = 3\\n"
    assert len(approvals) == 1
