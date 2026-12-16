from __future__ import annotations

from typing import Any

from .validation import ManifestValidationError, validate_manifest
from .validation_v2 import ManifestV2ValidationError, validate_manifest_v2


class ManifestVersionError(ValueError):
    """Unsupported or invalid Manifest version."""


def validate_manifest_by_version(manifest: dict[str, Any]) -> None:
    """Dispatch to the version-specific validator without upgrading documents."""
    if not isinstance(manifest, dict):
        raise ManifestVersionError("Manifest root must be an object")
    version = manifest.get("manifest_version")
    if version == 1:
        validate_manifest(manifest)
        return
    if version == 2:
        validate_manifest_v2(manifest)
        return
    raise ManifestVersionError(f"Unsupported Manifest version: {version!r}")
