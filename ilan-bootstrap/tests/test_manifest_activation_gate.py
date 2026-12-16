from __future__ import annotations

from types import SimpleNamespace

import pytest

from manifest_core.activation_gate import RuntimeActivationError, RuntimeActivationGate
from manifest_core.preflight import PythonRuntimePreflightResult
from manifest_core.release_verifier_v2 import VerifiedReleaseV2


def make_result():
    manifest = {
        "build_id": "activation-test",
        "python_runtime": {
            "runtime_id": "runtime-main",
            "environment_id": "python-main",
            "modules": [{"module_name": "ilan_tool", "artifact_id": "module"}],
            "resources": [{"package_name": "ilan_pkg", "relative_path": "data.json",
                           "artifact_id": "resource"}],
        },
    }
    release = VerifiedReleaseV2(
        release_path="/unused/release", manifest=manifest, inventory={},
        manifest_sha256="a" * 64, signature_sha256="b" * 64,
        artifacts={
            "module": SimpleNamespace(content=b"verified module bytes"),
            "resource": SimpleNamespace(content=b"verified resource bytes"),
        },
        files=("manifest.json", "manifest.sig"),
    )
    identity = SimpleNamespace(identity="same")
    ownership = SimpleNamespace(environment_scan=SimpleNamespace(files=()))
    return PythonRuntimePreflightResult(release, identity, ownership)


class SameIdentity:
    def verify(self, manifest):
        return SimpleNamespace(identity="same")


class ChangedIdentity:
    def verify(self, manifest):
        return SimpleNamespace(identity="changed")


def test_gate_requires_complete_preflight_and_verified_release():
    gate = RuntimeActivationGate(identity_verifier=SameIdentity())
    with pytest.raises(RuntimeActivationError, match="genuine"):
        gate.authorize(object())
    incomplete = PythonRuntimePreflightResult(make_result().verified_release, None, None)
    with pytest.raises(RuntimeActivationError, match="incomplete"):
        gate.authorize(incomplete)


def test_gate_rechecks_identity_and_rejects_changed_interpreter():
    with pytest.raises(RuntimeActivationError, match="changed after Preflight"):
        RuntimeActivationGate(identity_verifier=ChangedIdentity()).authorize(make_result())


def test_gate_returns_only_verified_bytes_and_declared_mappings():
    grant = RuntimeActivationGate(identity_verifier=SameIdentity()).authorize(make_result())
    bundle = grant.claim()
    assert bundle.read_module("ilan_tool") == b"verified module bytes"
    assert bundle.read_resource("ilan_pkg", "data.json") == b"verified resource bytes"
    assert bundle.read_artifact("module") == b"verified module bytes"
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
