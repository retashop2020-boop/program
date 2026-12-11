def register_read_file(registry, file_tools):
    registry.register(
        name="read_file",
        description=(
            "Read a UTF-8 text file inside the assigned workspace. "
            "Default mode returns content without a hash; use HASH when a "
            "SHA-256 digest is requested."
        ),
        parameters={
            "type": "object",
            "properties": {"path": {
                "type": "string",
                "description": "Relative path of the file inside the workspace",
            }},
            "required": ["path"],
            "additionalProperties": False,
        },
        execute=lambda arguments: file_tools.read_file(
            arguments["path"], include_hash=False
        ),
        markers={
            "HASH": {
                "description": "Return file content and its SHA-256 digest.",
                "execute": lambda arguments, authorization=None: file_tools.read_file(
                    arguments["path"], include_hash=True
                ),
            }
        },
    )
