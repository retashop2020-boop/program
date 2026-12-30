from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

if __package__:
    from .event_queue import EventQueue
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from event_queue import EventQueue

HOST_NAME = "com.ilan.telegram_reply_watcher"
MAX_MESSAGE_BYTES = 1024 * 1024
APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
PID_PATH = APP_DIR / "bridge.pid"


def read_exact(stream, size: int) -> bytes | None:
    chunks = bytearray()
    while len(chunks) < size:
        part = stream.read(size - len(chunks))
        if not part:
            if not chunks:
                return None
            raise EOFError("Incomplete native messaging frame")
        chunks.extend(part)
    return bytes(chunks)


def read_message(stream) -> dict[str, Any] | None:
    header = read_exact(stream, 4)
    if header is None:
        return None
    size = struct.unpack("=I", header)[0]
    if size > MAX_MESSAGE_BYTES:
        raise ValueError("Native message exceeds size limit")
    payload = read_exact(stream, size)
    if payload is None:
        raise EOFError("Missing native message payload")
    message = json.loads(payload.decode("utf-8"))
    if not isinstance(message, dict):
        raise ValueError("Native message must be a JSON object")
    return message


def write_message(stream, message: dict[str, Any]) -> None:
    payload = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_MESSAGE_BYTES:
        raise ValueError("Native response exceeds size limit")
    stream.write(struct.pack("=I", len(payload)))
    stream.write(payload)
    stream.flush()


def default_database_path() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "Ilan" / "TelegramReplyWatcher" / "events.sqlite3"
    return Path.home() / ".local" / "share" / "ilan" / "telegram-reply-watcher" / "events.sqlite3"


class BridgeController:
    def _config(self) -> dict[str, str]:
        if not CONFIG_PATH.exists():
            raise RuntimeError("Native host configuration missing; reinstall the host")
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    @staticmethod
    def _pid_running(pid: int) -> bool:
        try:
            result = subprocess.run(
                ["tasklist.exe", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=5,
            )
            return result.returncode == 0 and f'"{pid}"' in result.stdout
        except (OSError, subprocess.SubprocessError):
            return False

    def status(self) -> dict[str, Any]:
        try:
            pid = int(PID_PATH.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return {"running": False}
        if self._pid_running(pid):
            return {"running": True, "pid": pid}
        PID_PATH.unlink(missing_ok=True)
        return {"running": False}

    def start(self) -> dict[str, Any]:
        current = self.status()
        if current["running"]:
            return current
        config = self._config()
        powershell = str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
        command = [
            powershell, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
            "-ExecutionPolicy", "Bypass", "-File", config["bridge_script"],
            "-PythonPath", config["python_path"], "-ProjectRoot", config["project_root"],
        ]
        # Keep the child attached to normal Windows process semantics; PowerShell is hidden via -WindowStyle.
        # DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP can interfere with inherited stdio on some hosts.
        flags = subprocess.CREATE_NO_WINDOW
        log_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Ilan" / "TelegramReplyWatcher"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "bridge.log"
        try:
            with log_path.open("a", encoding="utf-8", errors="replace") as log_file:
                log_file.write("\n--- Bridge launch requested ---\n")
                log_file.flush()
                process = subprocess.Popen(
                    command, cwd=str(log_dir), stdin=subprocess.DEVNULL,
                    stdout=log_file, stderr=subprocess.STDOUT,
                    creationflags=flags, close_fds=True,
                )
        except Exception as exc:
            with log_path.open("a", encoding="utf-8", errors="replace") as log_file:
                log_file.write(f"Bridge launch failed: {type(exc).__name__}: {exc}\n")
            raise
        PID_PATH.write_text(str(process.pid), encoding="ascii")
        return {"running": True, "pid": process.pid, "started": True}

    def stop(self) -> dict[str, Any]:
        current = self.status()
        if not current["running"]:
            return {"running": False, "stopped": False}
        result = subprocess.run(
            ["taskkill.exe", "/PID", str(current["pid"]), "/T", "/F"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0:
            raise RuntimeError("Could not stop Bridge process tree")
        PID_PATH.unlink(missing_ok=True)
        return {"running": False, "stopped": True}


class NativeHost:
    def __init__(self, queue: EventQueue):
        self.queue = queue
        self.bridge = BridgeController()

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        command = request.get("command")
        if command == "ping":
            return {"ok": True, "host": HOST_NAME}
        if command == "queue_status":
            counts = self.queue.status_counts()
            return {"ok": True, "queued": counts["total"], **counts}
        if command == "queue_diagnostics":
            return {"ok": True, **self.queue.diagnostic_snapshot()}
        if command == "pending_approvals":
            return {"ok": True, "approvals": self.queue.pending_approvals()}
        if command == "approval_request_status":
            try:
                request_id = str(request["request_id"])
            except (KeyError, TypeError, ValueError):
                return {"ok": False, "error": "invalid approval request id"}
            approval = self.queue.get_approval_request(request_id)
            if approval is None:
                return {"ok": False, "error": "approval request not found"}
            return {
                "ok": True,
                "request_id": approval["request_id"],
                "payload_hash": approval["payload_hash"],
                "status": approval["status"],
                "expires_at": approval["expires_at"],
                "delivery_expires_at": approval["delivery_expires_at"],
            }
        if command == "record_delivery_stage":
            stage = str(request.get("stage", ""))
            outcome = str(request.get("outcome", ""))
            detail = str(request.get("detail", ""))
            request_id = request.get("request_id")
            event_key = request.get("event_key")
            recorded = self.queue.record_delivery_stage(
                stage, outcome, detail,
                request_id=str(request_id) if request_id else None,
                event_key=str(event_key) if event_key else None,
            )
            return {"ok": recorded, "recorded": recorded}
        if command == "record_approval_delivery_receipt":
            try:
                request_id = str(request["request_id"])
                destination = str(request["destination"])
                outcome = str(request["outcome"])
                detail = str(request.get("detail", ""))
            except (KeyError, TypeError, ValueError):
                return {"ok": False, "recorded": False, "error": "invalid delivery receipt"}
            recorded = self.queue.record_approval_delivery_receipt(
                request_id, destination, outcome, detail
            )
            return {"ok": recorded, "recorded": recorded}
        if command == "approval_packet_for_event":
            try:
                chat_id = str(request["chat_id"])
                origin_message_id = str(request["original_message_id"])
                header_message_id = str(request["message_id"])
            except (KeyError, TypeError, ValueError):
                return {"ok": False, "packet": None, "error": "invalid approval event binding"}
            packet = self.queue.get_approval_packet_for_event(
                chat_id, origin_message_id, header_message_id
            )
            if packet and packet.get("status") == "pending":
                return {"ok": False, "pending": True, "packet": None}
            return {"ok": packet is not None, "pending": False, "packet": packet}
        if command == "process_approval_decisions":
            return {
                "ok": True,
                **self.queue.process_pending_approval_decisions(),
            }
        if command == "decide_approval":
            try:
                request_id = str(request["request_id"])
                payload_hash = str(request["payload_hash"])
                decision = str(request["decision"])
            except (KeyError, TypeError, ValueError):
                return {"ok": False, "error": "invalid approval decision"}
            accepted = self.queue.decide_approval(
                request_id, payload_hash, decision
            )
            return {"ok": accepted, "accepted": accepted}
        if command == "queue_chatgpt_approval_decision":
            try:
                request_id = str(request["request_id"])
                payload_hash = str(request["payload_hash"])
                decision = str(request["decision"])
            except (KeyError, TypeError, ValueError):
                return {"ok": False, "queued": False, "error": "invalid approval decision"}
            queued = self.queue.queue_chatgpt_approval_reply(
                request_id, payload_hash, decision
            )
            return {"ok": queued, "queued": queued}
        if command == "bridge_status":
            return {"ok": True, **self.bridge.status()}
        if command == "bridge_start":
            return {"ok": True, **self.bridge.start()}
        if command == "bridge_stop":
            return {"ok": True, **self.bridge.stop()}
        if command == "lease_next":
            event = self.queue.lease_next()
            return {"ok": True, "event": event}
        if command == "ack_approval_not_pending":
            try:
                event_id = int(request["id"])
                lease_token = str(request["lease_token"])
                request_id = str(request["request_id"])
                payload_hash = str(request["payload_hash"])
                detail = str(request.get("detail", ""))[:500]
            except (KeyError, TypeError, ValueError):
                return {"ok": False, "error": "invalid non-pending approval acknowledgement"}
            return {"ok": self.queue.ack_approval_not_pending(
                event_id, lease_token, request_id, payload_hash, detail=detail
            )}
        if command in {"ack", "nack"}:
            try:
                event_id = int(request["id"])
                lease_token = str(request["lease_token"])
            except (KeyError, TypeError, ValueError):
                return {"ok": False, "error": "invalid lease acknowledgement"}
            if command == "ack":
                outcome = str(request.get("outcome", ""))
                detail = str(request.get("detail", ""))[:500]
                return {"ok": self.queue.ack(
                    event_id, lease_token, outcome=outcome, detail=detail
                )}
            return {"ok": self.queue.nack(event_id, lease_token)}
        return {"ok": False, "error": "unknown command"}


def serve(input_stream=None, output_stream=None, queue: EventQueue | None = None):
    input_stream = input_stream or sys.stdin.buffer
    output_stream = output_stream or sys.stdout.buffer
    queue = queue or EventQueue(default_database_path())
    host = NativeHost(queue)

    while True:
        try:
            request = read_message(input_stream)
            if request is None:
                return
            response = host.handle(request)
            write_message(output_stream, response)
        except Exception as exc:
            print(f"Native host error: {exc}", file=sys.stderr, flush=True)
            write_message(output_stream, {"ok": False, "error": "host error"})


if __name__ == "__main__":
    serve()
