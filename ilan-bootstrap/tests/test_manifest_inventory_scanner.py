import hashlib
import os

import pytest

from manifest_core.inventory_scanner import InventoryScanError, PythonInventoryScanner
from test_manifest_v2_validation import valid_pair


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


def test_scanner_rejects_hard_linked_files(tmp_path):
    root, manifest, inventory, _ = make_environment(tmp_path)
    source = root / inventory["files"][0]["path"]
    alias = source.parent / "alias.py"
    os.link(source, alias)
    with pytest.raises(InventoryScanError, match="Hard-linked"):
        scan(root, inventory, manifest)


def test_scanner_requires_valid_manifest_inventory_pair(tmp_path):
    root, manifest, inventory, _ = make_environment(tmp_path)
    inventory["environment_id"] = "other"
    with pytest.raises(InventoryScanError, match="environment_id"):
        scan(root, inventory, manifest)
