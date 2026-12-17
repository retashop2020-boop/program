from __future__ import annotations

import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .approval_broker import ApprovalBroker


class ApprovalUnavailable(RuntimeError):
    pass


class RelayApprovalClient:
    """Fail-closed client for Igor approval decisions delivered by the Firefox extension."""

    def __init__(self, relay_url, relay_token, *, timeout_seconds=300, poll_interval=0.5, transport=None):
        if not relay_url or not relay_token:
            raise ValueError("Relay URL and token are required")
        self.relay_url = relay_url.rstrip("/")
        self.relay_token = relay_token
        self.timeout_seconds = timeout_seconds
        self.poll_interval = poll_interval
        self.transport = transport or urlopen

    @classmethod
    def from_environment(cls):
        return cls(
            os.environ.get("ILAN_OLLAMA_URL", "http://172.24.32.1:18765"),
            os.environ.get("ILAN_RELAY_TOKEN", ""),
        )

    def _post(self, path, payload, timeout=5):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = Request(
            self.relay_url + path, data=body,
            headers={"Content-Type": "application/json", "X-Relay-Token": self.relay_token},
            method="POST",
        )
        try:
            with self.transport(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, OSError, TimeoutError, ValueError) as exc:
            raise ApprovalUnavailable("Relay approval service is unavailable") from exc
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise ApprovalUnavailable("Relay rejected the approval operation")
        return result

    def request_approval(self, tool_name, operation, arguments):
        created = self._post("/__relay/approval/request", {
            "tool_name": tool_name, "operation": operation, "arguments": arguments,
            "ttl_seconds": self.timeout_seconds,
        })
        request_id = created.get("request_id")
        expected_digest = ApprovalBroker.digest(tool_name, operation, arguments)
        if (
            not isinstance(request_id, str) or not request_id
            or created.get("digest") != expected_digest
        ):
            raise ApprovalUnavailable("Relay returned an invalid approval request")
        deadline = time.monotonic() + self.timeout_seconds
        while time.monotonic() < deadline:
            result = self._post("/__relay/approval/result", {"request_id": request_id})
            if result.get("digest") != expected_digest:
                raise ApprovalUnavailable("Relay approval payload digest mismatch")
            status = result.get("status")
            if status == "approved":
                return True
            if status in ("rejected", "expired", "unknown"):
                return False
            time.sleep(self.poll_interval)
        return False
