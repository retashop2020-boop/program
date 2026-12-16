import copy

import pytest

from manifest_core import runtime_identity as identity_module
from manifest_core.runtime_identity import (
    PythonRuntimeIdentity,
    RuntimeIdentityError,
    RuntimeIdentityVerifier,
)


def valid_manifest(identity):
    digest = "a" * 64
    return {
        "manifest_version": 2, "build_id": "identity-test", "source_commit": "d" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "signing": {"algorithm": "Ed25519", "key_id": "test-key"},
        "artifacts": [
            {"artifact_id": "tool-py", "path": "ilan_tool.py", "sha256": digest},
            {"artifact_id": "wheel-jsonschema", "path": "wheels/jsonschema.whl", "sha256": "b" * 64},
            {"artifact_id": "inventory", "path": "inventory/python.json", "sha256": "c" * 64},
        ],
        "shared_components": [],
        "tools": [{"name": "read_file", "version": "1.0.0", "definition_hash": digest,
                   "implementation_hash": digest, "artifact_ids": ["tool-py"]}],
        "environments": [{"environment_id": "python-main", "kind": "python",
                          "identity": {"implementation_version": "3.10"}}],
        "dependencies": [{"tool_name": "read_file", "artifact_ids": ["tool-py"],
                          "shared_component_ids": [], "environment_ids": ["python-main"],
                          "external_dependency_ids": ["dep-jsonschema"]}],
        "python_runtime": {
            "runtime_id": "runtime-main", "environment_id": "python-main",
            "identity": identity,
            "stdlib_allowlist": ["json", "pathlib"],
            "modules": [{"module_name": "ilan_tool", "artifact_id": "tool-py", "kind": "module"}],
            "resources": [],
            "external_dependencies": [{
                "dependency_id": "dep-jsonschema", "distribution_name": "jsonschema",
                "version": "4.25.1", "wheel_artifact_id": "wheel-jsonschema",
                "wheel_sha256": "b" * 64, "import_names": ["jsonschema"],
            }],
            "inventory_artifact_id": "inventory",
        },
    }


def test_verifier_accepts_exact_current_interpreter(monkeypatch):
    actual = PythonRuntimeIdentity(
        implementation="CPython", version="3.10.12", cache_tag="cpython-310",
        sys_platform="linux", machine="x86_64", soabi="cpython-310-x86_64-linux-gnu",
        executable="/opt/ilan/.venv/bin/python3.10", prefix="/opt/ilan/.venv",
    )
    monkeypatch.setattr(identity_module, "_current_python_identity", lambda: actual)
    manifest = valid_manifest(actual.as_dict())
    result = RuntimeIdentityVerifier().verify(manifest)
    assert result.runtime_id == "runtime-main"
    assert result.environment_id == "python-main"
    assert result.identity == actual


@pytest.mark.parametrize(
    "field",
    ["implementation", "version", "cache_tag", "sys_platform", "machine", "soabi", "executable", "prefix"],
)
def test_verifier_rejects_each_identity_mismatch(monkeypatch, field):
    actual = PythonRuntimeIdentity(
        implementation="CPython", version="3.10.12", cache_tag="cpython-310",
        sys_platform="linux", machine="x86_64", soabi="cpython-310-x86_64-linux-gnu",
        executable="/opt/ilan/.venv/bin/python3.10", prefix="/opt/ilan/.venv",
    )
    expected = actual.as_dict()
    if field == "implementation":
        actual = PythonRuntimeIdentity(**{**actual.as_dict(), field: "PyPy"})
    elif field == "version":
        expected[field] = "3.11.0"
    elif field == "executable":
        expected[field] = "/opt/other/python"
    elif field == "prefix":
        expected[field] = "/opt/other/env"
    else:
        expected[field] = "different-value"
    monkeypatch.setattr(identity_module, "_current_python_identity", lambda: actual)
    with pytest.raises(RuntimeIdentityError) as error:
        RuntimeIdentityVerifier().verify(valid_manifest(expected))
    assert field in error.value.mismatches


def test_verifier_reports_all_mismatches_together(monkeypatch):
    actual = PythonRuntimeIdentity(
        implementation="CPython", version="3.10.12", cache_tag="cpython-310",
        sys_platform="linux", machine="x86_64", soabi="cpython-310-x86_64-linux-gnu",
        executable="/opt/ilan/.venv/bin/python3.10", prefix="/opt/ilan/.venv",
    )
    expected = actual.as_dict()
    expected["version"] = "3.11.0"
    expected["machine"] = "aarch64"
    monkeypatch.setattr(identity_module, "_current_python_identity", lambda: actual)
    with pytest.raises(RuntimeIdentityError) as error:
        RuntimeIdentityVerifier().verify(valid_manifest(expected))
    assert set(error.value.mismatches) == {"version", "machine"}


def test_verifier_rejects_invalid_manifest_before_reading_runtime(monkeypatch):
    called = False
    def fail_if_called():
        nonlocal called
        called = True
        raise AssertionError("runtime identity must not be read for invalid Manifest")
    monkeypatch.setattr(identity_module, "_current_python_identity", fail_if_called)
    manifest = valid_manifest({
        "implementation": "CPython", "version": "3.10.12", "cache_tag": "cpython-310",
        "sys_platform": "linux", "machine": "x86_64", "soabi": "cpython-310-x86_64-linux-gnu",
                "executable": "/opt/ilan/.venv/bin/python3.10",
                "prefix": "/opt/ilan/.venv",
    })
    manifest["manifest_version"] = 1
    with pytest.raises(ValueError):
        RuntimeIdentityVerifier().verify(manifest)
    assert called is False


def test_capture_rejects_missing_interpreter_identity(monkeypatch):
    monkeypatch.setattr(identity_module.sysconfig, "get_config_var", lambda name: None)
    with pytest.raises(RuntimeIdentityError, match="soabi"):
        identity_module._current_python_identity()


@pytest.mark.parametrize("field", ["executable", "prefix"])
def test_verifier_rejects_interpreter_path_mismatch(monkeypatch, field):
    actual = PythonRuntimeIdentity(
        implementation="CPython", version="3.10.12", cache_tag="cpython-310",
        sys_platform="linux", machine="x86_64", soabi="cpython-310-x86_64-linux-gnu",
        executable="/opt/ilan/.venv/bin/python3.10", prefix="/opt/ilan/.venv",
    )
    expected = actual.as_dict()
    expected[field] = "/opt/other/python" if field == "executable" else "/opt/other/env"
    monkeypatch.setattr(identity_module, "_current_python_identity", lambda: actual)
    with pytest.raises(RuntimeIdentityError) as error:
        RuntimeIdentityVerifier().verify(valid_manifest(expected))
    assert field in error.value.mismatches
