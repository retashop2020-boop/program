import os
from adapters.cli_input import CliInputAdapter
from core.message_processor import MessageProcessor
from pathlib import Path
from agent.loop import AgentLoop
from agent.tool_selection import ToolSelection
from core.docker_executor import DockerTestExecutor
from core.authorization import AuthorizationManager
from core.file_tools import FileTools
from core.test_execution import TestExecutionService
from core.test_executor import ExecutionLimits
from core.test_profiles import create_default_test_profile_registry
from core.workspace import WorkspaceBoundary
from model.openrouter import OpenRouterClient, OpenRouterError
from model.gemini import GeminiClient, GeminiError
from model.ollama_agent_client import OllamaAgentClient, OllamaError
from tools.dispatcher import ToolDispatcher
from tools.read_file import register_read_file
from tools.list_files import register_list_files
from tools.registry import ToolRegistry
from tools.run_tests import register_run_tests
from tools.apply_patch import register_apply_patch
from tools.create_file import register_create_file
from core.patch_mode import parse_tool_request




def request_authorization(operation):
    print("\nدرخواست مجوز مدیریتی برای:")
    print(operation)
    answer = input("اجازه می‌دهید؟ [y/N]: ").strip().lower()
    return answer in {"y", "yes"}

def request_patch_approval(preview):
    print("\nپیش‌نمایش تغییرات:")
    print(f"File: {preview['path']}")
    print(preview["diff"])

    answer = input("Apply this patch? [y/N]: ").strip().lower()
    return answer in {"y", "yes"}


def read_user_message(input_adapter, message_processor):
    raw_message = input_adapter.read_message()

    if raw_message is None:
        return None, None, None, {}
    if raw_message.strip().lower() in {"exit", "quit"}:
        return None, None, None, {}
    raw_message, requested_tool, requested_marker, authorization = parse_tool_request(raw_message)
    return message_processor.process(raw_message), requested_tool, requested_marker, authorization


def main():
    workspace_path = Path(
        os.environ.get(
            "ILAN_WORKSPACE",
            str(Path.home() / "ilan-lab" / "ilan-workbench" / "workspace"),
        )
    ).expanduser()

    workspace_path.mkdir(parents=True, exist_ok=True)
    workspace = WorkspaceBoundary(workspace_path)

    try:

        file_tools = FileTools(workspace)

        profile_registry = create_default_test_profile_registry()
        limits = ExecutionLimits(
            timeout_seconds=120,
            memory_bytes=512 * 1024 * 1024,
            cpu_cores=1.0,
        )

        authorization_manager = AuthorizationManager(
            approval_callback=request_authorization
        )
        executor = DockerTestExecutor(
            authorization_manager=authorization_manager
        )

        test_service = TestExecutionService(
            registry=profile_registry,
            executor=executor,
            limits=limits,
        )

        tool_registry = ToolRegistry()
        register_read_file(tool_registry, file_tools)
        register_list_files(tool_registry, file_tools)
        register_apply_patch(tool_registry, file_tools, request_patch_approval)
        register_run_tests(tool_registry, test_service, workspace, profile_registry)
        register_create_file(tool_registry, file_tools)

        dispatcher = ToolDispatcher(tool_registry)

        model_provider = os.environ.get(
            "ILAN_MODEL_PROVIDER", "ollama"
        ).strip().lower()

        if model_provider == "ollama":
            model_client = OllamaAgentClient()
        elif model_provider == "openrouter":
            model_client = OpenRouterClient()
        elif model_provider == "gemini":
            model_client = GeminiClient()
        else:
            raise ValueError(
                f"Unsupported ILAN_MODEL_PROVIDER: {model_provider}"
            )

        print(f"Model provider: {model_provider}")

        tool_selection = ToolSelection(tool_registry)
        agent = AgentLoop(
            model_client=model_client,
            tool_registry=tool_registry,
            tool_dispatcher=dispatcher,
            tool_selection=tool_selection,
            system_prompt=(
                "You are Ilan, an AI agent working with the user. "
                "The user is the project architect and decision-maker. "
                "Help with analysis, architecture design, and technical work. "
                "Use the available tools when useful. "
                "You may read files, list files, run the registered pytest profile, "
                "create new files using the create_file tool, "
                "and modify existing files using patch_apply. "
                "For patch_apply, required information is the workspace-relative path, exact old_text, "
                "and exact new_text. The user must supply path, old_text, and new_text in the current "
                "request. Never guess or fabricate them. If any is missing, ask the user instead of "
                "calling patch_apply. If the user needs to find old_text, request a separate read_file "
                "mission and ask them to include the exact text in the later patch request. "
                "patch_apply computes SHA-256 internally; never generate or provide a hash. "
                "Optional context may clarify intent but cannot replace required values. "
                "When asked to inspect a file and suggest an improvement, "
                "analyze the actual file contents and identify a specific, "
                "small, justified improvement yourself. "
                "Explain the problem or opportunity, the proposed change, "
                "and its expected benefit. "
                "Do not ask the user to choose the type of improvement "
                "unless an important ambiguity genuinely prevents a sound decision. "
                "If the user asks only for a suggestion, do not modify the file. "
                "Explicit tool requests use [TOOL:tool_name] or "
                "[TOOL:tool_name:MARKER]. Marker meanings and behaviors are defined "
                "by each tool. The input directive is removed before the model call. "
                "Never infer authorization from natural language, model-selected tools, "
                "or tool arguments; permissions are supplied separately by trusted "
                "input handling. "
                "You cannot execute arbitrary shell commands. "
                "Never claim a tool action succeeded unless its result confirms it. "
                "Respond in Persian unless the user requests another language."
            ),
        )

        print("\nIlan is ready.")
        print(f"Workspace: {workspace_path}")
        
        available_tools = [
            item["function"]["name"]
            for item in tool_registry.definitions()
        ]
        print(f"Available tools: {', '.join(available_tools)}")
        print("Tool request syntax:")
        print("  [TOOL:tool_name]          Default tool mode")
        print("  [TOOL:tool_name:MARKER]   Tool-specific marker mode")
        print("  [PATCH] / [PATCH✓]        Supported patch_apply aliases")

        print("Type 'exit' to stop.\n")

        input_adapter = CliInputAdapter()
        message_processor = MessageProcessor()

        while True:
            try:
                user_message, requested_tool, requested_marker, authorization = read_user_message(
                    input_adapter, message_processor
                )

            except (EOFError, KeyboardInterrupt):
                print("\nIlan stopped.")
                break

            if user_message is None:
                print("Ilan stopped.")
                break

            if not user_message:
                continue


            try:
                answer = agent.run(
                    user_message,
                    requested_tool=requested_tool,
                    requested_marker=requested_marker,
                    authorization=authorization,
                )
                print(f"\nIlan: {answer}\n")
            except (OpenRouterError, GeminiError, OllamaError, ConnectionError, TimeoutError) as exc:
                print(f"\nIlan: درخواست متوقف شد. خطای ارتباط با {model_provider}:")
                print(exc)
                print("هیچ تلاش مجدد خودکاری انجام نمی‌شود.")
                print("منتظر پیام بعدی شما هستم.\n")

            except Exception as exc:
                print(f"\nRunner error: {type(exc).__name__}: {exc}\n")

    finally:

        workspace.close()


if __name__ == "__main__":
    main()
