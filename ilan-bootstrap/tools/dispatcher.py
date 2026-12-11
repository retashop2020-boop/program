import json
from dataclasses import asdict, is_dataclass
from pathlib import Path


class ToolDispatcher:
    def __init__(self, registry):
        self.registry = registry

    def execute(self, name, arguments, *, marker=None, authorization=None):
        tool = self.registry.get(name)
        if isinstance(arguments, str):
            arguments = json.loads(arguments)
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be a JSON object")
        arguments = dict(arguments)
        arguments.pop("direct_patch_authorized", None)
        if marker is None:
            result = tool["execute"](arguments)
        else:
            marker_definition = self.registry.get_marker(name, marker)
            result = marker_definition["execute"](
                arguments, authorization=authorization or {}
            )
        if is_dataclass(result):
            result = asdict(result)
        elif isinstance(result, Path):
            result = str(result)
        return result
