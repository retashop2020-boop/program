from __future__ import annotations

import base64
import csv
import hashlib
import io
import posixpath
import re
import stat
from dataclasses import dataclass
from os import PathLike
from typing import Any
from email.parser import BytesParser
from email.policy import compat32

from .inventory_scanner import (
    InventoryScanError,
    InventoryScanResult,
    PythonInventoryScanner,
    _open_absolute_directory,
    _validate_parts,
    _is_unrecorded_bytecode_cache,
)
from .validation_v2 import validate_manifest_and_inventory_v2


class DistributionOwnershipError(ValueError):
    """Raised when installed files cannot be tied to their declared distribution."""


@dataclass(frozen=True)
class VerifiedDistributionOwnership:
    distribution_id: str
    distribution_name: str
    version: str
    record_path: str
    file_paths: tuple[str, ...]


@dataclass(frozen=True)
class DistributionOwnershipResult:
    environment_scan: InventoryScanResult
    distributions: tuple[VerifiedDistributionOwnership, ...]


class DistributionOwnershipVerifier:
    """Verify installed-file ownership against each distribution's PEP 376 RECORD."""

    MAX_RECORD_BYTES = 16 * 1024 * 1024

    def __init__(self, scanner: PythonInventoryScanner | None = None):
        self._scanner = scanner or PythonInventoryScanner()

    def verify(
        self,
        environment_root: str | PathLike[str],
        inventory: dict[str, Any],
        manifest: dict[str, Any],
    ) -> DistributionOwnershipResult:
        try:
            validate_manifest_and_inventory_v2(manifest, inventory)
            scan = self._scanner.scan(environment_root, inventory, manifest)
            scanned = {item.path: item for item in scan.files}
            expected = {item["path"]: item for item in inventory["files"]}
            runtime = manifest["python_runtime"]
            distributions = []
            claimed_paths: dict[str, str] = {}

            root_fd, _ = _open_absolute_directory(environment_root)
            try:
                for dependency in runtime["external_dependencies"]:
                    distribution_id = dependency["dependency_id"]
                    owned = {
                        path for path, item in expected.items()
                        if item["distribution_id"] == distribution_id
                    }
                    record_paths = sorted(
                        path for path in owned
                        if path.endswith(".dist-info/RECORD")
                    )
                    if len(record_paths) != 1:
                        raise DistributionOwnershipError(
                            f"{distribution_id}: expected exactly one .dist-info/RECORD, "
                            f"found {record_paths}"
                        )
                    record_path = record_paths[0]
                    dist_info_dir = record_path.rsplit("/", 1)[0]
                    scan_root = _containing_scan_root(record_path, inventory["scan_roots"])
                    if scan_root is None:
                        raise DistributionOwnershipError(
                            f"{distribution_id}: RECORD is outside declared Scan Roots"
                        )
                    expected_dist_info = (
                        _normalize_distribution_name(dependency["distribution_name"])
                        + "-"
                        + dependency["version"]
                        + ".dist-info"
                    )
                    if dist_info_dir.rsplit("/", 1)[-1] != expected_dist_info:
                        raise DistributionOwnershipError(
                            f"{distribution_id}: dist-info directory does not match "
                            f"declared name/version: {dist_info_dir}"
                        )

                    metadata_path = dist_info_dir + "/METADATA"
                    if metadata_path not in owned:
                        raise DistributionOwnershipError(
                            f"{distribution_id}: missing owned METADATA file"
                        )
                    metadata_bytes = _read_regular_file(
                        root_fd, metadata_path, self.MAX_RECORD_BYTES
                    )
                    _verify_metadata(
                        metadata_bytes,
                        expected[metadata_path]["sha256"],
                        dependency["distribution_name"],
                        dependency["version"],
                        distribution_id,
                    )

                    record_bytes = _read_regular_file(
                        root_fd, record_path, self.MAX_RECORD_BYTES
                    )
                    if hashlib.sha256(record_bytes).hexdigest() != expected[record_path]["sha256"]:
                        raise DistributionOwnershipError(
                            f"{distribution_id}: RECORD bytes differ from Inventory"
                        )
                    record_rows = _parse_record(record_bytes, distribution_id)
                    listed: set[str] = set()
                    for row_path, row_hash, row_size in record_rows:
                        installed_path = _resolve_record_path(scan_root, row_path)
                        if installed_path in listed:
                            raise DistributionOwnershipError(
                                f"{distribution_id}: duplicate RECORD path {row_path!r}"
                            )
                        listed.add(installed_path)
                        if installed_path not in expected:
                            raise DistributionOwnershipError(
                                f"{distribution_id}: RECORD references file outside Inventory: "
                                f"{row_path!r}"
                            )
                        owner = expected[installed_path]["distribution_id"]
                        if owner != distribution_id:
                            raise DistributionOwnershipError(
                                f"{distribution_id}: RECORD claims {installed_path!r}, "
                                f"but Inventory assigns it to {owner!r}"
                            )
                        if installed_path == record_path:
                            if row_hash or row_size:
                                raise DistributionOwnershipError(
                                    f"{distribution_id}: RECORD must have empty hash and size "
                                    "for its own RECORD entry"
                                )
                        elif not row_hash and not row_size and _is_unrecorded_bytecode_cache(installed_path):
                            pass
                        else:
                            if not row_hash or not row_size:
                                raise DistributionOwnershipError(
                                    f"{distribution_id}: non-RECORD entry lacks hash or size: "
                                    f"{row_path!r}"
                                )
                            expected_hash = _decode_record_sha256(
                                row_hash, distribution_id, row_path
                            )
                            actual = scanned[installed_path]
                            if expected_hash != actual.sha256:
                                raise DistributionOwnershipError(
                                    f"{distribution_id}: RECORD SHA-256 mismatch: {installed_path}"
                                )
                            if int(row_size) != actual.size:
                                raise DistributionOwnershipError(
                                    f"{distribution_id}: RECORD size mismatch: {installed_path}"
                                )
                        previous = claimed_paths.get(installed_path)
                        if previous is not None and previous != distribution_id:
                            raise DistributionOwnershipError(
                                f"Ambiguous RECORD ownership for {installed_path}"
                            )
                        claimed_paths[installed_path] = distribution_id

                    if listed != owned:
                        missing = sorted(owned - listed)
                        extra = sorted(listed - owned)
                        raise DistributionOwnershipError(
                            f"{distribution_id}: RECORD/Inventory file set mismatch; "
                            f"missing={missing}, extra={extra}"
                        )
                    distributions.append(
                        VerifiedDistributionOwnership(
                            distribution_id=distribution_id,
                            distribution_name=dependency["distribution_name"],
                            version=dependency["version"],
                            record_path=record_path,
                            file_paths=tuple(sorted(owned)),
                        )
                    )
            finally:
                import os
                os.close(root_fd)

            if set(claimed_paths) != set(expected):
                missing = sorted(set(expected) - set(claimed_paths))
                raise DistributionOwnershipError(
                    f"Inventory files have no independently verified RECORD owner: {missing}"
                )
            return DistributionOwnershipResult(
                environment_scan=scan,
                distributions=tuple(sorted(distributions, key=lambda item: item.distribution_id)),
            )
        except (DistributionOwnershipError, InventoryScanError):
            raise
        except Exception as exc:
            raise DistributionOwnershipError(
                f"Distribution ownership verification failed: {exc}"
            ) from exc


def _normalize_distribution_name(value: str) -> str:
    return re.sub(r"[-_.]+", "_", value).lower()


def _containing_scan_root(path: str, roots: list[str]) -> str | None:
    matches = [root for root in roots if path.startswith(root.rstrip("/") + "/")]
    return max(matches, key=len) if len(matches) == 1 else None


def _resolve_record_path(scan_root: str, value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value.startswith("/")
        or "\\" in value
        or "\x00" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise DistributionOwnershipError(f"Unsafe RECORD path: {value!r}")
    resolved = posixpath.normpath(posixpath.join(scan_root, value))
    if resolved in {"", ".", ".."} or resolved.startswith("../") or resolved.startswith("/"):
        raise DistributionOwnershipError(f"RECORD path escapes Environment root: {value!r}")
    return resolved


def _parse_record(raw: bytes, distribution_id: str) -> list[tuple[str, str, str]]:
    try:
        text = raw.decode("utf-8", errors="strict")
        rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise DistributionOwnershipError(
            f"{distribution_id}: RECORD is not valid UTF-8 CSV: {exc}"
        ) from exc
    if not rows:
        raise DistributionOwnershipError(f"{distribution_id}: RECORD is empty")
    result = []
    for index, row in enumerate(rows, start=1):
        if len(row) != 3:
            raise DistributionOwnershipError(
                f"{distribution_id}: RECORD row {index} must have exactly 3 columns"
            )
        path, digest, size = row
        if not path:
            raise DistributionOwnershipError(
                f"{distribution_id}: RECORD row {index} has an empty path"
            )
        if size and (not size.isascii() or not size.isdecimal()):
            raise DistributionOwnershipError(
                f"{distribution_id}: invalid RECORD size on row {index}"
            )
        result.append((path, digest, size))
    return result


def _decode_record_sha256(value: str, distribution_id: str, path: str) -> str:
    algorithm, separator, encoded = value.partition("=")
    if separator != "=" or algorithm != "sha256" or not encoded:
        raise DistributionOwnershipError(
            f"{distribution_id}: RECORD must use sha256 for {path!r}"
        )
    if not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
        raise DistributionOwnershipError(
            f"{distribution_id}: invalid RECORD SHA-256 encoding for {path!r}"
        )
    try:
        padded = encoded + "=" * (-len(encoded) % 4)
        digest = base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
    except (ValueError, UnicodeEncodeError) as exc:
        raise DistributionOwnershipError(
            f"{distribution_id}: invalid RECORD SHA-256 for {path!r}"
        ) from exc
    if len(digest) != 32:
        raise DistributionOwnershipError(
            f"{distribution_id}: invalid RECORD SHA-256 length for {path!r}"
        )
    return digest.hex()


def _verify_metadata(
    raw: bytes, expected_sha256: str, distribution_name: str, version: str, distribution_id: str
) -> None:
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise DistributionOwnershipError(f"{distribution_id}: METADATA bytes differ from Inventory")
    try:
        message = BytesParser(policy=compat32).parsebytes(raw)
    except Exception as exc:
        raise DistributionOwnershipError(
            f"{distribution_id}: cannot parse METADATA: {exc}"
        ) from exc
    actual_name = message.get("Name")
    actual_version = message.get("Version")
    if not actual_name or _normalize_distribution_name(actual_name) != _normalize_distribution_name(distribution_name):
        raise DistributionOwnershipError(
            f"{distribution_id}: METADATA Name does not match Manifest"
        )
    if actual_version != version:
        raise DistributionOwnershipError(
            f"{distribution_id}: METADATA Version does not match Manifest"
        )


def _read_regular_file(root_fd: int, relative_path: str, limit: int) -> bytes:
    import os
    parts = _validate_parts(relative_path)
    directory_fd = os.dup(root_fd)
    opened = [directory_fd]
    try:
        for part in parts[:-1]:
            next_fd = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                dir_fd=directory_fd,
            )
            opened.append(next_fd)
            directory_fd = next_fd
        fd = os.open(
            parts[-1],
            os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NONBLOCK", 0),
            dir_fd=directory_fd,
        )
        opened.append(fd)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise DistributionOwnershipError(f"Not a regular file: {relative_path}")
        if before.st_size > limit:
            raise DistributionOwnershipError(f"Metadata file exceeds size limit: {relative_path}")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(1024 * 1024, limit + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > limit:
                raise DistributionOwnershipError(
                    f"Metadata file exceeds size limit: {relative_path}"
                )
        after = os.fstat(fd)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
        ):
            raise DistributionOwnershipError(f"File changed while reading: {relative_path}")
        return b"".join(chunks)
    finally:
        for fd in reversed(opened):
            os.close(fd)
