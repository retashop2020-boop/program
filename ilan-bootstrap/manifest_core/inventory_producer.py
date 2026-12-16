from __future__ import annotations

import hashlib
import os
from os import PathLike
from typing import Any

from .distribution_ownership import (
    DistributionOwnershipError,
    _decode_record_sha256,
    _normalize_distribution_name,
    _parse_record,
    _read_regular_file,
    _resolve_record_path,
    _verify_metadata,
)
from .inventory_scanner import (
    InventoryScanError,
    _hash_fd,
    _open_absolute_directory,
    _open_directory_beneath,
    _open_regular_file_beneath,
    _walk_files,
    _is_unrecorded_bytecode_cache,
)
from .validation_v2 import validate_python_runtime_inventory_v1


class InventoryProductionError(ValueError):
    """Raised when an installed environment cannot produce a complete owned Inventory."""


class PythonInventoryProducer:
    """Produce Inventory v1 from installed distributions' PEP 376 RECORD files.

    All scan-root files must be owned by exactly one declared distribution.
    Exact RECORD-owned files outside scan roots are opened individually and never
    discovered by directory traversal. Unowned files and paths escaping the
    Environment root are rejected rather than guessed.
    """

    def produce(
        self,
        environment_root: str | PathLike[str],
        environment_id: str,
        distributions: list[dict[str, str]],
        scan_roots: list[str],
    ) -> dict[str, Any]:
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            raise InventoryProductionError("Secure Inventory production requires POSIX O_NOFOLLOW")
        if not isinstance(environment_id, str) or not environment_id:
            raise InventoryProductionError("environment_id must be a non-empty string")
        if not isinstance(distributions, list) or not distributions:
            raise InventoryProductionError("At least one explicit distribution is required")
        if not isinstance(scan_roots, list) or not scan_roots:
            raise InventoryProductionError("At least one explicit scan root is required")

        ids: set[str] = set()
        names: set[str] = set()
        for item in distributions:
            if not isinstance(item, dict):
                raise InventoryProductionError("Each distribution declaration must be an object")
            dependency_id = item.get("dependency_id")
            name = item.get("distribution_name")
            version = item.get("version")
            if not all(isinstance(value, str) and value for value in (dependency_id, name, version)):
                raise InventoryProductionError("Each distribution requires dependency_id, name, and version")
            normalized = _normalize_distribution_name(name)
            if dependency_id in ids or normalized in names:
                raise InventoryProductionError("Distribution IDs and normalized names must be unique")
            ids.add(dependency_id)
            names.add(normalized)

        try:
            root_fd, _ = _open_absolute_directory(environment_root)
            try:
                observed: dict[str, tuple[str, int]] = {}
                for scan_root in scan_roots:
                    root_fd_scan = _open_directory_beneath(root_fd, scan_root)
                    try:
                        for path, file_fd in _walk_files(root_fd_scan, scan_root):
                            try:
                                digest, size = _hash_fd(file_fd)
                                if path in observed:
                                    raise InventoryProductionError(f"Overlapping scan roots include {path}")
                                observed[path] = (digest, size)
                            finally:
                                os.close(file_fd)
                    finally:
                        os.close(root_fd_scan)

                owners: dict[str, str] = {}
                for declaration in distributions:
                    dependency_id = declaration["dependency_id"]
                    expected_dir = (
                        _normalize_distribution_name(declaration["distribution_name"])
                        + "-"
                        + declaration["version"]
                        + ".dist-info"
                    )
                    record_paths = [
                        path for path in observed
                        if path.rsplit("/", 1)[-1] == "RECORD"
                        and path.rsplit("/", 1)[0].rsplit("/", 1)[-1] == expected_dir
                    ]
                    if len(record_paths) != 1:
                        raise InventoryProductionError(
                            f"{dependency_id}: expected exactly one {expected_dir}/RECORD; "
                            f"found {record_paths}"
                        )
                    record_path = record_paths[0]
                    dist_info_dir = record_path.rsplit("/", 1)[0]
                    matching_roots = [
                        root for root in scan_roots
                        if record_path.startswith(root.rstrip("/") + "/")
                    ]
                    if len(matching_roots) != 1:
                        raise InventoryProductionError(
                            f"{dependency_id}: RECORD must be inside exactly one scan root"
                        )
                    scan_root = matching_roots[0]
                    metadata_path = dist_info_dir + "/METADATA"
                    if metadata_path not in observed:
                        raise InventoryProductionError(f"{dependency_id}: missing METADATA")
                    metadata = _read_regular_file(root_fd, metadata_path, 16 * 1024 * 1024)
                    _verify_metadata(
                        metadata,
                        observed[metadata_path][0],
                        declaration["distribution_name"],
                        declaration["version"],
                        dependency_id,
                    )
                    record = _read_regular_file(root_fd, record_path, 16 * 1024 * 1024)
                    if hashlib.sha256(record).hexdigest() != observed[record_path][0]:
                        raise InventoryProductionError(f"{dependency_id}: RECORD changed while reading")

                    listed: set[str] = set()
                    for row_path, row_hash, row_size in _parse_record(record, dependency_id):
                        try:
                            installed_path = _resolve_record_path(scan_root, row_path)
                        except DistributionOwnershipError as exc:
                            raise InventoryProductionError(
                                f"{dependency_id}: invalid RECORD path {row_path!r}: {exc}"
                            ) from exc
                        if installed_path in listed:
                            raise InventoryProductionError(
                                f"{dependency_id}: duplicate RECORD path {row_path!r}"
                            )
                        listed.add(installed_path)
                        actual = observed.get(installed_path)
                        if actual is None:
                            # A RECORD may own an exact file outside Scan Roots
                            # (for example venv/bin console scripts). Open only
                            # this named path; never enumerate its parent directory.
                            if any(
                                installed_path.startswith(root.rstrip("/") + "/")
                                for root in scan_roots
                            ):
                                raise InventoryProductionError(
                                    f"{dependency_id}: RECORD path is missing: {row_path!r}"
                                )
                            try:
                                external_fd = _open_regular_file_beneath(root_fd, installed_path)
                                try:
                                    actual = _hash_fd(external_fd)
                                finally:
                                    os.close(external_fd)
                            except InventoryScanError as exc:
                                raise InventoryProductionError(
                                    f"{dependency_id}: cannot verify RECORD path {row_path!r}: {exc}"
                                ) from exc
                            observed[installed_path] = actual
                        if installed_path == record_path:
                            if row_hash or row_size:
                                raise InventoryProductionError(
                                    f"{dependency_id}: RECORD self-entry must have empty hash and size"
                                )
                        elif not row_hash and not row_size and installed_path.endswith(".pyc"):
                            pass
                        else:
                            if not row_hash or not row_size:
                                raise InventoryProductionError(
                                    f"{dependency_id}: RECORD entry lacks hash or size: {row_path!r}"
                                )
                            expected_hash = _decode_record_sha256(row_hash, dependency_id, row_path)
                            if expected_hash != actual[0] or int(row_size) != actual[1]:
                                raise InventoryProductionError(
                                    f"{dependency_id}: RECORD hash/size mismatch: {installed_path}"
                                )
                        previous = owners.get(installed_path)
                        if previous is not None and previous != dependency_id:
                            raise InventoryProductionError(
                                f"Ambiguous RECORD ownership for {installed_path}"
                            )
                        owners[installed_path] = dependency_id

                # Unrecorded bytecode caches are interpreter-generated and
                # intentionally excluded from the signed Inventory. A .pyc
                # explicitly listed by RECORD remains required and owned.
                unowned_bytecode = {
                    path for path in set(observed) - set(owners) if _is_unrecorded_bytecode_cache(path)
                }
                unowned = sorted((set(observed) - set(owners)) - unowned_bytecode)
                if unowned:
                    raise InventoryProductionError(
                        f"Scan-root files have no declared RECORD owner: {unowned}"
                    )
                for path in unowned_bytecode:
                    observed.pop(path)
                inventory = {
                    "inventory_version": 1,
                    "environment_id": environment_id,
                    "files": [
                        {"path": path, "distribution_id": owners[path], "sha256": observed[path][0]}
                        for path in sorted(observed)
                    ],
                    "scan_roots": sorted(scan_roots),
                }
                validate_python_runtime_inventory_v1(inventory)
                return inventory
            finally:
                os.close(root_fd)
        except (InventoryProductionError, DistributionOwnershipError, InventoryScanError):
            raise
        except Exception as exc:
            raise InventoryProductionError(f"Could not produce Python Runtime Inventory: {exc}") from exc
