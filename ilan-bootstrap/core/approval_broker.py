from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
import uuid
from typing import Any


class ApprovalBroker:
    """In-memory, single-use Igor approval requests owned by one Relay process."""

    def __init__(self, *, clock=None, max_pending=8, default_ttl=300):
        self._clock = clock or time.monotonic
        self._max_pending = max_pending
        self._default_ttl = default_ttl
        self._lock = threading.RLock()
        self._changed = threading.Condition(self._lock)
        self._requests = {}

    @staticmethod
    def digest(tool_name: str, operation: str, arguments: dict[str, Any]) -> str:
        canonical = json.dumps(
            {"tool_name": tool_name, "operation": operation, "arguments": arguments},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def create(self, tool_name, operation, arguments, ttl=None):
        if not isinstance(tool_name, str) or not tool_name or len(tool_name) > 128:
            raise ValueError("invalid tool_name")
        if not isinstance(operation, str) or not operation.strip() or len(operation) > 12000:
            raise ValueError("invalid operation")
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")
        encoded = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
        if len(encoded.encode("utf-8")) > 48000:
            raise ValueError("approval arguments exceed size limit")
        lifetime = self._default_ttl if ttl is None else ttl
        if isinstance(lifetime, bool) or not isinstance(lifetime, int) or not 1 <= lifetime <= 900:
            raise ValueError("invalid approval lifetime")
        request_id = uuid.uuid4().hex
        digest = self.digest(tool_name, operation, arguments)
        now = self._clock()
        item = {
            "request_id": request_id,
            "tool_name": tool_name,
            "operation": operation,
            "arguments": arguments,
            "digest": digest,
            "status": "pending",
            "created_at": now,
            "expires_at": now + lifetime,
            "decision": None,
        }
        with self._changed:
            self._expire_locked()
            if sum(x["status"] == "pending" for x in self._requests.values()) >= self._max_pending:
                raise RuntimeError("approval queue is full")
            self._requests[request_id] = item
            self._changed.notify_all()
        return self.public(item)

    @staticmethod
    def public(item):
        return {key: item[key] for key in (
            "request_id", "tool_name", "operation", "arguments",
            "digest", "status", "expires_at",
        )}

    def pending(self):
        with self._lock:
            self._expire_locked()
            return [self.public(item) for item in self._requests.values()
                    if item["status"] == "pending"]

    def decide(self, request_id, digest, decision):
        if not isinstance(request_id, str) or not request_id or len(request_id) > 64:
            return False
        if decision not in ("approve", "reject"):
            return False
        with self._changed:
            self._expire_locked()
            item = self._requests.get(request_id)
            if item is None or item["status"] != "pending":
                return False
            if not isinstance(digest, str) or not secrets.compare_digest(digest, item["digest"]):
                return False
            item["status"] = "approved" if decision == "approve" else "rejected"
            item["decision"] = decision
            self._changed.notify_all()
            return True

    def result(self, request_id):
        if not isinstance(request_id, str) or not request_id or len(request_id) > 64:
            return None
        with self._lock:
            self._expire_locked()
            item = self._requests.get(request_id)
            if item is None:
                return None
            return {"request_id": request_id, "status": item["status"],
                    "digest": item["digest"], "decision": item["decision"]}

    def _expire_locked(self):
        now = self._clock()
        for item in self._requests.values():
            if item["status"] == "pending" and item["expires_at"] <= now:
                item["status"] = "expired"
        cutoff = now - 900
        self._requests = {
            key: item for key, item in self._requests.items()
            if item["status"] == "pending" or item["created_at"] >= cutoff
        }
