from core.patch_mode import parse_patch_mode


def test_direct_patch_marker_authorizes_direct_mode_and_is_removed():
    message, direct = parse_patch_mode("  [PATCH✓] change the file")

    assert message == "change the file"
    assert direct is True


def test_normal_patch_marker_selects_approval_mode_and_is_removed():
    message, direct = parse_patch_mode("[PATCH] change the file")

    assert message == "change the file"
    assert direct is False


def test_missing_or_invalid_marker_defaults_to_normal_mode():
    for raw_message in (
        "change the file",
        "[PATCH! ] change the file",
        "[PATCH ✓] change the file",
    ):
        message, direct = parse_patch_mode(raw_message)

        assert message == raw_message
        assert direct is False
