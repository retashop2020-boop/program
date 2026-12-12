import json
import sys
import uuid

from agent.tool_selection import ToolSelection


class AgentLoop:
    def __init__(self, model_client, tool_registry, tool_dispatcher,
                 system_prompt="You are an AI agent working inside an authorized workspace.",
                 tool_selection=None):
        self.model_client = model_client
        self.tool_registry = tool_registry
        self.tool_dispatcher = tool_dispatcher
        self.system_prompt = system_prompt
        self.tool_selection = tool_selection or ToolSelection(tool_registry)

    def _log(self, request_id, event):
        print(f"[Ilan request={request_id}] {event}", file=sys.stderr, flush=True)

    def _selection_failure(self, request_id, requested, selected, content):
        selected_text = ",".join(
            item if isinstance(item, str) else "<invalid>" for item in selected
        ) or "none"
        self._log(
            request_id,
            "WARNING tool_selection_mismatch "
            f"requested={requested or 'any'} selected={selected_text} executed=none",
        )
        self._log(
            request_id,
            "request_completed model_calls=1 tool_calls=0 status=tool_selection_failed",
        )
        return (
            f"Tool request failed: requested '{requested or 'one tool'}', "
            f"model selected '{selected_text}'. No tools were executed. "
            f"Model response: {content or '<empty>'}"
        )


    def _patch_input_failure(self, request_id, missing):
        questions = {
            "path": "لطفاً مسیر دقیق فایل را مشخص کن.",
            "old_text": "لطفاً متن دقیق و فعلی‌ای را که باید جایگزین شود مشخص کن.",
            "new_text": "لطفاً متن دقیق جایگزین را مشخص کن.",
            "changes": "لطفاً متن دقیق فعلی و متن جایگزین را مشخص کن.",
        }
        self._log(
            request_id,
            "WARNING patch_arguments_rejected "
            f"missing={','.join(missing)} executed=none",
        )
        self._log(
            request_id,
            "request_completed model_calls=1 tool_calls=0 status=needs_user_input",
        )
        return "برای ادامهٔ Patch، " + " ".join(
            questions[item] for item in missing
        )

    def _validate_patch_arguments(self, arguments, user_message):
        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            return ["path"]
        changes = arguments.get("changes")
        if not isinstance(changes, list) or not changes:
            return ["changes"]
        missing = []
        if path not in user_message:
            missing.append("path")
        for change in changes:
            if not isinstance(change, dict):
                missing.extend(["old_text", "new_text"])
                continue
            for field in ("old_text", "new_text"):
                value = change.get(field)
                if not isinstance(value, str) or not value.strip() or value not in user_message:
                    if field not in missing:
                        missing.append(field)
        return missing

    def run(self, user_message, *, requested_tool=None, requested_marker=None,
            authorization=None):
        request_id = uuid.uuid4().hex[:8]
        authorization = authorization or {}
        self._log(request_id, "request_started")

        marker_definition = None
        if requested_tool:
            try:
                self.tool_registry.get(requested_tool)
                if requested_marker is not None:
                    marker_definition = self.tool_registry.get_marker(
                        requested_tool, requested_marker
                    )
            except (KeyError, ValueError) as exc:
                self._log(
                    request_id,
                    "WARNING invalid_tool_request "
                    f"requested={requested_tool} marker={requested_marker} "
                    f"executed=none reason={type(exc).__name__}",
                )
                return (
                    f"Tool request rejected: unknown tool or marker "
                    f"'{requested_tool}:{requested_marker}'. No tools were executed."
                )

        messages = [{"role": "system", "content": self.system_prompt}]
        if requested_tool == "patch_apply":
            mode_text = (
                f" Marker mode '{requested_marker}': {marker_definition['description']}."
                if marker_definition is not None else " Use default mode."
            )
            messages.append({
                "role": "system",
                "content": (
                    "The user explicitly requested patch_apply." + mode_text +
                    " Required model arguments are path and a non-empty changes list. "
                    "path must be explicitly supplied by the user. Each old_text must be "
                    "exact and explicitly included in the current request by the user; "
                    "each new_text must also be explicitly supplied by the user. Never "
                    "invent or guess these values. The tool computes SHA-256 internally; "
                    "never provide or fabricate a hash. If any required value is missing, "
                    "do not call any tool: return a concise question asking for the missing "
                    "information. A text-only clarification is valid. If the user needs "
                    "help finding old_text, ask them to run [TOOL:read_file] separately; "
                    "the user must then include the exact old_text in the later patch request. "
                    "Do not call another tool in this mission."
                ),
            })
        elif requested_tool:
            mode_text = (
                f" Use marker mode '{requested_marker}': {marker_definition['description']}"
                if marker_definition is not None else " Use the tool's default mode."
            )
            messages.append({
                "role": "system",
                "content": (
                    f"The user explicitly requested the {requested_tool} tool."
                    f"{mode_text} Call exactly this tool once. Do not call another "
                    "tool or replace the call with a text-only answer. The application "
                    "will verify your selection."
                ),
            })
        messages.append({"role": "user", "content": user_message})

        tool_definitions = self.tool_selection.definitions_for(requested_tool)
        self._log(request_id, "model_call_started")
        try:
            response = self.model_client.chat(
                messages, tools=tool_definitions
            )
        except Exception as exc:
            self._log(
                request_id,
                f"model_call_failed error={type(exc).__name__}: {exc}",
            )
            self._log(request_id, "request_stopped")
            raise

        choices = response.get("choices") or []
        if not choices:
            self._log(request_id, "request_failed: no model choices")
            raise RuntimeError("Model returned no choices.")
        assistant_message = choices[0].get("message") or {}
        content = assistant_message.get("content") or ""
        tool_calls = assistant_message.get("tool_calls") or []
        self._log(
            request_id,
            f"model_call_succeeded finish_reason={choices[0].get('finish_reason')}",
        )
        selected_names = [
            (call.get("function") or {}).get("name") for call in tool_calls
        ]

        if not requested_tool and tool_calls:
            return self._selection_failure(
                request_id, None, selected_names, content
            )
        if requested_tool and (
            len(tool_calls) != 1 or selected_names != [requested_tool]
        ):
            return self._selection_failure(
                request_id, requested_tool, selected_names, content
            )
        if len(tool_calls) > 1:
            return self._selection_failure(
                request_id, requested_tool, selected_names, content
            )
        if requested_tool == "patch_apply" and not tool_calls:
            self._log(
                request_id,
                "request_completed model_calls=1 tool_calls=0 status=needs_user_input",
            )
            return content or "برای اجرای Patch اطلاعات ضروری را مشخص کنید."
        if not tool_calls:
            if requested_tool:
                return self._selection_failure(
                    request_id, requested_tool, [], content
                )
            self._log(request_id, "request_completed model_calls=1 tool_calls=0")
            return content or "Model returned an empty response."

        function = tool_calls[0].get("function") or {}
        name = function.get("name")
        arguments = function.get("arguments", "{}")
        if not isinstance(name, str):
            return self._selection_failure(
                request_id, requested_tool, ["<invalid>"], content
            )
        try:
            self.tool_registry.get(name)
        except KeyError:
            return self._selection_failure(
                request_id, requested_tool, [name], content
            )
        try:
            parsed_arguments = (
                json.loads(arguments) if isinstance(arguments, str) else arguments
            )
            if not isinstance(parsed_arguments, dict):
                raise ValueError("Tool arguments must be a JSON object")
        except (TypeError, ValueError) as exc:
            self._log(
                request_id,
                f"WARNING invalid_tool_arguments name={name} executed=none",
            )
            return f"Tool request rejected: invalid arguments ({type(exc).__name__})."

        if requested_tool == "patch_apply":
            missing = self._validate_patch_arguments(parsed_arguments, user_message)
            if missing:
                return self._patch_input_failure(request_id, missing)

        path = parsed_arguments.get("path", "<missing>")
        marker_label = requested_marker if requested_tool else None
        self._log(
            request_id,
            "tool_selection_validated "
            f"requested={requested_tool or 'none'} marker={marker_label or 'default'} "
            f"selected={name} validation=passed "
            f"authorization={'present' if authorization else 'none'}",
        )
        self._log(
            request_id,
            f"tool_started name={name} marker={marker_label or 'default'} path={path}",
        )
        try:
            result = self.tool_dispatcher.execute(
                name,
                parsed_arguments,
                marker=marker_label,
                authorization=authorization,
            )
            tool_result = {"success": True, "result": result}
            self._log(request_id, f"tool_succeeded name={name}")
        except Exception as exc:
            tool_result = {
                "success": False, "error": type(exc).__name__, "message": str(exc),
            }
            self._log(
                request_id,
                f"tool_failed name={name} error={type(exc).__name__}: {exc}",
            )
        report = []
        if content:
            report.append(f"Model response:\n{content}")
        report.append(
            "Tool execution results:\n"
            f"- Tool: {name} | Marker: {marker_label or 'default'}\n"
            f"{json.dumps(tool_result, ensure_ascii=False, default=str)}"
        )
        self._log(request_id, "request_completed model_calls=1 tool_calls=1")
        return "\n\n".join(report)
