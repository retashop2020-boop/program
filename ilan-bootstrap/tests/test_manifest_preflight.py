from __future__ import annotations

from types import SimpleNamespace

import pytest

from manifest_core.distribution_ownership import DistributionOwnershipError
from manifest_core.inventory_scanner import InventoryScanError
from manifest_core.preflight import PreflightVerificationError, PythonRuntimePreflight


class FakeReleaseVerifier:
    def __init__(self, events, error=None):
        self.events, self.error = events, error

    def verify(self, release_root, trusted_keys, *, now=None):
        self.events.append("release")
        if self.error:
            raise self.error
        return SimpleNamespace(manifest={"manifest_version": 2}, inventory={"files": []})


class FakeIdentityVerifier:
    def __init__(self, events, error=None):
        self.events, self.error = events, error

    def verify(self, manifest):
        self.events.append("identity")
        if self.error:
            raise self.error
        return SimpleNamespace(
            runtime_id="runtime-main", environment_id="python-main",
            identity=SimpleNamespace(prefix="/environment"),
        )


class FakeOwnershipVerifier:
    def __init__(self, events, error=None):
        self.events, self.error = events, error

    def verify(self, environment_root, inventory, manifest):
        self.events.append("inventory_scan_then_ownership")
        if self.error:
            raise self.error
        return SimpleNamespace(environment_scan=SimpleNamespace(
            environment_root="/environment", environment_id="python-main", files=()
        ))


def make_preflight(events, release_error=None, identity_error=None, ownership_error=None):
    return PythonRuntimePreflight(
        release_verifier=FakeReleaseVerifier(events, release_error),
        identity_verifier=FakeIdentityVerifier(events, identity_error),
        ownership_verifier=FakeOwnershipVerifier(events, ownership_error),
    )


def test_preflight_runs_all_gates_in_order_and_returns_evidence():
    events = []
    result = make_preflight(events).verify("/release", {}, "/environment")
    assert events == ["release", "identity", "inventory_scan_then_ownership"]
    assert result.runtime_identity.runtime_id == "runtime-main"
    assert result.inventory_scan.environment_root == "/environment"


@pytest.mark.parametrize(
    ("stage", "release_error", "identity_error", "ownership_error", "expected_events"),
    [
        ("release", RuntimeError("bad release"), None, None, ["release"]),
        ("runtime_identity", None, RuntimeError("wrong interpreter"), None,
         ["release", "identity"]),
        ("inventory_scan", None, None, InventoryScanError("environment mismatch"),
         ["release", "identity", "inventory_scan_then_ownership"]),
        ("distribution_ownership", None, None, DistributionOwnershipError("RECORD mismatch"),
         ["release", "identity", "inventory_scan_then_ownership"]),
    ],
)
def test_preflight_fails_closed_at_first_failed_stage(
    stage, release_error, identity_error, ownership_error, expected_events
):
    events = []
    preflight = make_preflight(events, release_error, identity_error, ownership_error)
    with pytest.raises(PreflightVerificationError) as caught:
        preflight.verify("/release", {}, "/environment")
    assert caught.value.stage == stage
    assert events == expected_events


def test_preflight_rejects_environment_root_not_matching_sys_prefix():
    events = []
    preflight = make_preflight(events)
    preflight._ownership_verifier.verify = lambda *args: SimpleNamespace(
        environment_scan=SimpleNamespace(
            environment_root="/different/environment", environment_id="python-main", files=()
        )
    )
    with pytest.raises(PreflightVerificationError) as caught:
        preflight.verify("/release", {}, "/different/environment")
    assert caught.value.stage == "environment_binding"


def test_preflight_public_api_is_exported():
    from manifest_core import PythonRuntimePreflight as ExportedPreflight
    from manifest_core import PythonRuntimePreflightResult as ExportedResult
    assert ExportedPreflight is PythonRuntimePreflight
    assert ExportedResult.__name__ == "PythonRuntimePreflightResult"
