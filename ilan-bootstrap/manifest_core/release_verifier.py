from __future__ import annotations
import hashlib, os
from dataclasses import dataclass
from datetime import datetime
from os import PathLike
from typing import Any
from .artifact_reader import ArtifactReader, VerifiedArtifact
from .canonical import canonical_json
from .signature import verify_manifest_signature
from .trust import parse_trusted_keys_json, validate_trusted_keys
from .validation import parse_manifest_json

class ReleaseVerificationError(ValueError):
    """Release failed independent verification."""

@dataclass(frozen=True)
class VerifiedRelease:
    release_path: str
    manifest: dict[str,Any]
    manifest_sha256: str
    signature_sha256: str
    artifacts: dict[str,VerifiedArtifact]
    files: tuple[str,...]

class ReleaseVerifier:
    """Verify signed manifest, external trust, complete file set and artifact hashes."""
    def verify(self,release_root:str|PathLike[str],trusted_keys:dict[str,Any]|bytes|str,*,now:datetime|None=None)->VerifiedRelease:
        try:
            trust=parse_trusted_keys_json(trusted_keys) if isinstance(trusted_keys,(bytes,str)) else trusted_keys
            validate_trusted_keys(trust)
            if now is not None and (now.tzinfo is None or now.utcoffset() is None):
                raise ReleaseVerificationError("Verification time must be timezone-aware")
            with ArtifactReader(release_root) as reader:
                files=reader.list_files()
                controls={"manifest.json","manifest.sig"}
                if not controls.issubset(files):
                    raise ReleaseVerificationError(f"Missing control files: {sorted(controls-set(files))}")
                mf=reader.read_raw("manifest","manifest.json")
                manifest=parse_manifest_json(mf.content)
                canonical=canonical_json(manifest)
                if mf.content!=canonical: raise ReleaseVerificationError("manifest.json is not RFC 8785 canonical bytes")
                sf=reader.read_raw("manifest-signature","manifest.sig")
                try: signature=sf.content.decode("ascii")
                except UnicodeDecodeError as exc: raise ReleaseVerificationError("manifest.sig must be ASCII Base64") from exc
                verify_manifest_signature(manifest,signature,trust,now=now)
                records=manifest["artifacts"]
                expected=controls|{item["path"] for item in records}
                actual=set(files)
                missing=sorted(expected-actual); extra=sorted(actual-expected)
                if missing or extra:
                    raise ReleaseVerificationError(f"Release file set mismatch; missing={missing}, extra={extra}")
                verified={}
                for record in records:
                    item=reader.read_verified(record); verified[item.artifact_id]=item
                return VerifiedRelease(os.fspath(release_root),manifest,hashlib.sha256(mf.content).hexdigest(),
                    hashlib.sha256(sf.content).hexdigest(),verified,files)
        except ReleaseVerificationError: raise
        except Exception as exc: raise ReleaseVerificationError(f"Release verification failed: {exc}") from exc
