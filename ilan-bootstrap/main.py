import os
import threading

from adapters.cli_input import CliInputAdapter
from core.message_processor import MessageProcessor
from pathlib import Path

from agent.loop import AgentLoop
from core.docker_executor import DockerTestExecutor
from core.authorization import AuthorizationManager
from core.approval_broker import ApprovalBroker
from core.telegram_approval_notifier import TelegramApprovalNotifier
from core.mission_context import get_current_mission_id, get_current_telegram_origin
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
from telegram_infrastructure import TelegramRuntime
from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue


_CONSOLE_LOCK = threading.RLock()


def request_authorization(operation, approval_broker):
    mission_id = get_current_mission_id()
    if approval_broker is None or mission_id is None:
        raise RuntimeError("A mission-bound Igor approval channel is required; operation denied.")
    return approval_broker.request(
        mission_id=mission_id,
        tool_name="run_tests",
        details={"operation": operation},
        origin=get_current_telegram_origin(),
    )


def request_patch_approval(approval_request, approval_broker):
    mission_id = get_current_mission_id()
    if approval_broker is None or mission_id is None:
        raise RuntimeError("A mission-bound Igor approval channel is required; patch denied.")
    return approval_broker.request(
        mission_id=mission_id,
        tool_name="apply_patch",
        details=approval_request,
        origin=get_current_telegram_origin(),
    )


def read_user_message(input_adapter, message_processor):
    with _CONSOLE_LOCK:
        raw_message = input_adapter.read_message()

    if raw_message is None:
        return None

    if raw_message.strip().lower() in {"exit", "quit"}:
        return None

    return message_processor.process(raw_message)


def main():
    workspace_path = Path(
        os.environ.get(
            "ILAN_WORKSPACE",
            str(Path.home() / "ilan-lab" / "ilan-workbench" / "workspace"),
        )
    ).expanduser()

    workspace_path.mkdir(parents=True, exist_ok=True)
    workspace = WorkspaceBoundary(workspace_path)
    telegram_runtime = None
    mission_lock = threading.Lock()
    approval_database = os.environ.get("ILAN_APPROVAL_DB")
    approval_broker = None
    approval_queue = None

    try:
        if approval_database:
            approval_queue = EventQueue(approval_database)
            approval_notifier = None
            telegram_token = os.environ.get("ILAN_TELEGRAM_BOT_TOKEN", "")
            telegram_chat_id = os.environ.get(
                "ILAN_TELEGRAM_ALLOWED_CHAT_ID", "-1004416890064"
            )
            if telegram_token:
                approval_notifier = TelegramApprovalNotifier(
                    token=telegram_token,
                    chat_id=telegram_chat_id,
                    ilan_bot_username=os.environ.get(
                        "ILAN_TELEGRAM_BOT_USERNAME", "IlanForChatBot"
                    ),
                    igor_bot_username=os.environ.get(
                        "ILAN_TELEGRAM_IGOR_BOT_USERNAME", "TowerForIgorBot"
                    ),
                )
            approval_broker = ApprovalBroker(
                approval_queue, notifier=approval_notifier
            )

        file_tools = FileTools(workspace)

        profile_registry = create_default_test_profile_registry()
        limits = ExecutionLimits(
            timeout_seconds=120,
            memory_bytes=512 * 1024 * 1024,
            cpu_cores=1.0,
        )

        authorization_manager = AuthorizationManager(
            approval_callback=lambda operation: request_authorization(
                operation, approval_broker
            )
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
        register_apply_patch(
            tool_registry, file_tools,
            lambda preview: request_patch_approval(preview, approval_broker),
        )
        register_run_tests(tool_registry, test_service, workspace, profile_registry)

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

        agent = AgentLoop(
            model_client=model_client,
            tool_registry=tool_registry,
            tool_dispatcher=dispatcher,
            system_prompt=(
                "You are Ilan, an AI agent working with the user. "
                "The user is the project architect and decision-maker. "
                "Help with analysis, architecture design, and technical work. "
                "Use the available tools when useful. "
                "You may read files, list files, run the registered pytest profile, "
                "and propose file changes using the apply_patch tool. "
                "When asked to inspect a file and suggest an improvement, "
                "analyze the actual file contents and identify a specific, "
                "small, justified improvement yourself. "
                "Explain the problem or opportunity, the proposed change, "
                "and its expected benefit. "
                "Do not ask the user to choose the type of improvement "
                "unless an important ambiguity genuinely prevents a sound decision. "
                "If the user asks only for a suggestion, do not modify the file. "
                "Every run_tests execution and proposed patch requires an explicit request-bound decision. ChatGPT is the primary reviewer and decision route; the Firefox extension is an independent user fallback. "
                "Never infer approval from free-form chat text. "
                "You cannot execute arbitrary shell commands. "
                "Never claim a tool action succeeded unless its result confirms it. "
                "Respond in Persian unless the user requests another language."
            ),
        )

        if os.environ.get("ILAN_TELEGRAM_BOT_TOKEN"):
            relay_ready = None
            if model_provider != "ollama":
                relay_ready = lambda: True
            telegram_runtime = TelegramRuntime.from_environment(
                agent=agent,
                mission_lock=mission_lock,
                relay_ready=relay_ready,
                approval_queue=approval_queue,
            )
            telegram_runtime.start()
            print("Telegram intake: active.")
        else:
            print("Telegram intake: disabled (bot token not configured).")

        print("\nIlan is ready.")
        print(f"Workspace: {workspace_path}")
        
        available_tools = [
            item["function"]["name"]
            for item in tool_registry.definitions()
        ]
        print(f"Available tools: {', '.join(available_tools)}")
        print(f"Igor approvals: {'shared queue configured; ChatGPT primary, Firefox fallback' if approval_broker else 'unavailable (gated tools fail closed)'}")

        print("Type 'exit' to stop.\n")

        input_adapter = CliInputAdapter()
        message_processor = MessageProcessor()

        while True:
            try:
                user_message = read_user_message(input_adapter, message_processor)

            except (EOFError, KeyboardInterrupt):
                print("\nIlan stopped.")
                break

            if user_message is None:
                print("Ilan stopped.")
                break

            if not user_message:
                continue


            try:
                with mission_lock:
                    answer = agent.run(user_message)
                print(f"\nIlan: {answer}\n")
            except (OpenRouterError, GeminiError, OllamaError, ConnectionError, TimeoutError) as exc:
                print(f"\nIlan: درخواست متوقف شد. خطای ارتباط با {model_provider}:")
                print(exc)
                print("هیچ تلاش مجدد خودکاری انجام نمی‌شود.")
                print("منتظر پیام بعدی شما هستم.\n")

            except Exception as exc:
                print(f"\nRunner error: {type(exc).__name__}: {exc}\n")

    finally:
        if telegram_runtime is not None:
            telegram_runtime.stop()
        workspace.close()


if __name__ == "__main__":
    main()
