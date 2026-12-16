import hashlib
import os

import pytest

from manifest_core.inventory_scanner import InventoryScanError, PythonInventoryScanner



def valid_pair():
    digest = "a" * 64
    manifest = {
        "manifest_version": 2, "build_id": "scan-test", "source_commit": "d" * 40,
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
            "identity": {"implementation": "CPython", "version": "3.10.12",
                         "cache_tag": "cpython-310", "sys_platform": "linux",
                         "machine": "x86_64", "soabi": "cpython-310-x86_64-linux-gnu",
                         "executable": "/opt/ilan/.venv/bin/python3.10",
                         "prefix": "/opt/ilan/.venv"},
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
    inventory = {
        "inventory_version": 1, "environment_id": "python-main",
        "files": [
            {"path": "lib/python3.10/site-packages/jsonschema/__init__.py",
             "distribution_id": "dep-jsonschema", "sha256": digest},
            {"path": "lib/python3.10/site-packages/jsonschema-4.25.1.dist-info/METADATA",
             "distribution_id": "dep-jsonschema", "sha256": "e" * 64},
        ],
        "scan_roots": ["lib/python3.10/site-packages"],
    }
    return manifest, inventory


def make_environment(tmp_path):
    manifest, inventory = valid_pair()
    root = tmp_path / "venv"
    package = root / "lib/python3.10/site-packages/jsonschema"
    metadata = root / "lib/python3.10/site-packages/jsonschema-4.25.1.dist-info"
    package.mkdir(parents=True)
    metadata.mkdir(parents=True)
    files = {
        "lib/python3.10/site-packages/jsonschema/__init__.py": b"package bytes",
        "lib/python3.10/site-packages/jsonschema-4.25.1.dist-info/METADATA": b"metadata bytes",
    }
    for relative, content in files.items():
        target = root / relative
        target.write_bytes(content)
    for record, content in zip(inventory["files"], files.values()):
        record["sha256"] = hashlib.sha256(content).hexdigest()
    return root, manifest, inventory, files


def scan(root, inventory, manifest):
    return PythonInventoryScanner().scan(root, inventory, manifest)


def test_scanner_accepts_exact_environment_and_returns_sorted_hashes(tmp_path):
    root, manifest, inventory, files = make_environment(tmp_path)
    result = scan(root, inventory, manifest)
    assert result.environment_id == "python-main"
    assert [item.path for item in result.files] == sorted(files)
    assert all(item.size > 0 for item in result.files)


def test_scanner_rejects_missing_modified_and_extra_files(tmp_path):
    root, manifest, inventory, _ = make_environment(tmp_path)
    (root / inventory["files"][0]["path"]).unlink()
    with pytest.raises(InventoryScanError, match="missing"):
        scan(root, inventory, manifest)

    root, manifest, inventory, _ = make_environment(tmp_path / "changed")
    (root / inventory["files"][0]["path"]).write_bytes(b"modified")
    with pytest.raises(InventoryScanError, match="hash mismatch"):
        scan(root, inventory, manifest)

    root, manifest, inventory, _ = make_environment(tmp_path / "extra")
    (root / "lib/python3.10/site-packages/extra.py").write_bytes(b"extra")
    with pytest.raises(InventoryScanError, match="Unlisted file"):
        scan(root, inventory, manifest)


def test_scanner_rejects_symlink_and_nonregular_entries(tmp_path):
    root, manifest, inventory, _ = make_environment(tmp_path)
    link = root / "lib/python3.10/site-packages/link.py"
    link.symlink_to(root / inventory["files"][0]["path"])
    with pytest.raises(InventoryScanError, match="Symlink"):
        scan(root, inventory, manifest)

    root, manifest, inventory, _ = make_environment(tmp_path / "fifo")
    fifo = root / "lib/python3.10/site-packages/pipe"
    os.mkfifo(fifo)
    with pytest.raises(InventoryScanError, match="Non-regular"):
        scan(root, inventory, manifest)


def test_scanner_rejects_symlink_scan_root_and_invalid_root_path(tmp_path):
    root, manifest, inventory, _ = make_environment(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    scan_root = root / "lib/python3.10/site-packages"
    scan_root.rename(root / "real-site-packages")
    scan_root.symlink_to(outside)
    with pytest.raises(InventoryScanError, match="Cannot securely open Scan Root"):
        scan(root, inventory, manifest)

    with pytest.raises(InventoryScanError, match="absolute"):
        scan("relative/environment", inventory, manifest)



def test_scanner_ignores_only_unrecorded_pycache_bytecode(tmp_path):
    root, manifest, inventory, _ = make_environment(tmp_path)
    cache = root / "lib/python3.10/site-packages/jsonschema/__pycache__/module.cpython-310.pyc"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"generated cache")
    result = scan(root, inventory, manifest)
    assert all(not item.path.endswith(".pyc") for item in result.files)

    root, manifest, inventory, _ = make_environment(tmp_path / "rogue")
    rogue = root / "lib/python3.10/site-packages/jsonschema/rogue.pyc"
    rogue.write_bytes(b"untracked bytecode")
    with pytest.raises(InventoryScanError, match="Unlisted file"):
        scan(root, inventory, manifest)


def test_scanner_verifies_exact_inventory_file_outside_scan_roots(tmp_path):
    root, manifest, inventory, _ = make_environment(tmp_path)
    external = root / "bin/jsonschema"
    external.parent.mkdir(parents=True)
    external.write_bytes(b"console script")
    inventory["files"].append({
        "path": "bin/jsonschema",
        "distribution_id": "dep-jsonschema",
        "sha256": hashlib.sha256(b"console script").hexdigest(),
    })
    result = scan(root, inventory, manifest)
    assert "bin/jsonschema" in {item.path for item in result.files}


def test_scanner_rejects_symlink_for_exact_inventory_file_outside_scan_roots(tmp_path):
    root, manifest, inventory, _ = make_environment(tmp_path)
    target = root / "outside-target"
    target.write_bytes(b"console script")
    external = root / "bin/jsonschema"
    external.parent.mkdir(parents=True)
    external.symlink_to(target)
    inventory["files"].append({
        "path": "bin/jsonschema",
        "distribution_id": "dep-jsonschema",
        "sha256": hashlib.sha256(b"console script").hexdigest(),
    })
    with pytest.raises(InventoryScanError, match="Not a regular file|Cannot securely open exact Inventory file"):
        scan(root, inventory, manifest)
