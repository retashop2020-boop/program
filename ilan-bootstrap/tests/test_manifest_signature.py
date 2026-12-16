import base64
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from manifest_core.signature import (
    ManifestSignatureError,
    sign_manifest,
    verify_manifest_signature,
)
from manifest_core.trust import (
    TrustConfigurationError,
    parse_trusted_keys_json,
    validate_trusted_keys,
)


NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
TEST_PRIVATE_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
TEST_PUBLIC_KEY = TEST_PRIVATE_KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
TEST_PUBLIC_KEY_B64 = base64.b64encode(TEST_PUBLIC_KEY).decode("ascii")


def valid_manifest():
    return {
        "manifest_version": 1,
        "build_id": "build-test",
        "source_commit": "a" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "signing": {"algorithm": "Ed25519", "key_id": "test-key-01"},
        "artifacts": [
            {"artifact_id": "bootstrap", "path": "ilan-bootstrap/main.py", "sha256": "1" * 64}
        ],
        "shared_components": [],
        "tools": [
            {
                "name": "patch_apply",
                "version": "1.0.0",
                "definition_hash": "2" * 64,
                "implementation_hash": "3" * 64,
                "artifact_ids": ["bootstrap"],
            }
        ],
        "environments": [],
        "dependencies": [
            {
                "tool_name": "patch_apply",
                "artifact_ids": ["bootstrap"],
                "shared_component_ids": [],
                "environment_ids": [],
            }
        ],
    }


def trusted_config(*, status="active", valid_from="2026-12-01T00:00:00Z", valid_until=None):
    return {
        "trust_config_version": 1,
        "keys": [
            {
                "key_id": "test-key-01",
                "algorithm": "Ed25519",
                "public_key": TEST_PUBLIC_KEY_B64,
                "status": status,
                "valid_from": valid_from,
                "valid_until": valid_until,
            }
        ],
    }


def test_trusted_key_config_parses_and_validates():
    parsed = parse_trusted_keys_json(__import__("json").dumps(trusted_config()))
    validate_trusted_keys(parsed, now=NOW)


def test_duplicate_trust_key_ids_are_rejected():
    config = trusted_config()
    config["keys"].append(dict(config["keys"][0]))
    with pytest.raises(TrustConfigurationError, match="Duplicate key_id"):
        validate_trusted_keys(config)


def test_trust_parser_rejects_duplicate_json_keys():
    raw = '{"trust_config_version":1,"trust_config_version":1,"keys":[]}'
    with pytest.raises(TrustConfigurationError, match="Duplicate JSON object key"):
        parse_trusted_keys_json(raw)


def test_invalid_public_key_length_is_rejected():
    config = trusted_config()
    config["keys"][0]["public_key"] = base64.b64encode(b"short").decode("ascii")
    with pytest.raises(TrustConfigurationError, match="exactly 32 bytes"):
        validate_trusted_keys(config)


def test_revoked_key_is_rejected():
    manifest = valid_manifest()
    signature = sign_manifest(manifest, TEST_PRIVATE_KEY)
    with pytest.raises(TrustConfigurationError, match="revoked"):
        verify_manifest_signature(manifest, signature, trusted_config(status="revoked"), now=NOW)


def test_key_before_valid_from_is_rejected():
    manifest = valid_manifest()
    signature = sign_manifest(manifest, TEST_PRIVATE_KEY)
    with pytest.raises(TrustConfigurationError, match="not yet valid"):
        verify_manifest_signature(
            manifest, signature,
            trusted_config(valid_from="2026-12-17T00:00:00Z"),
            now=NOW,
        )


def test_key_at_valid_until_is_expired():
    manifest = valid_manifest()
    signature = sign_manifest(manifest, TEST_PRIVATE_KEY)
    with pytest.raises(TrustConfigurationError, match="expired"):
        verify_manifest_signature(
            manifest, signature,
            trusted_config(valid_until="2026-12-16T12:00:00Z"),
            now=NOW,
        )


def test_valid_detached_signature_verifies():
    manifest = valid_manifest()
    signature = sign_manifest(manifest, TEST_PRIVATE_KEY)
    assert verify_manifest_signature(manifest, signature, trusted_config(), now=NOW) is None


def test_modified_manifest_fails_signature_verification():
    manifest = valid_manifest()
    signature = sign_manifest(manifest, TEST_PRIVATE_KEY)
    changed = valid_manifest()
    changed["build_id"] = "tampered-build"
    with pytest.raises(ManifestSignatureError, match="verification failed"):
        verify_manifest_signature(changed, signature, trusted_config(), now=NOW)


def test_malformed_signature_is_rejected():
    with pytest.raises(ManifestSignatureError, match="Base64"):
        verify_manifest_signature(valid_manifest(), "not base64!", trusted_config(), now=NOW)


def test_well_formed_but_modified_signature_is_rejected():
    manifest = valid_manifest()
    signature = bytearray(base64.b64decode(sign_manifest(manifest, TEST_PRIVATE_KEY)))
    signature[0] ^= 0x01
    altered = base64.b64encode(signature).decode("ascii")
    with pytest.raises(ManifestSignatureError, match="verification failed"):
        verify_manifest_signature(manifest, altered, trusted_config(), now=NOW)


def test_unknown_key_id_is_rejected():
    manifest = valid_manifest()
    signature = sign_manifest(manifest, TEST_PRIVATE_KEY)
    config = trusted_config()
    config["keys"][0]["key_id"] = "other-key"
    with pytest.raises(TrustConfigurationError, match="not trusted"):
        verify_manifest_signature(manifest, signature, config, now=NOW)



@pytest.mark.parametrize("version_field", ["manifest_version"])
def test_manifest_boolean_version_is_rejected(version_field):
    manifest = valid_manifest()
    manifest[version_field] = True
    with pytest.raises(ValueError):
        sign_manifest(manifest, TEST_PRIVATE_KEY)


def test_trust_config_boolean_version_is_rejected():
    config = trusted_config()
    config["trust_config_version"] = True
    with pytest.raises(TrustConfigurationError):
        validate_trusted_keys(config)


@pytest.mark.parametrize(
    "valid_from",
    ["not-a-date", "2026-12-01T00:00:00+00:00", "2026-12-01T00:00:00"],
)
def test_trust_key_rejects_malformed_or_non_z_utc_dates(valid_from):
    with pytest.raises(TrustConfigurationError):
        validate_trusted_keys(trusted_config(valid_from=valid_from))


@pytest.mark.parametrize("public_key", ["!!!!", "AQ===", "A", "===="])
def test_trust_key_rejects_malformed_base64(public_key):
    config = trusted_config()
    config["keys"][0]["public_key"] = public_key
    with pytest.raises(TrustConfigurationError):
        validate_trusted_keys(config)


def test_signature_bytes_must_be_ascii():
    with pytest.raises(ManifestSignatureError, match="ASCII"):
        verify_manifest_signature(
            valid_manifest(), bytes([255]), trusted_config(), now=NOW
        )


def test_signing_uses_a_validated_canonical_snapshot():
    manifest = valid_manifest()
    signature = sign_manifest(manifest, TEST_PRIVATE_KEY)
    # Mutating the caller's object after signing must not mutate the signed bytes.
    manifest["build_id"] = "changed-after-signing"
    with pytest.raises(ManifestSignatureError, match="verification failed"):
        verify_manifest_signature(manifest, signature, trusted_config(), now=NOW)
