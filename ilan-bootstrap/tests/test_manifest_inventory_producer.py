import base64
import csv
import hashlib
import io

import pytest

from manifest_core.inventory_producer import InventoryProductionError, PythonInventoryProducer


def create_environment(root):
    site = "lib/python3.10/site-packages"
    package = f"{site}/demo_pkg/__init__.py"
    metadata_dir = f"{site}/demo-1.0.dist-info"
    metadata = f"{metadata_dir}/METADATA"
    record = f"{metadata_dir}/RECORD"
    package_bytes = b"demo package"
    metadata_bytes = b"Metadata-Version: 2.1\nName: demo\nVersion: 1.0\n\n"

    def digest(raw):
        encoded = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")
        return "sha256=" + encoded

    rows = [
        ["demo_pkg/__init__.py", digest(package_bytes), str(len(package_bytes))],
        ["demo-1.0.dist-info/METADATA", digest(metadata_bytes), str(len(metadata_bytes))],
        ["demo-1.0.dist-info/RECORD", "", ""],
    ]
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    record_bytes = stream.getvalue().encode()

    for relative, raw in (
        (package, package_bytes),
        (metadata, metadata_bytes),
        (record, record_bytes),
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    return site


def test_inventory_producer_builds_record_owned_inventory(tmp_path):
    root = tmp_path / "venv"
    site = create_environment(root)
    inventory = PythonInventoryProducer().produce(
        root,
        "python-main",
        [{"dependency_id": "dep-demo", "distribution_name": "demo", "version": "1.0"}],
        [site],
    )
    assert inventory["environment_id"] == "python-main"
    assert len(inventory["files"]) == 3
    assert {item["distribution_id"] for item in inventory["files"]} == {"dep-demo"}


def test_inventory_producer_rejects_unowned_files(tmp_path):
    root = tmp_path / "venv"
    site = create_environment(root)
    (root / site / "unexpected.py").write_bytes(b"not in RECORD")
    with pytest.raises(InventoryProductionError, match="no declared RECORD owner"):
        PythonInventoryProducer().produce(
            root,
            "python-main",
            [{"dependency_id": "dep-demo", "distribution_name": "demo", "version": "1.0"}],
            [site],
        )


def test_inventory_producer_rejects_record_path_outside_scan_root(tmp_path):
    root = tmp_path / "venv"
    site = create_environment(root)
    record = root / site / "demo-1.0.dist-info/RECORD"
    record.write_text("../../../../outside.py,sha256=abc,1\n", encoding="utf-8")
    with pytest.raises(InventoryProductionError):
        PythonInventoryProducer().produce(
            root,
            "python-main",
            [{"dependency_id": "dep-demo", "distribution_name": "demo", "version": "1.0"}],
            [site],
        )



def test_inventory_producer_accepts_recorded_bytecode_without_hash_or_size(tmp_path):
    root = tmp_path / "venv"
    site = create_environment(root)
    record = root / site / "demo-1.0.dist-info/RECORD"
    with record.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow(
            ["demo_pkg/__pycache__/__init__.cpython-310.pyc", "", ""]
        )
    bytecode = root / site / "demo_pkg/__pycache__/__init__.cpython-310.pyc"
    bytecode.parent.mkdir(parents=True)
    bytecode.write_bytes(b"compiled")
    inventory = PythonInventoryProducer().produce(
        root,
        "python-main",
        [{"dependency_id": "dep-demo", "distribution_name": "demo", "version": "1.0"}],
        [site],
    )
    assert any(item["path"].endswith("__init__.cpython-310.pyc") for item in inventory["files"])


def test_inventory_producer_ignores_unrecorded_bytecode_cache(tmp_path):
    root = tmp_path / "venv"
    site = create_environment(root)
    bytecode = root / site / "demo_pkg/__pycache__/__init__.cpython-310.pyc"
    bytecode.parent.mkdir(parents=True)
    bytecode.write_bytes(b"generated cache")
    inventory = PythonInventoryProducer().produce(
        root,
        "python-main",
        [{"dependency_id": "dep-demo", "distribution_name": "demo", "version": "1.0"}],
        [site],
    )
    assert all(not item["path"].endswith(".pyc") for item in inventory["files"])


def test_inventory_producer_rejects_empty_hash_or_size_for_regular_file(tmp_path):
    root = tmp_path / "venv"
    site = create_environment(root)
    record = root / site / "demo-1.0.dist-info/RECORD"
    rows = list(csv.reader(record.open(encoding="utf-8", newline="")))
    rows[0][1] = ""
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    record.write_text(stream.getvalue(), encoding="utf-8")
    with pytest.raises(InventoryProductionError, match="lacks hash or size"):
        PythonInventoryProducer().produce(
            root,
            "python-main",
            [{"dependency_id": "dep-demo", "distribution_name": "demo", "version": "1.0"}],
            [site],
        )



def test_inventory_producer_rejects_unrecorded_bytecode_outside_cache_directory(tmp_path):
    root = tmp_path / "venv"
    site = create_environment(root)
    (root / site / "demo_pkg/rogue.pyc").write_bytes(b"untracked bytecode")
    with pytest.raises(InventoryProductionError, match="no declared RECORD owner"):
        PythonInventoryProducer().produce(
            root,
            "python-main",
            [{"dependency_id": "dep-demo", "distribution_name": "demo", "version": "1.0"}],
            [site],
        )


def test_inventory_producer_includes_exact_record_owned_file_outside_scan_root(tmp_path):
    root = tmp_path / "venv"
    site = create_environment(root)
    script = root / "bin/demo-script"
    script.parent.mkdir(parents=True)
    script.write_bytes(b"console script")
    record = root / site / "demo-1.0.dist-info/RECORD"
    with record.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow(
            ["../../../bin/demo-script", digest_for_test(b"console script"), "14"]
        )
    inventory = PythonInventoryProducer().produce(
        root, "python-main",
        [{"dependency_id": "dep-demo", "distribution_name": "demo", "version": "1.0"}],
        [site],
    )
    item = next(item for item in inventory["files"] if item["path"] == "bin/demo-script")
    assert item["sha256"] == hashlib.sha256(b"console script").hexdigest()


def digest_for_test(raw):
    encoded = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")
    return "sha256=" + encoded


def test_inventory_producer_rejects_symlink_for_exact_external_record_path(tmp_path):
    root = tmp_path / "venv"
    site = create_environment(root)
    target = root / "outside-target"
    target.write_bytes(b"console script")
    script = root / "bin/demo-script"
    script.parent.mkdir(parents=True)
    script.symlink_to(target)
    record = root / site / "demo-1.0.dist-info/RECORD"
    with record.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow(
            ["../../../bin/demo-script", digest_for_test(b"console script"), "14"]
        )
    with pytest.raises(InventoryProductionError, match="cannot verify RECORD path"):
        PythonInventoryProducer().produce(
            root, "python-main",
            [{"dependency_id": "dep-demo", "distribution_name": "demo", "version": "1.0"}],
            [site],
        )
