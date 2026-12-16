from __future__ import annotations

import base64
import binascii
import hashlib
import os
from dataclasses import dataclass
from datetime import datetime
from os import PathLike
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .artifact_reader import ArtifactReader, VerifiedArtifact
from .canonical import canonical_json
from .trust import (
    TrustConfigurationError,
    get_active_trusted_key,
    parse_trusted_keys_json,
    validate_trusted_keys,
)
from .validation_v2 import (
    parse_manifest_v2_json,
    parse_python_runtime_inventory_v1_json,
    validate_manifest_and_inventory_v2,
)


class ReleaseV2VerificationError(ValueError):
    """Raised when a Manifest v2 Release fails independent verification."""


@dataclass(frozen=True)
class VerifiedReleaseV2:
    """Immutable verified byte snapshot for a Manifest v2 Release."""

    release_path: str
    manifest: dict[str, Any]
    inventory: dict[str, Any]
    manifest_sha256: str
    signature_sha256: str
    artifacts: dict[str, VerifiedArtifact]
    files: tuple[str, ...]


class ReleaseVerifierV2:
    """Verify Manifest v2, external trust, exact Release contents and Inventory."""

    def verify(
        self,
        release_root: str | PathLike[str],
        trusted_keys: dict[str, Any] | bytes | str,
        *,
        now: datetime | None = None,
    ) -> VerifiedReleaseV2:
        try:
            trust = (
                parse_trusted_keys_json(trusted_keys)
                if isinstance(trusted_keys, (bytes, str))
                else trusted_keys
            )
            validate_trusted_keys(trust)
            if now is not None and (now.tzinfo is None or now.utcoffset() is None):
                raise ReleaseV2VerificationError("Verification time must be timezone-aware")

            with ArtifactReader(release_root) as reader:
                files = reader.list_files()
                controls = {"manifest.json", "manifest.sig"}
                if not controls.issubset(files):
                    missing_controls = sorted(controls - set(files))
                    raise ReleaseV2VerificationError(
                        f"Missing control files: {missing_controls}"
                    )

                manifest_file = reader.read_raw("manifest", "manifest.json")
                manifest = parse_manifest_v2_json(manifest_file.content)
                manifest_bytes = canonical_json(manifest)
                if manifest_file.content != manifest_bytes:
                    raise ReleaseV2VerificationError(
                        "manifest.json is not RFC 8785 canonical bytes"
                    )

                signature_file = reader.read_raw("manifest-signature", "manifest.sig")
                _verify_v2_signature(manifest, signature_file.content, trust, now=now)

                artifact_records = manifest["artifacts"]
                expected_files = controls | {record["path"] for record in artifact_records}
                actual_files = set(files)
                missing = sorted(expected_files - actual_files)
                extra = sorted(actual_files - expected_files)
                if missing or extra:
                    raise ReleaseV2VerificationError(
                        f"Release file set mismatch; missing={missing}, extra={extra}"
                    )

                verified: dict[str, VerifiedArtifact] = {}
                for record in artifact_records:
                    item = reader.read_verified(record)
                    verified[item.artifact_id] = item

                runtime = manifest["python_runtime"]
                for dependency in runtime["external_dependencies"]:
                    wheel = verified[dependency["wheel_artifact_id"]]
                    if not wheel.path.lower().endswith(".whl"):
                        raise ReleaseV2VerificationError(
                            f"Wheel Artifact path must end with .whl: {wheel.path}"
                        )
                    if hashlib.sha256(wheel.content).hexdigest() != dependency["wheel_sha256"]:
                        raise ReleaseV2VerificationError(
                            f"Wheel bytes do not match declared hash: {dependency['dependency_id']}"
                        )

                inventory_artifact = verified[runtime["inventory_artifact_id"]]
                inventory = parse_python_runtime_inventory_v1_json(
                    inventory_artifact.content
                )
                validate_manifest_and_inventory_v2(manifest, inventory)

                return VerifiedReleaseV2(
                    release_path=os.fspath(release_root),
                    manifest=manifest,
                    inventory=inventory,
                    manifest_sha256=hashlib.sha256(manifest_file.content).hexdigest(),
                    signature_sha256=hashlib.sha256(signature_file.content).hexdigest(),
                    artifacts=verified,
                    files=files,
                )
        except ReleaseV2VerificationError:
            raise
        except Exception as exc:
            raise ReleaseV2VerificationError(
                f"Manifest v2 Release verification failed: {exc}"
            ) from exc


def _verify_v2_signature(
    manifest: dict[str, Any],
    detached_signature: bytes,
    trusted_keys: dict[str, Any],
    *,
    now: datetime | None,
) -> None:
    try:
        signature_text = detached_signature.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ReleaseV2VerificationError(
            "manifest.sig must contain ASCII Base64"
        ) from exc

    try:
        signature = base64.b64decode(signature_text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ReleaseV2VerificationError(
            "manifest.sig is not valid Base64"
        ) from exc
    if len(signature) != 64:
        raise ReleaseV2VerificationError(
            "Ed25519 detached signature must be exactly 64 bytes"
        )

    try:
        public_key_bytes = get_active_trusted_key(
            trusted_keys, manifest["signing"]["key_id"], now=now
        )
        public_key = Ed25519PublicKey.from_public_bytes(public_key_bytes)
        public_key.verify(signature, canonical_json(manifest))
    except TrustConfigurationError:
        raise
    except InvalidSignature as exc:
        raise ReleaseV2VerificationError(
            "Detached Ed25519 signature verification failed"
        ) from exc
    except ValueError as exc:
        raise ReleaseV2VerificationError("Invalid Ed25519 public key") from exc
