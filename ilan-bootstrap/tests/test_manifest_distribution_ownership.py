import base64
import csv
import hashlib
import io

import pytest

from manifest_core.inventory_scanner import InventoryScanError
from manifest_core.distribution_ownership import (
    DistributionOwnershipError,
    DistributionOwnershipVerifier,
)


def make_owned_environment(tmp_path):
    root = tmp_path / "venv"
    site = "lib/python3.10/site-packages"
    package_path = f"{site}/jsonschema/__init__.py"
    metadata_dir = f"{site}/jsonschema-4.25.1.dist-info"
    metadata_path = f"{metadata_dir}/METADATA"
    record_path = f"{metadata_dir}/RECORD"
    package_bytes = b"package bytes"
    metadata_bytes = b"Metadata-Version: 2.1\nName: jsonschema\nVersion: 4.25.1\n\n"
    def record_hash(data):
        return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
    rows = [
        [package_path[len(site) + 1:], record_hash(package_bytes), str(len(package_bytes))],
        [metadata_path[len(site) + 1:], record_hash(metadata_bytes), str(len(metadata_bytes))],
        [record_path[len(site) + 1:], "", ""],
    ]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerows(rows)
    record_bytes = stream.getvalue().encode()
    files = {
        package_path: package_bytes,
        metadata_path: metadata_bytes,
        record_path: record_bytes,
    }
    for path, content in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    digest = "a" * 64
    manifest = {
        "manifest_version": 2, "build_id": "ownership-test", "source_commit": "d" * 40,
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
            {"path": path, "distribution_id": "dep-jsonschema",
             "sha256": hashlib.sha256(content).hexdigest()}
            for path, content in files.items()
        ],
        "scan_roots": [site],
    }
    return root, manifest, inventory, files, site


def verify(root, manifest, inventory):
    return DistributionOwnershipVerifier().verify(root, inventory, manifest)


def test_distribution_ownership_verifies_record_and_metadata(tmp_path):
    root, manifest, inventory, files, _ = make_owned_environment(tmp_path)
    result = verify(root, manifest, inventory)
    assert len(result.distributions) == 1
    distribution = result.distributions[0]
    assert distribution.distribution_id == "dep-jsonschema"
    assert distribution.version == "4.25.1"
    assert set(distribution.file_paths) == set(files)


def test_rejects_record_missing_owned_file(tmp_path):
    root, manifest, inventory, _, site = make_owned_environment(tmp_path)
    record = root / site / "jsonschema-4.25.1.dist-info/RECORD"
    record.write_text("", encoding="utf-8")
    inventory["files"][-1]["sha256"] = hashlib.sha256(b"").hexdigest()
    with pytest.raises(DistributionOwnershipError, match="RECORD is empty|file set mismatch"):
        verify(root, manifest, inventory)


def test_rejects_record_hash_or_size_mismatch(tmp_path):
    root, manifest, inventory, _, site = make_owned_environment(tmp_path)
    record = root / site / "jsonschema-4.25.1.dist-info/RECORD"
    raw = record.read_text(encoding="utf-8").replace(",13\n", ",12\n")
    record.write_text(raw, encoding="utf-8")
    inventory["files"][-1]["sha256"] = hashlib.sha256(record.read_bytes()).hexdigest()
    with pytest.raises(DistributionOwnershipError, match="size mismatch"):
        verify(root, manifest, inventory)


def test_rejects_metadata_identity_mismatch(tmp_path):
    root, manifest, inventory, _, site = make_owned_environment(tmp_path)
    metadata = root / site / "jsonschema-4.25.1.dist-info/METADATA"
    metadata.write_text("Metadata-Version: 2.1\nName: other-package\nVersion: 4.25.1\n\n")
    inventory[ "files"][1]["sha256"] = hashlib.sha256(metadata.read_bytes()).hexdigest()
    with pytest.raises(DistributionOwnershipError, match="METADATA Name"):
        verify(root, manifest, inventory)


def test_rejects_record_claiming_another_distribution_or_outside_path(tmp_path):
    root, manifest, inventory, _, site = make_owned_environment(tmp_path)
    record = root / site / "jsonschema-4.25.1.dist-info/RECORD"
    record.write_text("../../../outside.py,sha256=abc,1\n", encoding="utf-8")
    inventory["files"][-1]["sha256"] = hashlib.sha256(record.read_bytes()).hexdigest()
    with pytest.raises((DistributionOwnershipError, InventoryScanError)):
        verify(root, manifest, inventory)


def test_rejects_non_sha256_record_entry(tmp_path):
    root, manifest, inventory, _, site = make_owned_environment(tmp_path)
    record = root / site / "jsonschema-4.25.1.dist-info/RECORD"
    raw = record.read_text(encoding="utf-8").replace("sha256=", "sha1=")
    record.write_text(raw, encoding="utf-8")
    inventory["files"][-1]["sha256"] = hashlib.sha256(record.read_bytes()).hexdigest()
    with pytest.raises(DistributionOwnershipError, match="must use sha256"):
        verify(root, manifest, inventory)



def test_verifier_accepts_recorded_bytecode_without_hash_or_size(tmp_path):
    root, manifest, inventory, files, site = make_owned_environment(tmp_path)
    bytecode_path = f"{site}/jsonschema/__pycache__/__init__.cpython-310.pyc"
    bytecode = b"compiled bytecode"
    target = root / bytecode_path
    target.parent.mkdir(parents=True)
    target.write_bytes(bytecode)
    record = root / site / "jsonschema-4.25.1.dist-info/RECORD"
    with record.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow(
            ["jsonschema/__pycache__/__init__.cpython-310.pyc", "", ""]
        )
    record_bytes = record.read_bytes()
    inventory["files"].append({
        "path": bytecode_path,
        "distribution_id": "dep-jsonschema",
        "sha256": hashlib.sha256(bytecode).hexdigest(),
    })
    record_item = next(item for item in inventory["files"] if item["path"].endswith("/RECORD"))
    record_item["sha256"] = hashlib.sha256(record_bytes).hexdigest()
    result = verify(root, manifest, inventory)
    assert bytecode_path in result.distributions[0].file_paths



def test_verifier_rejects_recorded_bytecode_outside_cache_without_hash_or_size(tmp_path):
    root, manifest, inventory, _, site = make_owned_environment(tmp_path)
    path = f"{site}/jsonschema/__init__.pyc"
    target = root / path
    target.write_bytes(b"compiled bytecode")
    record = root / site / "jsonschema-4.25.1.dist-info/RECORD"
    with record.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\\n").writerow(
            ["jsonschema/__init__.pyc", "", ""]
        )
    inventory["files"].append({
        "path": path,
        "distribution_id": "dep-jsonschema",
        "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
    })
    record_item = next(item for item in inventory["files"] if item["path"].endswith("/RECORD"))
    record_item["sha256"] = hashlib.sha256(record.read_bytes()).hexdigest()
    with pytest.raises(DistributionOwnershipError, match="lacks hash or size"):
        verify(root, manifest, inventory)

def test_verifier_ignores_unrecorded_bytecode_cache(tmp_path):
    root, manifest, inventory, _, site = make_owned_environment(tmp_path)
    bytecode = root / site / "jsonschema/__pycache__/__init__.cpython-310.pyc"
    bytecode.parent.mkdir(parents=True)
    bytecode.write_bytes(b"generated cache")
    result = verify(root, manifest, inventory)
    assert len(result.distributions) == 1


def test_verifier_rejects_empty_hash_or_size_for_regular_file(tmp_path):
    root, manifest, inventory, _, site = make_owned_environment(tmp_path)
    record = root / site / "jsonschema-4.25.1.dist-info/RECORD"
    rows = list(csv.reader(record.open(encoding="utf-8", newline="")))
    rows[0][1] = ""
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    record.write_text(stream.getvalue(), encoding="utf-8")
    record_item = next(item for item in inventory["files"] if item["path"].endswith("/RECORD"))
    record_item["sha256"] = hashlib.sha256(record.read_bytes()).hexdigest()
    with pytest.raises(DistributionOwnershipError, match="lacks hash or size"):
        verify(root, manifest, inventory)


def test_verifier_accepts_record_owned_console_script_outside_scan_root(tmp_path):
    root, manifest, inventory, files, site = make_owned_environment(tmp_path)
    script_bytes = b"console script"
    script = root / "bin/jsonschema"
    script.parent.mkdir(parents=True)
    script.write_bytes(script_bytes)
    record = root / site / "jsonschema-4.25.1.dist-info/RECORD"
    with record.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow([
            "../../../bin/jsonschema",
            "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(script_bytes).digest()).decode().rstrip("="),
            str(len(script_bytes)),
        ])
    record_bytes = record.read_bytes()
    inventory["files"].append({
        "path": "bin/jsonschema",
        "distribution_id": "dep-jsonschema",
        "sha256": hashlib.sha256(script_bytes).hexdigest(),
    })
    record_item = next(item for item in inventory["files"] if item["path"].endswith("/RECORD"))
    record_item["sha256"] = hashlib.sha256(record_bytes).hexdigest()
    result = verify(root, manifest, inventory)
    assert "bin/jsonschema" in result.distributions[0].file_paths


def test_verifier_rejects_symlink_for_record_owned_console_script(tmp_path):
    root, manifest, inventory, files, site = make_owned_environment(tmp_path)
    target = root / "outside-target"
    target.write_bytes(b"console script")
    script = root / "bin/jsonschema"
    script.parent.mkdir(parents=True)
    script.symlink_to(target)
    record = root / site / "jsonschema-4.25.1.dist-info/RECORD"
    with record.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow([
            "../../../bin/jsonschema",
            "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(b"console script").digest()).decode().rstrip("="),
            str(len(b"console script")),
        ])
    record_bytes = record.read_bytes()
    inventory["files"].append({
        "path": "bin/jsonschema",
        "distribution_id": "dep-jsonschema",
        "sha256": hashlib.sha256(b"console script").hexdigest(),
    })
    record_item = next(item for item in inventory["files"] if item["path"].endswith("/RECORD"))
    record_item["sha256"] = hashlib.sha256(record_bytes).hexdigest()
    with pytest.raises((DistributionOwnershipError, InventoryScanError)):
        verify(root, manifest, inventory)
