from core.patch_mode import parse_patch_mode, parse_tool_request


def test_tool_request_without_marker():
    assert parse_tool_request("[TOOL:read_file] inspect") == (
        "inspect", "read_file", None, {}
    )


def test_tool_request_with_marker():
    assert parse_tool_request("[TOOL:read_file:HASH] inspect") == (
        "inspect", "read_file", "HASH", {}
    )


def test_unknown_tool_and_marker_are_preserved_for_validation():
    assert parse_tool_request("[TOOL:unknown:BAD] run") == (
        "run", "unknown", "BAD", {}
    )


def test_patch_aliases_map_to_generic_contract():
    assert parse_tool_request("[PATCH] change") == (
        "change", "apply_patch", "PATCH", {}
    )
    assert parse_tool_request("[PATCH✓] change") == (
        "change", "apply_patch", "PATCH✓", {"apply_patch.direct": True}
    )


def test_legacy_patch_parser_remains_compatible():
    assert parse_patch_mode("[PATCH✓] change") == (
        "change", True, "apply_patch"
    )
    assert parse_patch_mode("[PATCH] change") == (
        "change", False, "apply_patch"
    )


def test_plain_message_is_unchanged():
    raw = "change the file"
    assert parse_tool_request(raw) == (raw, None, None, {})
