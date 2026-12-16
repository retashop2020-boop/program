from __future__ import annotations

from types import SimpleNamespace

import pytest

from manifest_core.activation_gate import (
    RuntimeActivationError, RuntimeActivationGate, RuntimeActivationGrant,
)
from manifest_core.distribution_ownership import DistributionOwnershipResult
from manifest_core.inventory_scanner import InventoryScanResult
from manifest_core.preflight import PythonRuntimePreflightResult
from manifest_core.release_verifier_v2 import VerifiedReleaseV2
from manifest_core.runtime_identity import (
    PythonRuntimeIdentity, RuntimeIdentityVerification,
)


def make_result():
    identity = PythonRuntimeIdentity(
        implementation="CPython", version="3.10.12", cache_tag="cpython-310",
        sys_platform="linux", machine="x86_64", soabi="cpython-310-x86_64-linux-gnu",
        executable="/opt/ilan/.venv/bin/python3.10", prefix="/opt/ilan/.venv",
    )
    manifest = {
        "build_id": "activation-test",
        "python_runtime": {
            "runtime_id": "runtime-main", "environment_id": "python-main",
            "identity": identity.as_dict(),
            "stdlib_allowlist": ["math"],
            "external_dependencies": [],
            "modules": [
                {"module_name": "ilan_tool", "artifact_id": "module", "kind": "module"},
                {"module_name": "ilan_pkg", "artifact_id": "package", "kind": "package"},
            ],
            "resources": [{"package_name": "ilan_pkg", "relative_path": "data.json",
                           "artifact_id": "resource"}],
        },
    }
    release = VerifiedReleaseV2(
        release_path="/unused/release", manifest=manifest, inventory={},
        manifest_sha256="a" * 64, signature_sha256="b" * 64,
        artifacts={
            "module": SimpleNamespace(content=b"verified module bytes"),
            "package": SimpleNamespace(content=b"verified package bytes"),
            "resource": SimpleNamespace(content=b"verified resource bytes"),
        },
        files=("manifest.json", "manifest.sig"),
    )
    runtime_verification = RuntimeIdentityVerification("runtime-main", "python-main", identity)
    scan = InventoryScanResult(
        environment_root=identity.prefix, environment_id="python-main",
        files=(), scanned_roots=(),
    )
    ownership = DistributionOwnershipResult(environment_scan=scan, distributions=())
    return PythonRuntimePreflightResult(release, runtime_verification, ownership)


class SameIdentity:
    def verify(self, manifest):
        return make_result().runtime_identity


class ChangedIdentity:
    def verify(self, manifest):
        result = make_result().runtime_identity
        changed = PythonRuntimeIdentity(**{
            **result.identity.as_dict(), "prefix": "/opt/other/env"
        })
        return RuntimeIdentityVerification("runtime-main", "python-main", changed)


def test_gate_requires_complete_preflight_and_verified_release():
    gate = RuntimeActivationGate(identity_verifier=SameIdentity())
    with pytest.raises(RuntimeActivationError, match="genuine"):
        gate.authorize(object())
    incomplete = PythonRuntimePreflightResult(make_result().verified_release, None, None)
    with pytest.raises(RuntimeActivationError, match="Runtime Identity evidence"):
        gate.authorize(incomplete)


def test_activation_grant_cannot_be_constructed_without_gate_authority():
    with pytest.raises(RuntimeActivationError, match="only be issued"):
        RuntimeActivationGrant(object())


def test_gate_rechecks_identity_and_rejects_changed_interpreter():
    with pytest.raises(RuntimeActivationError, match="changed after Preflight"):
        RuntimeActivationGate(identity_verifier=ChangedIdentity()).authorize(make_result())


def test_gate_returns_only_verified_bytes_and_declared_mappings():
    grant = RuntimeActivationGate(identity_verifier=SameIdentity()).authorize(make_result())
    bundle = grant.claim()
    assert bundle.read_module("ilan_tool") == b"verified module bytes"
    assert bundle.read_resource("ilan_pkg", "data.json") == b"verified resource bytes"
    assert bundle.read_artifact("module") == b"verified module bytes"
    assert bundle.package_names == frozenset({"ilan_pkg"})
    assert bundle.stdlib_allowlist == frozenset({"math"})
    assert bundle.external_import_owners == {}
    assert bundle.environment_prefix == "/opt/ilan/.venv"
    with pytest.raises(TypeError):
        bundle.artifacts["tampered"] = b"bad"
    with pytest.raises(RuntimeActivationError, match="not declared"):
        bundle.read_module("unlisted")
    with pytest.raises(RuntimeActivationError, match="already been consumed"):
        grant.claim()


def test_gate_does_not_expose_release_paths_as_loader_sources():
    bundle = RuntimeActivationGate(identity_verifier=SameIdentity()).authorize(make_result()).claim()
    assert not hasattr(bundle, "release_path")
    assert not hasattr(bundle, "open")


def test_activation_grant_claim_is_thread_safe():
    from concurrent.futures import ThreadPoolExecutor

    grant = RuntimeActivationGate(identity_verifier=SameIdentity()).authorize(make_result())

    def claim():
        try:
            return grant.claim()
        except RuntimeActivationError:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: claim(), range(8)))
    assert sum(item is not None for item in results) == 1
