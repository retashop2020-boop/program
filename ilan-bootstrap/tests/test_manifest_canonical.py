import hashlib

import pytest

from manifest_core import canonical_hash, canonical_json


def test_jcs_sorts_object_keys_and_preserves_array_order():
    first = {"z": "€", "a": 1, "items": [3, 2, 1]}
    second = {"items": [3, 2, 1], "a": 1, "z": "€"}

    assert canonical_json(first) == b'{"a":1,"items":[3,2,1],"z":"\xe2\x82\xac"}'
    assert canonical_json(first) == canonical_json(second)
    assert canonical_hash(first) == canonical_hash(second)
    assert canonical_hash({"items": [1, 2]}) != canonical_hash({"items": [2, 1]})


def test_jcs_uses_ecmascript_number_serialization():
    assert canonical_json({"positive_zero": 0.0, "negative_zero": -0.0}) == (
        b'{"negative_zero":0,"positive_zero":0}'
    )
    assert canonical_json({"value": 1e-7}) == b'{"value":1e-7}'


def test_hash_is_sha256_of_exact_canonical_bytes():
    payload = {"manifest_version": 1, "build_id": "test"}
    assert canonical_hash(payload) == hashlib.sha256(canonical_json(payload)).hexdigest()


@pytest.mark.parametrize(
    "value",
    [
        {"value": float("nan")},
        {"value": float("inf")},
        {"value": 9007199254740992},
    ],
)
def test_jcs_rejects_values_outside_its_number_domain(value):
    with pytest.raises((ValueError, TypeError)):
        canonical_json(value)


def test_canonical_json_requires_top_level_object():
    with pytest.raises(TypeError):
        canonical_json([1, 2, 3])
