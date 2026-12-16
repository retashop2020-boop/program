import base64
import hashlib
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from manifest_core.artifact_reader import VerifiedArtifact
from manifest_core.build_v2 import BuildManifestV2Error, ManifestV2Builder
from manifest_core.release_v2 import ReleaseV2Assembler, ReleaseV2AssemblyError
from manifest_core.release_verifier_v2 import ReleaseVerifierV2


NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
PRIVATE = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
PUBLIC = PRIVATE.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def trust():
    return {
        "trust_config_version": 1,
        "keys": [{
            "key_id": "builder-test-key",
            "algorithm": "Ed25519",
            "public_key": base64.b64encode(PUBLIC).decode("ascii"),
            "status": "active",
            "valid_from": "2026-12-01T00:00:00Z",
            "valid_until": None,
        }],
    }


def fixture():
    module = b"def run(): return 'ok'\n"
    wheel = b"wheel bytes for isolated test fixture"
    collected = {
        "module": VerifiedArtifact("module", "demo_tool.py", hashlib.sha256(module).hexdigest(), module),
        "wheel-demo": VerifiedArtifact(
            "wheel-demo", "wheels/demo-1.0-py3-none-any.whl",
            hashlib.sha256(wheel).hexdigest(), wheel,
        ),
    }
    spec = {
        "build_id": "v2-builder-test",
        "source_commit": "a" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "key_id": "builder-test-key",
        "inventory_path": "inventory/python-runtime.json",
        "shared_components": [],
        "tools": [{
            "name": "demo_tool",
            "version": "1.0.0",
            "artifact_ids": ["module"],
            "definition": {
                "name": "demo_tool",
                "version": "1.0.0",
                "input_schema": {"type": "object", "properties": {}},
                "description": "Demo tool.",
                "behavior_contract": "Returns a fixed test value.",
                "mutability": "read_only",
                "access_policy": {"approval": "none", "scope": "workspace"},
            },
        }],
        "environments": [{
            "environment_id": "python-main",
            "kind": "python",
            "identity": {"implementation_version": "3.10"},
        }],
        "dependencies": [{
            "tool_name": "demo_tool",
            "artifact_ids": ["module"],
            "shared_component_ids": [],
            "environment_ids": ["python-main"],
            "external_dependency_ids": ["dep-demo"],
        }],
        "python_runtime": {
            "runtime_id": "runtime-main",
            "environment_id": "python-main",
            "identity": {
                "implementation": "CPython",
                "version": "3.10.12",
                "cache_tag": "cpython-310",
                "sys_platform": "linux",
                "machine": "x86_64",
                "soabi": "cpython-310-x86_64-linux-gnu",
                "executable": "/opt/ilan/.venv/bin/python",
                "prefix": "/opt/ilan/.venv",
            },
            "stdlib_allowlist": ["json", "pathlib"],
            "modules": [{"module_name": "demo_tool", "artifact_id": "module", "kind": "module"}],
            "resources": [],
            "external_dependencies": [{
                "dependency_id": "dep-demo",
                "distribution_name": "demo",
                "version": "1.0",
                "wheel_artifact_id": "wheel-demo",
                "import_names": ["demo_pkg"],
            }],
            "inventory_artifact_id": "runtime-inventory",
        },
    }
    inventory = {
        "inventory_version": 1,
        "environment_id": "python-main",
        "files": [{
            "path": "lib/python3.10/site-packages/demo_pkg/__init__.py",
            "distribution_id": "dep-demo",
            "sha256": hashlib.sha256(b"installed bytes").hexdigest(),
        }],
        "scan_roots": ["lib/python3.10/site-packages"],
    }
    return spec, collected, inventory


def test_builder_creates_valid_v2_manifest_and_inventory():
    spec, collected, inventory = fixture()
    result = ManifestV2Builder().build(spec, collected, inventory)
    assert result.manifest["manifest_version"] == 2
    assert result.manifest["python_runtime"]["external_dependencies"][0]["wheel_sha256"] == collected["wheel-demo"].sha256
    assert result.inventory_bytes == result.artifact_contents["runtime-inventory"]
    assert result.manifest_bytes
    assert len(result.manifest["artifacts"]) == 3


def test_builder_supports_runtime_dependencies_without_tool_records():
    spec, collected, inventory = fixture()
    spec["tools"] = []
    spec["dependencies"] = []
    spec["python_runtime"]["runtime_dependency_ids"] = ["dep-demo"]
    result = ManifestV2Builder().build(spec, collected, inventory)
    assert result.manifest["tools"] == []
    assert result.manifest["dependencies"] == []
    assert result.manifest["python_runtime"]["runtime_dependency_ids"] == ["dep-demo"]


def test_builder_rejects_missing_distribution_inventory_owner():
    spec, collected, inventory = fixture()
    inventory["files"] = []
    with pytest.raises(BuildManifestV2Error):
        ManifestV2Builder().build(spec, collected, inventory)


def test_v2_assembler_signs_and_independently_verifies_staged_release(tmp_path):
    spec, collected, inventory = fixture()
    build = ManifestV2Builder().build(spec, collected, inventory)
    destination = tmp_path / "releases" / "release-001"
    destination.parent.mkdir()
    result = ReleaseV2Assembler().assemble(
        build, destination, PRIVATE, trust(), now=NOW
    )
    verified = ReleaseVerifierV2().verify(destination, trust(), now=NOW)
    assert result.release_path == destination
    assert verified.manifest["manifest_version"] == 2
    assert verified.inventory == build.inventory
    assert verified.artifacts["module"].content == collected["module"].content


def test_v2_assembler_rejects_existing_destination_and_tampered_build(tmp_path):
    spec, collected, inventory = fixture()
    build = ManifestV2Builder().build(spec, collected, inventory)
    destination = tmp_path / "release"
    destination.mkdir()
    with pytest.raises(ReleaseV2AssemblyError, match="already exists"):
        ReleaseV2Assembler().assemble(build, destination, PRIVATE, trust(), now=NOW)

    altered = type(build)(
        manifest=build.manifest,
        manifest_bytes=build.manifest_bytes,
        inventory=build.inventory,
        inventory_bytes=build.inventory_bytes,
        artifact_contents={**build.artifact_contents, "module": b"tampered"},
    )
    with pytest.raises(ReleaseV2AssemblyError, match="Artifact hash mismatch"):
        ReleaseV2Assembler().assemble(altered, tmp_path / "other", PRIVATE, trust(), now=NOW)
