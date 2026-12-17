import json

import pytest

from core.approval_client import ApprovalUnavailable, RelayApprovalClient
from core.approval_broker import ApprovalBroker


class FakeResponse:
    def __init__(self, payload):
        self.body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def test_client_waits_for_explicit_extension_approval():
    digest = ApprovalBroker.digest("apply_patch", "Apply patch", {"path": "a.py"})
    replies = [
        {"ok": True, "request_id": "req-1", "digest": digest},
        {"ok": True, "request_id": "req-1", "digest": digest, "status": "pending"},
        {"ok": True, "request_id": "req-1", "digest": digest, "status": "approved"},
    ]
    calls = []

    def transport(request, timeout):
        calls.append((request.full_url, request.headers, json.loads(request.data)))
        return FakeResponse(replies.pop(0))

    client = RelayApprovalClient(
        "http://127.0.0.1:18765", "relay-token",
        timeout_seconds=2, poll_interval=0, transport=transport,
    )
    assert client.request_approval("apply_patch", "Apply patch", {"path": "a.py"}) is True
    assert calls[0][0].endswith("/__relay/approval/request")
    assert calls[0][2]["tool_name"] == "apply_patch"
    assert calls[1][0].endswith("/__relay/approval/result")


def test_client_fails_closed_when_relay_is_unavailable():
    def unavailable(*args, **kwargs):
        raise OSError("offline")

    client = RelayApprovalClient(
        "http://127.0.0.1:18765", "relay-token", transport=unavailable
    )
    with pytest.raises(ApprovalUnavailable):
        client.request_approval("run_tests", "Run tests", {})


def test_client_requires_relay_credentials():
    with pytest.raises(ValueError):
        RelayApprovalClient("http://127.0.0.1:18765", "")
