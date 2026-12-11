from core.patch_mode import parse_patch_mode


def test_direct_patch_marker_authorizes_direct_mode_and_requests_apply_patch():
    message, direct, requested_tool = parse_patch_mode(
        "  [PATCH✓] change the file"
    )

    assert message == "change the file"
    assert direct is True
    assert requested_tool == "apply_patch"


def test_normal_patch_marker_selects_approval_mode_and_requests_apply_patch():
    message, direct, requested_tool = parse_patch_mode(
        "[PATCH] change the file"
    )

    assert message == "change the file"
    assert direct is False
    assert requested_tool == "apply_patch"


def test_missing_or_invalid_marker_defaults_to_normal_mode_without_tool_request():
    for raw_message in (
        "change the file",
        "[PATCH! ] change the file",
        "[PATCH ✓] change the file",
    ):
        message, direct, requested_tool = parse_patch_mode(raw_message)

        assert message == raw_message
        assert direct is False
        assert requested_tool is None
