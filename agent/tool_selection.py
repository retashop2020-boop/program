class ToolSelection:
    """Determine which registered tools may be exposed to the model."""

    def __init__(self, tool_registry):
        self.tool_registry = tool_registry

    def definitions_for(self, requested_tool=None):
        if requested_tool is None:
            return []

        self.tool_registry.get(requested_tool)
        definitions = self.tool_registry.definitions()
        selected = [
            item for item in definitions
            if (item.get("function") or {}).get("name") == requested_tool
        ]
        if len(selected) != 1:
            raise KeyError(requested_tool)
        return selected
