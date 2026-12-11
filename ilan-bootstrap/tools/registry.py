class ToolRegistry:
    def __init__(self):
        self._tools = {}

    def register(self, name, description, parameters, execute, *, markers=None):
        if not isinstance(name, str) or not name:
            raise ValueError("Tool name must be a non-empty string")
        if name in self._tools:
            raise ValueError(f"Tool already registered: {name}")
        if not callable(execute):
            raise TypeError("Tool execute must be callable")
        normalized = {}
        for marker_name, marker in (markers or {}).items():
            if not isinstance(marker_name, str) or not marker_name:
                raise ValueError("Marker names must be non-empty strings")
            if not isinstance(marker, dict):
                raise TypeError(f"Marker definition must be a dictionary: {marker_name}")
            if not callable(marker.get("execute")):
                raise ValueError(f"Marker execute must be callable: {marker_name}")
            if not isinstance(marker.get("description"), str) or not marker["description"]:
                raise ValueError(f"Marker description is required: {marker_name}")
            normalized[marker_name] = {
                "description": marker["description"],
                "execute": marker["execute"],
            }
        self._tools[name] = {
            "name": name, "description": description, "parameters": parameters,
            "execute": execute, "markers": normalized,
        }

    def get(self, name):
        return self._tools[name]

    def get_marker(self, tool_name, marker_name):
        return self.get(tool_name)["markers"][marker_name]

    def definitions(self):
        return [
            {"type": "function", "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["parameters"],
            }}
            for tool in self._tools.values()
        ]
