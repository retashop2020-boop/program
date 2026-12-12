import re


_TOOL_REQUEST = re.compile(
    r"^\[TOOL:([A-Za-z_][A-Za-z0-9_]*)(?::([^\]]+))?\]"
)

_PATCH_ALIASES = {
    "[PATCH✓]": ("patch_apply", "PATCH✓", {"apply_patch.direct": True}),
    "[PATCH]": ("patch_apply", "PATCH", {}),
}


def parse_tool_request(raw_message):
    if not isinstance(raw_message, str):
        raise TypeError("raw_message must be a string")
    stripped = raw_message.lstrip()
    for token, (tool_name, marker_name, authorization) in _PATCH_ALIASES.items():
        if stripped.startswith(token):
            return stripped[len(token):].lstrip(), tool_name, marker_name, dict(authorization)
    match = _TOOL_REQUEST.match(stripped)
    if match:
        tool_name, marker_name = match.groups()
        authorization = (
            {"apply_patch.direct": True}
            if tool_name == "patch_apply" and marker_name == "PATCH✓"
            else {}
        )
        return stripped[match.end():].lstrip(), tool_name, marker_name, authorization
    return raw_message, None, None, {}


def parse_patch_mode(raw_message):
    message, tool_name, marker_name, authorization = parse_tool_request(raw_message)
    if tool_name == "patch_apply":
        return message, bool(authorization.get("apply_patch.direct")), tool_name
    return raw_message, False, None
