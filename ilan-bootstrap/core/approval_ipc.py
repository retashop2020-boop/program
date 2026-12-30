from __future__ import annotations

import json
import math
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

DEFAULT_RELAY_URL = "http://172.24.32.1:18765"
MAX_RPC_REQUEST_BYTES = 1024 * 1024
MAX_RPC_RESPONSE_BYTES = 16 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 5.0

_RPC_SCHEMAS = {
    "create_approval_request": (
        {"request_id", "mission_id", "tool_name", "details", "timeout_seconds"},
        {"origin", "delivery_timeout_seconds"},
    ),
    "record_approval_header": (
        {"request_id", "chat_id", "header_message_id"},
        set(),
    ),
    "record_approval_notification": (
        {"request_id", "chat_id", "message_id"},
        {"header_message_id"},
    ),
    "clear_approval_header": ({"request_id"}, set()),
    "enqueue_approval_request_event": ({"request_id"}, set()),
    "enqueue_approval_decision": ({"decision"}, set()),
    "has_pending_approvals": (set(), set()),
    "pending_approvals": (set(), {"limit"}),
    "get_approval_request": ({"request_id"}, set()),
    "get_approval_delivery_receipt": ({"request_id"}, {"destination"}),
    "expire_approval_request": ({"request_id"}, set()),
}


class ApprovalIPCError(RuntimeError):
    """Sanitized failure returned by the authenticated Windows approval relay."""


def _require_string(arguments, name, *, maximum=512, pattern=None):
    value = arguments.get(name)
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ValueError("INVALID_" + name.upper())
    if pattern is not None:
        import re
        if re.fullmatch(pattern, value) is None:
            raise ValueError("INVALID_" + name.upper())


def validate_rpc_arguments(operation: str, arguments: dict) -> None:
    schema = _RPC_SCHEMAS.get(operation)
    if schema is None:
        raise ValueError("UNKNOWN_OPERATION")
    if not isinstance(arguments, dict):
        raise ValueError("ARGUMENTS_OBJECT_REQUIRED")
    required, optional = schema
    keys = set(arguments)
    if not required.issubset(keys) or not keys.issubset(required | optional):
        raise ValueError("INVALID_ARGUMENT_FIELDS")
    try:
        json.dumps(arguments, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("ARGUMENTS_NOT_JSON_SAFE") from None

    if operation in {
        "create_approval_request", "record_approval_header",
        "record_approval_notification", "clear_approval_header",
        "enqueue_approval_request_event", "get_approval_request",
        "expire_approval_request", "get_approval_delivery_receipt",
    }:
        _require_string(arguments, "request_id", maximum=32, pattern=r"[0-9a-f]{32}")

    if operation == "get_approval_delivery_receipt":
        destination = arguments.get("destination", "chatgpt")
        if destination not in {"chatgpt", "extension"}:
            raise ValueError("INVALID_DESTINATION")

    if operation == "create_approval_request":
        _require_string(arguments, "mission_id")
        _require_string(arguments, "tool_name", maximum=128)
        if not isinstance(arguments.get("details"), dict):
            raise ValueError("INVALID_DETAILS")
        timeout = arguments.get("timeout_seconds")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 86400:
            raise ValueError("INVALID_TIMEOUT_SECONDS")
        delivery_timeout = arguments.get("delivery_timeout_seconds")
        if delivery_timeout is not None and (
            isinstance(delivery_timeout, bool)
            or not isinstance(delivery_timeout, int)
            or not 1 <= delivery_timeout <= 86400
        ):
            raise ValueError("INVALID_DELIVERY_TIMEOUT_SECONDS")
        origin = arguments.get("origin")
        if origin is not None:
            if not isinstance(origin, dict) or set(origin) - {"chat_id", "message_id", "sender_id"}:
                raise ValueError("INVALID_ORIGIN")
            for key in ("chat_id", "message_id", "sender_id"):
                value = origin.get(key)
                if value is not None and (isinstance(value, bool) or not isinstance(value, (str, int))):
                    raise ValueError("INVALID_ORIGIN")
    elif operation == "record_approval_header":
        _require_string(arguments, "chat_id")
        _require_string(arguments, "header_message_id")
    elif operation == "record_approval_notification":
        _require_string(arguments, "chat_id")
        _require_string(arguments, "message_id")
        value = arguments.get("header_message_id")
        if value is not None and (not isinstance(value, str) or not value or len(value) > 128):
            raise ValueError("INVALID_HEADER_MESSAGE_ID")
    elif operation == "enqueue_approval_decision":
        decision = arguments.get("decision")
        required_decision = {
            "request_id", "payload_hash", "decision", "sender_id",
            "chat_id", "reply_to_message_id", "message_id",
        }
        allowed_decision = required_decision | {"decision_source", "recognized", "valid"}
        if not isinstance(decision, dict) or not required_decision.issubset(decision):
            raise ValueError("INVALID_DECISION")
        if set(decision) - allowed_decision:
            raise ValueError("INVALID_DECISION_FIELDS")
        _require_string(decision, "request_id", maximum=32, pattern=r"[0-9a-f]{32}")
        _require_string(decision, "payload_hash", maximum=64, pattern=r"[0-9a-f]{64}")
        if decision.get("decision") not in {"approved", "rejected"}:
            raise ValueError("INVALID_DECISION")
        for key in ("sender_id", "chat_id", "reply_to_message_id", "message_id"):
            _require_string(decision, key)
        source = decision.get("decision_source", "chatgpt_via_igor_bot")
        if source != "chatgpt_via_igor_bot":
            raise ValueError("INVALID_DECISION_SOURCE")
        if decision.get("recognized", True) is not True or decision.get("valid", True) is not True:
            raise ValueError("INVALID_DECISION_FLAGS")
    elif operation == "pending_approvals":
        limit = arguments.get("limit", 10)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("INVALID_LIMIT")


class ApprovalQueueClient:
    """WSL-side adapter; all approval SQLite operations execute behind Windows Relay."""

    def __init__(
        self,
        relay_url: str | None = None,
        relay_token: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ):
        self.relay_url = (relay_url or os.environ.get("ILAN_OLLAMA_URL") or DEFAULT_RELAY_URL).rstrip("/")
        self.relay_token = relay_token or os.environ.get("ILAN_RELAY_TOKEN", "")
        if not self.relay_token or len(self.relay_token) > 4096 or any(ch in self.relay_token for ch in "\r\n"):
            raise ValueError("ILAN_RELAY_TOKEN is required and must be a valid header value")
        parsed = urlsplit(self.relay_url)
        if (parsed.scheme != "http" or not parsed.netloc or parsed.username or parsed.password
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise ValueError("Relay URL must be an HTTP origin")
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("timeout must be positive")
        self.timeout = float(timeout)

    @classmethod
    def from_environment(cls):
        return cls()

    def _call(self, operation: str, **arguments):
        validate_rpc_arguments(operation, arguments)
        body = json.dumps(
            {"arguments": arguments}, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        if len(body) > MAX_RPC_REQUEST_BYTES:
            raise ValueError("Approval IPC request exceeds size limit")
        request = Request(
            self.relay_url + "/__relay/approval/" + operation,
            data=body,
            headers={
                "Content-Type": "application/json",
                "X-Relay-Token": self.relay_token,
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                status = response.status
                raw = response.read(MAX_RPC_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            status = exc.code
            raw = exc.read(MAX_RPC_RESPONSE_BYTES + 1)
        except (URLError, TimeoutError, OSError) as exc:
            raise ConnectionError("Windows approval Relay is unavailable") from exc
        if len(raw) > MAX_RPC_RESPONSE_BYTES:
            raise ApprovalIPCError("APPROVAL_RESPONSE_TOO_LARGE")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApprovalIPCError("INVALID_APPROVAL_RELAY_RESPONSE") from None
        if not isinstance(payload, dict):
            raise ApprovalIPCError("INVALID_APPROVAL_RELAY_RESPONSE")
        if status != 200 or payload.get("ok") is not True or "result" not in payload:
            code = payload.get("error")
            if not isinstance(code, str):
                code = "APPROVAL_RELAY_REQUEST_FAILED"
            reason = payload.get("reason")
            if (
                isinstance(reason, str) and reason.isascii()
                and 1 <= len(reason) <= 64
                and reason.replace("_", "").isalnum()
            ):
                raise ApprovalIPCError(f"{operation}: {code}: {reason}")
            raise ApprovalIPCError(f"{operation}: {code}")
        return payload["result"]

    def create_approval_request(self, **arguments):
        return self._call("create_approval_request", **arguments)

    def record_approval_header(self, request_id, chat_id, header_message_id):
        return self._call(
            "record_approval_header", request_id=request_id,
            chat_id=chat_id, header_message_id=header_message_id,
        )

    def record_approval_notification(self, request_id, chat_id, message_id, header_message_id=None):
        return self._call(
            "record_approval_notification", request_id=request_id,
            chat_id=chat_id, message_id=message_id,
            header_message_id=header_message_id,
        )

    def clear_approval_header(self, request_id):
        return self._call("clear_approval_header", request_id=request_id)

    def enqueue_approval_request_event(self, request_id):
        return self._call("enqueue_approval_request_event", request_id=request_id)

    def enqueue_approval_decision(self, decision):
        return self._call("enqueue_approval_decision", decision=decision)

    def has_pending_approvals(self):
        return self._call("has_pending_approvals")

    def pending_approvals(self, limit=10):
        return self._call("pending_approvals", limit=limit)

    def get_approval_request(self, request_id):
        return self._call("get_approval_request", request_id=request_id)

    def expire_approval_request(self, request_id):
        return self._call("expire_approval_request", request_id=request_id)

    def get_approval_delivery_receipt(self, request_id, destination="chatgpt"):
        return self._call(
            "get_approval_delivery_receipt",
            request_id=request_id,
            destination=destination,
        )
