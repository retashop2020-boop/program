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


def make_patch():
    return {
        "path": "sample.py",
        "changes": [{"old_text": "value = 1", "new_text": "value = 2"}],
    }


def test_patch_tool_exposes_only_user_patch_fields_and_computes_hash(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)
    definition = registry.definitions()[0]["function"]
    assert definition["name"] == "patch_apply"
    assert definition["parameters"]["required"] == ["path", "changes"]
    assert "expected_sha256" not in definition["parameters"]["properties"]
    result = ToolDispatcher(registry).execute("patch_apply", make_patch())
    assert result["status"] == "applied"
    assert (tmp_path / "sample.py").read_text() == "value = 2\n"
    assert len(approvals) == 1
    assert result["before_sha256"] == hashlib.sha256(original.encode()).hexdigest()


def test_patch_marker_selects_preview_and_approval(setup_tool):
    registry, file_tools, approvals, _ = setup_tool
    file_tools.write_file("sample.py", "value = 1\n")
    result = ToolDispatcher(registry).execute(
        "patch_apply", make_patch(), marker="PATCH"
    )
    assert result["status"] == "applied"
    assert len(approvals) == 1


def test_direct_marker_requires_separate_trusted_authorization(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)
    with pytest.raises(PermissionError):
        ToolDispatcher(registry).execute(
            "patch_apply", make_patch(), marker="PATCH✓"
        )
    assert (tmp_path / "sample.py").read_text() == original
    assert approvals == []


def test_direct_marker_applies_only_with_trusted_authorization(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)
    result = ToolDispatcher(registry).execute(
        "patch_apply", make_patch(), marker="PATCH✓",
        authorization={"apply_patch.direct": True},
    )
    assert result["status"] == "applied"
    assert (tmp_path / "sample.py").read_text() == "value = 2\n"
    assert approvals == []


def test_model_arguments_cannot_enable_direct_patch_mode(setup_tool):
    registry, file_tools, approvals, _ = setup_tool
    file_tools.write_file("sample.py", "value = 1\n")
    arguments = make_patch()
    arguments["direct_patch_authorized"] = True
    result = ToolDispatcher(registry).execute("patch_apply", arguments)
    assert result["status"] == "applied"
    assert len(approvals) == 1


def test_rejected_preview_does_not_modify_file(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)

    rejected_registry = ToolRegistry()
    register_apply_patch(
        rejected_registry,
        file_tools,
        lambda preview: approvals.append(preview) or False,
    )
    result = ToolDispatcher(rejected_registry).execute(
        "patch_apply", make_patch()
    )
    assert result["status"] == "rejected"
    assert (tmp_path / "sample.py").read_text() == original
    assert len(approvals) == 1


def test_stale_patch_is_not_applied_after_approval_callback(setup_tool):
    registry, file_tools, approvals, tmp_path = setup_tool
    original = "value = 1\n"
    file_tools.write_file("sample.py", original)

    stale_registry = ToolRegistry()

    def change_file_during_approval(preview):
        approvals.append(preview)
        file_tools.write_file("sample.py", "value = 3\n", overwrite=True)
        return True

    register_apply_patch(stale_registry, file_tools, change_file_during_approval)
    with pytest.raises(PatchStaleError):
        ToolDispatcher(stale_registry).execute(
            "patch_apply", make_patch()
        )
    assert (tmp_path / "sample.py").read_text() == "value = 3\n"
    assert len(approvals) == 1
