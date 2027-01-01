import struct

import numpy as np
import pytest

from openfoodfacts.ml.triton import deserialize_byte_tensor, serialize_byte_tensor


def test_deserialize_byte_tensor_empty():
    assert deserialize_byte_tensor(b"") == []


def test_deserialize_byte_tensor_valid():
    payload = serialize_byte_tensor(
        np.array(["hello", "", "café", "world"], dtype=np.object_)
    )
    assert isinstance(payload, bytes)
    assert deserialize_byte_tensor(payload) == ["hello", "", "café", "world"]


@pytest.mark.parametrize(
    "data",
    [
        b"\x01",
        b"\x01\x00",
        b"\x01\x00\x00",
        struct.pack("<I", 2) + b"hi" + b"\x01\x00\x00",
    ],
)
def test_deserialize_byte_tensor_truncated_length_prefix(data: bytes):
    with pytest.raises(ValueError, match="truncated length prefix"):
        deserialize_byte_tensor(data)


@pytest.mark.parametrize(
    "data",
    [
        struct.pack("<I", 10) + b"hi",
        struct.pack("<I", 1),
        struct.pack("<I", 2) + b"hi" + struct.pack("<I", 5) + b"ab",
        struct.pack("<I", 0xFFFFFFFF) + b"hi",
    ],
)
def test_deserialize_byte_tensor_truncated_payload(data: bytes):
    with pytest.raises(ValueError, match="truncated byte tensor"):
        deserialize_byte_tensor(data)


def test_deserialize_byte_tensor_invalid_utf8_raises_unicode_decode_error():
    data = struct.pack("<I", 1) + b"\xff"
    with pytest.raises(UnicodeDecodeError):
        deserialize_byte_tensor(data)
