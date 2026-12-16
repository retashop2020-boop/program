from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from os import PathLike
from typing import Any

from .distribution_ownership import (
    DistributionOwnershipResult,
    DistributionOwnershipVerifier,
)
from .release_verifier_v2 import ReleaseVerifierV2, VerifiedReleaseV2
from .runtime_identity import (
    RuntimeIdentityVerification,
    RuntimeIdentityVerifier,
)


class PreflightVerificationError(ValueError):
    """Raised when any mandatory Manifest v2 preflight stage fails."""

    def __init__(self, stage: str, cause: Exception):
        self.stage = stage
        self.cause = cause
        super().__init__(f"Manifest v2 preflight failed at {stage}: {cause}")


@dataclass(frozen=True)
class PythonRuntimePreflightResult:
    """Complete preflight evidence; no Runtime or Loader is activated."""

    verified_release: VerifiedReleaseV2
    runtime_identity: RuntimeIdentityVerification
    distribution_ownership: DistributionOwnershipResult

    @property
    def inventory_scan(self):
        return self.distribution_ownership.environment_scan


class PythonRuntimePreflight:
    """Run all trust gates in fail-closed order before a future Runtime startup.

    Order:
      1. Verify signed Release and obtain its immutable verified-byte snapshot.
      2. Compare the active interpreter identity to the verified Manifest.
      3. Scan the live Environment against the verified Inventory.
      4. Verify installed Distribution ownership using RECORD/METADATA.

    The DistributionOwnershipVerifier currently performs steps 3 and 4
    internally and returns the scan evidence with its ownership result.
    This orchestrator deliberately does not activate Runtime/Finder/Loader.
    """

    def __init__(
        self,
        *,
        release_verifier: ReleaseVerifierV2 | None = None,
        identity_verifier: RuntimeIdentityVerifier | None = None,
        ownership_verifier: DistributionOwnershipVerifier | None = None,
    ):
        self._release_verifier = release_verifier or ReleaseVerifierV2()
        self._identity_verifier = identity_verifier or RuntimeIdentityVerifier()
        self._ownership_verifier = ownership_verifier or DistributionOwnershipVerifier()

    def verify(
        self,
        release_root: str | PathLike[str],
        trusted_keys: dict[str, Any] | bytes | str,
        environment_root: str | PathLike[str],
        *,
        now: datetime | None = None,
    ) -> PythonRuntimePreflightResult:
        try:
            verified_release = self._release_verifier.verify(
                release_root, trusted_keys, now=now
            )
        except Exception as exc:
            raise PreflightVerificationError("release", exc) from exc

        try:
            runtime_identity = self._identity_verifier.verify(
                verified_release.manifest
            )
        except Exception as exc:
            raise PreflightVerificationError("runtime_identity", exc) from exc

        try:
            ownership = self._ownership_verifier.verify(
                environment_root,
                verified_release.inventory,
                verified_release.manifest,
            )
        except InventoryScanError as exc:
            raise PreflightVerificationError("inventory_scan", exc) from exc
        except DistributionOwnershipError as exc:
            raise PreflightVerificationError("distribution_ownership", exc) from exc
        except Exception as exc:
            raise PreflightVerificationError("distribution_ownership", exc) from exc

        if ownership.environment_scan.environment_root != runtime_identity.identity.prefix:
            cause = ValueError("Scanned Environment root does not equal verified sys.prefix")
            raise PreflightVerificationError("environment_binding", cause)
        if ownership.environment_scan.environment_id != runtime_identity.environment_id:
            cause = ValueError("Scanned Environment ID differs from Runtime identity")
            raise PreflightVerificationError("environment_binding", cause)

        return PythonRuntimePreflightResult(
            verified_release=verified_release,
            runtime_identity=runtime_identity,
            distribution_ownership=ownership,
        )
