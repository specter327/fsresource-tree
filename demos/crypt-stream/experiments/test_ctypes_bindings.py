"""Tests for the isolated ctypes/libsodium SecretStream experiment.

Run from the repository root:
    python -m pytest demos/crypt-stream/experiments/test_ctypes_bindings.py -q
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


MODULE_PATH = Path(__file__).with_name("ctypes_bindings.py")
SPEC = importlib.util.spec_from_file_location(
    "crypt_stream_ctypes_experiment",
    MODULE_PATH,
)
assert SPEC is not None and SPEC.loader is not None
ctypes_backend = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ctypes_backend)


@pytest.fixture(scope="module")
def sodium():
    try:
        return ctypes_backend.Libsodium()
    except ctypes_backend.SodiumUnavailableError as exc:
        pytest.skip(f"libsodium is not available: {exc}")


@pytest.mark.parametrize(
    "chunks",
    [
        [b""],
        [b"short message"],
        [bytes(range(256))],
        [b"a" * 65536],
        [b"a" * 65536, b"b" * 17, b"", b"last"],
    ],
)
def test_secretstream_round_trip(sodium, chunks):
    key = bytes(range(32))
    associated_data = b"crypt-stream ctypes experiment"

    encrypt_state = sodium.new_state()
    header = sodium.init_push(encrypt_state, key)

    encrypted = []
    for index, chunk in enumerate(chunks):
        final = index == len(chunks) - 1
        encrypted.append(
            sodium.push(
                encrypt_state,
                chunk,
                ad=associated_data,
                tag=(
                    ctypes_backend.TAG_FINAL
                    if final
                    else ctypes_backend.TAG_MESSAGE
                ),
            )
        )

    decrypt_state = sodium.new_state()
    sodium.init_pull(decrypt_state, header, key)

    recovered = []
    for index, ciphertext in enumerate(encrypted):
        plaintext, tag = sodium.pull(
            decrypt_state,
            ciphertext,
            ad=associated_data,
        )
        recovered.append(plaintext)
        expected_tag = (
            ctypes_backend.TAG_FINAL
            if index == len(encrypted) - 1
            else ctypes_backend.TAG_MESSAGE
        )
        assert tag == expected_tag

    assert recovered == chunks


def test_rejects_modified_ciphertext(sodium):
    key = b"k" * 32
    state = sodium.new_state()
    header = sodium.init_push(state, key)
    ciphertext = bytearray(
        sodium.push(
            state,
            b"authenticated payload",
            ad=b"metadata",
            tag=ctypes_backend.TAG_FINAL,
        )
    )
    ciphertext[-1] ^= 0x01

    decrypt_state = sodium.new_state()
    sodium.init_pull(decrypt_state, header, key)

    with pytest.raises(ctypes_backend.SodiumOperationError):
        sodium.pull(decrypt_state, bytes(ciphertext), ad=b"metadata")


def test_rejects_wrong_associated_data(sodium):
    key = b"z" * 32
    state = sodium.new_state()
    header = sodium.init_push(state, key)
    ciphertext = sodium.push(
        state,
        b"payload",
        ad=b"expected metadata",
        tag=ctypes_backend.TAG_FINAL,
    )

    decrypt_state = sodium.new_state()
    sodium.init_pull(decrypt_state, header, key)

    with pytest.raises(ctypes_backend.SodiumOperationError):
        sodium.pull(decrypt_state, ciphertext, ad=b"wrong metadata")


def test_rejects_invalid_key_size(sodium):
    with pytest.raises(ValueError):
        sodium.init_push(sodium.new_state(), b"short")
