PATCH_MARKER = "[PATCH]"
DIRECT_PATCH_MARKER = "[PATCH✓]"
PATCH_TOOL = "apply_patch"


def parse_patch_mode(raw_message):
    stripped = raw_message.lstrip()

    if stripped.startswith(DIRECT_PATCH_MARKER):
        return stripped[len(DIRECT_PATCH_MARKER):].lstrip(), True, PATCH_TOOL

    if stripped.startswith(PATCH_MARKER):
        return stripped[len(PATCH_MARKER):].lstrip(), False, PATCH_TOOL

    return raw_message, False, None
