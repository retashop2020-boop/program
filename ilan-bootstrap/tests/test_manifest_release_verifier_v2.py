import base64
import hashlib
import json
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from manifest_core.canonical import canonical_json
from manifest_core.release_verifier_v2 import (
    ReleaseV2VerificationError,
    ReleaseVerifierV2,
)


NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
PRIVATE = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
PUBLIC = PRIVATE.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
WHEEL_BYTES = b"wheel fixture bytes - test only"


def trust(status="active", valid_until=None):
    return {
        "trust_config_version": 1,
        "keys": [{
            "key_id": "v2-test-key",
            "algorithm": "Ed25519",
            "public_key": base64.b64encode(PUBLIC).decode("ascii"),
            "status": status,
            "valid_from": "2026-12-01T00:00:00Z",
            "valid_until": valid_until,
        }],
    }


def create_release(root):
    root.mkdir()
    module = b"def run():\n    return 'ok'\n"
    inventory = {
        "inventory_version": 1,
        "environment_id": "python-main",
        "files": [{
            "path": "lib/python3.10/site-packages/demo_pkg/__init__.py",
            "distribution_id": "dep-demo",
            "sha256": hashlib.sha256(b"installed package bytes").hexdigest(),
        }],
        "scan_roots": ["lib/python3.10/site-packages"],
    }
    inventory_bytes = json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()
    artifacts = [
        ("module", "demo_tool.py", module),
        ("wheel-demo", "wheels/demo-1.0-py3-none-any.whl", WHEEL_BYTES),
        ("runtime-inventory", "inventory/python-runtime.json", inventory_bytes),
    ]
    manifest = {
        "manifest_version": 2,
        "build_id": "v2-release-test",
        "source_commit": "a" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "signing": {"algorithm": "Ed25519", "key_id": "v2-test-key"},
        "artifacts": [{
            "artifact_id": artifact_id,
            "path": path,
            "sha256": hashlib.sha256(content).hexdigest(),
        } for artifact_id, path, content in artifacts],
        "shared_components": [],
        "tools": [{
            "name": "demo_tool",
            "version": "1.0.0",
            "definition_hash": "b" * 64,
            "implementation_hash": "c" * 64,
            "artifact_ids": ["module"],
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
                "executable": "/opt/ilan/.venv/bin/python3.10",
                "prefix": "/opt/ilan/.venv",
            },
            "stdlib_allowlist": ["json", "pathlib"],
            "modules": [{
                "module_name": "demo_tool",
                "artifact_id": "module",
                "kind": "module",
            }],
            "resources": [],
            "external_dependencies": [{
                "dependency_id": "dep-demo",
                "distribution_name": "demo",
                "version": "1.0",
                "wheel_artifact_id": "wheel-demo",
                "wheel_sha256": hashlib.sha256(WHEEL_BYTES).hexdigest(),
                "import_names": ["demo_pkg"],
            }],
            "inventory_artifact_id": "runtime-inventory",
        },
    }
    (root / "manifest.json").write_bytes(canonical_json(manifest))
    signature = PRIVATE.sign(canonical_json(manifest))
    (root / "manifest.sig").write_text(base64.b64encode(signature).decode("ascii"))
    for _, path, content in artifacts:
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return manifest, inventory


def test_v2_verifier_accepts_valid_release_and_returns_verified_bytes(tmp_path):
    root = tmp_path / "release"
    create_release(root)
    verified = ReleaseVerifierV2().verify(root, trust(), now=NOW)
    assert verified.manifest["manifest_version"] == 2
    assert verified.inventory["environment_id"] == "python-main"
    assert verified.artifacts["wheel-demo"].content == WHEEL_BYTES
    assert verified.artifacts["module"].content == b"def run():\n    return 'ok'\n"


def test_v2_verifier_rejects_v1_manifest(tmp_path):
    root = tmp_path / "release"
    manifest, _ = create_release(root)
    manifest["manifest_version"] = 1
    (root / "manifest.json").write_bytes(canonical_json(manifest))
    with pytest.raises(ReleaseV2VerificationError):
        ReleaseVerifierV2().verify(root, trust(), now=NOW)


def test_v2_verifier_rejects_bad_signature_and_untrusted_key(tmp_path):
    root = tmp_path / "release"
    create_release(root)
    (root / "manifest.sig").write_text(base64.b64encode(b"x" * 64).decode("ascii"))
    with pytest.raises(ReleaseV2VerificationError, match="signature verification failed"):
        ReleaseVerifierV2().verify(root, trust(), now=NOW)
    with pytest.raises(ReleaseV2VerificationError, match="revoked"):
        ReleaseVerifierV2().verify(root, trust(status="revoked"), now=NOW)


def test_v2_verifier_rejects_changed_wheel_and_inventory_artifacts(tmp_path):
    root = tmp_path / "release"
    create_release(root)
    wheel = root / "wheels/demo-1.0-py3-none-any.whl"
    wheel.write_bytes(b"tampered wheel")
    with pytest.raises(ReleaseV2VerificationError, match="hash"):
        ReleaseVerifierV2().verify(root, trust(), now=NOW)

    root2 = tmp_path / "release2"
    create_release(root2)
    inv = root2 / "inventory/python-runtime.json"
    inv.write_bytes(inv.read_bytes() + b" ")
    with pytest.raises(ReleaseV2VerificationError, match="hash"):
        ReleaseVerifierV2().verify(root2, trust(), now=NOW)


def test_v2_verifier_rejects_inventory_semantic_mismatch(tmp_path):
    root = tmp_path / "release"
    manifest, inventory = create_release(root)
    inventory["environment_id"] = "wrong-environment"
    inventory_bytes = json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode()
    inventory_record = next(x for x in manifest["artifacts"] if x["artifact_id"] == "runtime-inventory")
    inventory_record["sha256"] = hashlib.sha256(inventory_bytes).hexdigest()
    (root / "inventory/python-runtime.json").write_bytes(inventory_bytes)
    (root / "manifest.json").write_bytes(canonical_json(manifest))
    (root / "manifest.sig").write_text(
        base64.b64encode(PRIVATE.sign(canonical_json(manifest))).decode("ascii")
    )
    with pytest.raises(ReleaseV2VerificationError, match="environment_id"):
        ReleaseVerifierV2().verify(root, trust(), now=NOW)


def test_v2_verifier_rejects_missing_extra_and_symlink_files(tmp_path):
    root = tmp_path / "release"
    create_release(root)
    (root / "extra.txt").write_text("extra")
    with pytest.raises(ReleaseV2VerificationError, match="file set mismatch"):
        ReleaseVerifierV2().verify(root, trust(), now=NOW)

    (root / "extra.txt").unlink()
    (root / "unexpected-link").symlink_to(root / "manifest.json")
    with pytest.raises(ReleaseV2VerificationError, match="Symlink"):
        ReleaseVerifierV2().verify(root, trust(), now=NOW)


def test_v2_verifier_rejects_noncanonical_manifest_and_duplicate_trust_keys(tmp_path):
    root = tmp_path / "release"
    create_release(root)
    (root / "manifest.json").write_bytes((root / "manifest.json").read_bytes() + b" ")
    with pytest.raises(ReleaseV2VerificationError):
        ReleaseVerifierV2().verify(root, trust(), now=NOW)

    root2 = tmp_path / "release2"
    create_release(root2)
    with pytest.raises(ReleaseV2VerificationError):
        ReleaseVerifierV2().verify(
            root2,
            b'{"trust_config_version":1,"keys":[],"keys":[]}',
            now=NOW,
        )
