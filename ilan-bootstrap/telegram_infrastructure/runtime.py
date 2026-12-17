from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .adapter import TelegramUpdateAdapter
from .approval_commands import TelegramApprovalCommandParser
from .poller import TelegramBotPoller
from .queue import TelegramEventQueue
from .worker import IlanMessageHandler, TelegramEventWorker


class TelegramRuntime:
    """Own the Telegram poller/worker threads for one Ilan process."""

    def __init__(
        self,
        *,
        agent,
        token: str,
        relay_url: str,
        relay_token: str,
        database: str | Path,
        allowed_sender_id: int | str,
        allowed_chat_id: int | str,
        mission_lock: threading.Lock,
        relay_ready: Callable[[], bool] | None = None,
        poll_timeout: int = 25,
        transport=None,
        approval_queue=None,
        ilan_bot_username: str = "IlanForChatBot",
    ):
        if not token:
            raise ValueError("Telegram bot token is required")
        if not relay_url:
            raise ValueError("Relay URL is required")
        if not relay_token and relay_ready is None:
            raise ValueError("Relay token is required when no readiness callback is provided")

        self.queue = TelegramEventQueue(database)
        adapter = TelegramUpdateAdapter(
            allowed_sender_id=allowed_sender_id,
            allowed_chat_id=allowed_chat_id,
        )
        approval_parser = (
            TelegramApprovalCommandParser(
                allowed_sender_id=allowed_sender_id,
                allowed_chat_id=allowed_chat_id,
                ilan_bot_username=ilan_bot_username,
            )
            if approval_queue is not None else None
        )
        self.poller = TelegramBotPoller(
            token=token,
            adapter=adapter,
            queue=self.queue,
            poll_timeout=poll_timeout,
            transport=transport,
            approval_command_parser=approval_parser,
            approval_queue=approval_queue,
        )
        self.worker = TelegramEventWorker(
            self.queue,
            IlanMessageHandler(agent),
        )
        self.relay_url = relay_url.rstrip("/")
        self.relay_token = relay_token
        self.mission_lock = mission_lock
        self._relay_ready_callback = relay_ready
        self._stop = threading.Event()
        self._poll_thread = None
        self._worker_thread = None

    @classmethod
    def from_environment(
        cls, *, agent, mission_lock, relay_ready=None, approval_queue=None
    ):
        token = os.environ.get("ILAN_TELEGRAM_BOT_TOKEN", "")
        relay_url = os.environ.get(
            "ILAN_OLLAMA_URL", "http://172.24.32.1:18765"
        )
        relay_token = os.environ.get("ILAN_RELAY_TOKEN", "")
        database = (
            approval_queue.database
            if approval_queue is not None
            else os.environ.get(
                "ILAN_TELEGRAM_QUEUE_DB",
                str(
                    Path.home()
                    / "ilan-lab"
                    / "ilan-workbench"
                    / "workspace"
                    / "telegram-infrastructure"
                    / "events.sqlite3"
                ),
            )
        )
        return cls(
            agent=agent,
            token=token,
            relay_url=relay_url,
            relay_token=relay_token,
            database=database,
            allowed_sender_id=os.environ.get(
                "ILAN_TELEGRAM_ALLOWED_SENDER_ID", "9226165876"
            ),
            allowed_chat_id=os.environ.get(
                "ILAN_TELEGRAM_ALLOWED_CHAT_ID", "-1004416890064"
            ),
            mission_lock=mission_lock,
            relay_ready=relay_ready,
            approval_queue=approval_queue,
            ilan_bot_username=os.environ.get(
                "ILAN_TELEGRAM_BOT_USERNAME", "IlanForChatBot"
            ),
        )

    def start(self) -> None:
        if self._poll_thread is not None or self._worker_thread is not None:
            raise RuntimeError("Telegram runtime is already started")
        self._stop.clear()
        self._poll_thread = threading.Thread(
            target=self._poll_loop,
            name="ilan-telegram-poller",
            daemon=True,
        )
        self._worker_thread = threading.Thread(
            target=self._worker_loop,
            name="ilan-telegram-worker",
            daemon=True,
        )
        self._poll_thread.start()
        self._worker_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._poll_thread is not None and self._poll_thread is not threading.current_thread():
            self._poll_thread.join(timeout=1.0)
        # Do not close WorkspaceBoundary while a Telegram mission is using it.
        if self._worker_thread is not None and self._worker_thread is not threading.current_thread():
            self._worker_thread.join()

    def process_one_if_ready(self):
        """Leave queued work untouched until Relay and the mission slot are ready."""
        if not self._relay_is_ready():
            return None
        if not self.mission_lock.acquire(blocking=False):
            return None
        try:
            return self.worker.run_once()
        finally:
            self.mission_lock.release()

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            try:
                result = self.poller.poll_once()
                if result["accepted"]:
                    print(
                        "Telegram: queued "
                        f"{result['accepted']} accepted message(s)."
                    )
            except Exception as exc:
                print(f"Telegram polling unavailable: {type(exc).__name__}.")
                self._stop.wait(2.0)

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                result = self.process_one_if_ready()
            except Exception as exc:
                print(f"Telegram worker error: {type(exc).__name__}.")
                self._stop.wait(1.0)
                continue
            if result is None:
                self._stop.wait(0.5)
            elif result["status"] == "processed":
                print(f"Telegram mission processed: {result['event_id']}.")
            elif result["status"] == "failed":
                print(
                    "Telegram mission interrupted for manual review: "
                    f"{result['event_id']} ({result['error_type']})."
                )

    def _relay_is_ready(self) -> bool:
        if self._relay_ready_callback is not None:
            try:
                return bool(self._relay_ready_callback())
            except Exception:
                return False

        request = Request(
            self.relay_url + "/api/chat",
            data=b"{}",
            headers={
                "Content-Type": "text/plain",
                "X-Relay-Token": self.relay_token,
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=2):
                return False
        except HTTPError as exc:
            # Relay authenticates first; 415 proves it is reachable and the
            # supplied token is valid without invoking Ollama.
            return exc.code == 415
        except (OSError, URLError, TimeoutError):
            return False
