def register_apply_patch(registry, file_tools, approval_callback):
    def execute_patch(arguments, *, direct_patch_authorized=False):
        arguments = dict(arguments)
        arguments.pop("direct_patch_authorized", None)
        if direct_patch_authorized:
            result = file_tools.apply_patch(arguments)
        else:
            preview = file_tools.preview_patch(arguments)
            if not approval_callback(preview):
                return {
                    "status": "rejected",
                    "path": preview["path"],
                    "diff": preview["diff"],
                }
            result = file_tools.apply_patch(arguments)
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
        name="apply_patch",
        description=(
            "Propose exact text changes to an existing workspace file. "
            "Default mode and PATCH show a preview and require separate approval. "
            "PATCH✓ selects direct application only when trusted input handling "
            "separately supplies direct-apply authorization."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "expected_sha256": {"type": "string"},
                "changes": {
                    "type": "array",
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
            "required": ["path", "expected_sha256", "changes"],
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
