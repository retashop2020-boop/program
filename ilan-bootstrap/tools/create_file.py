def register_create_file(registry, file_tools):
    registry.register(
        name="create_file",
        description=(
            "Create a new file in the workspace. "
            "Never overwrites an existing file."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        execute=lambda arguments: file_tools.write_file(
            arguments["path"],
            arguments["content"],
        ),
    )