def register_apply_patch(registry, file_tools, approval_callback):
    def build_patch(arguments):
        path = arguments["path"]
        snapshot = file_tools.read_file(path, include_hash=True)
        return {
            "path": path,
            "expected_sha256": snapshot["sha256"],
            "changes": arguments["changes"],
        }

    def execute_patch(arguments, *, direct_patch_authorized=False):
        patch = build_patch(arguments)
        if direct_patch_authorized:
            result = file_tools.apply_patch(patch)
        else:
            preview = file_tools.preview_patch(patch)
            if not approval_callback(preview):
                return {
                    "status": "rejected",
                    "path": preview["path"],
                    "diff": preview["diff"],
                }
            result = file_tools.apply_patch(patch)
        result["status"] = "applied"
        return result

    def execute_preview(arguments, authorization=None):
        return execute_patch(arguments)

    def execute_direct(arguments, authorization=None):
        if not (authorization or {}).get("apply_patch.direct"):
            raise PermissionError(
                "The PATCH✓ marker requires trusted direct-apply authorization"
            )
        return execute_patch(arguments, direct_patch_authorized=True)

    registry.register(
        name="patch_apply",
        description=(
            "Propose exact text changes to an existing workspace file. "
            "Required arguments are path and a non-empty changes list containing "
            "exact old_text and new_text strings. Do not invent missing values. "
            "The tool computes and validates the file SHA-256 internally. "
            "Default mode and PATCH show a preview and require separate approval. "
            "PATCH✓ selects direct application only when trusted input handling "
            "separately supplies direct-apply authorization."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Workspace-relative file path explicitly supplied by the user",
                },
                "changes": {
                    "type": "array",
                    "description": "Non-empty exact replacements; old_text must come from the user or a prior read_file result, and new_text must be supplied by the user",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "old_text": {"type": "string"},
                            "new_text": {"type": "string"},
                        },
                        "required": ["old_text", "new_text"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["path", "changes"],
            "additionalProperties": False,
        },
        execute=execute_preview,
        markers={
            "PATCH": {
                "description": "Preview changes and require separate approval.",
                "execute": execute_preview,
            },
            "PATCH✓": {
                "description": (
                    "Apply directly only with trusted authorization from "
                    "the original user input."
                ),
                "execute": execute_direct,
            },
        },
    )
