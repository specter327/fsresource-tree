"""Cross-implementation tests between ctypes/libsodium and PyNaCl.

These tests verify wire compatibility at the SecretStream segment level.
They do not alter or replace crypt_stream's production backend.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from nacl.bindings import (
    crypto_secretstream_xchacha20poly1305_TAG_FINAL,
    crypto_secretstream_xchacha20poly1305_TAG_MESSAGE,
    crypto_secretstream_xchacha20poly1305_init_pull,
    crypto_secretstream_xchacha20poly1305_init_push,
    crypto_secretstream_xchacha20poly1305_pull,
    crypto_secretstream_xchacha20poly1305_push,
    crypto_secretstream_xchacha20poly1305_state,
)
from nacl.exceptions import RuntimeError as NaClRuntimeError


MODULE_PATH = Path(__file__).with_name("ctypes_bindings.py")
SPEC = importlib.util.spec_from_file_location(
    "crypt_stream_ctypes_interop_experiment",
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


def _chunks():
    return [
        b"",
        b"PyNaCl <-> ctypes interoperability",
        bytes(range(256)),
        b"Z" * (64 * 1024),
        b"last segment",
    ]


def test_ctypes_encrypt_pynacl_decrypt(sodium):
    key = bytes(range(32))
    ad = b"FSCR" + bytes([1])
    chunks = _chunks()

    native_state = sodium.new_state()
    header = sodium.init_push(native_state, key)
    ciphertexts = [
        sodium.push(
            native_state,
            chunk,
            ad=ad,
            tag=(
                ctypes_backend.TAG_FINAL
                if index == len(chunks) - 1
                else ctypes_backend.TAG_MESSAGE
            ),
        )
        for index, chunk in enumerate(chunks)
    ]

    pynacl_state = crypto_secretstream_xchacha20poly1305_state()
    crypto_secretstream_xchacha20poly1305_init_pull(
        pynacl_state,
        header,
        key,
    )

    recovered = []
    for index, ciphertext in enumerate(ciphertexts):
        plaintext, tag = crypto_secretstream_xchacha20poly1305_pull(
            pynacl_state,
            ciphertext,
            ad=ad,
        )
        recovered.append(plaintext)
        expected_tag = (
            crypto_secretstream_xchacha20poly1305_TAG_FINAL
            if index == len(ciphertexts) - 1
            else crypto_secretstream_xchacha20poly1305_TAG_MESSAGE
        )
        assert tag == expected_tag

    assert recovered == chunks


def test_pynacl_encrypt_ctypes_decrypt(sodium):
    key = b"K" * 32
    ad = b"FSCR" + bytes([1])
    chunks = _chunks()

    pynacl_state = crypto_secretstream_xchacha20poly1305_state()
    header = crypto_secretstream_xchacha20poly1305_init_push(
        pynacl_state,
        key,
    )

    ciphertexts = [
        crypto_secretstream_xchacha20poly1305_push(
            pynacl_state,
            chunk,
            ad=ad,
            tag=(
                crypto_secretstream_xchacha20poly1305_TAG_FINAL
                if index == len(chunks) - 1
                else crypto_secretstream_xchacha20poly1305_TAG_MESSAGE
            ),
        )
        for index, chunk in enumerate(chunks)
    ]

    native_state = sodium.new_state()
    sodium.init_pull(native_state, header, key)

    recovered = []
    for index, ciphertext in enumerate(ciphertexts):
        plaintext, tag = sodium.pull(
            native_state,
            ciphertext,
            ad=ad,
        )
        recovered.append(plaintext)
        expected_tag = (
            ctypes_backend.TAG_FINAL
            if index == len(ciphertexts) - 1
            else ctypes_backend.TAG_MESSAGE
        )
        assert tag == expected_tag

    assert recovered == chunks


def test_ctypes_rejects_pynacl_ciphertext_with_wrong_key(sodium):
    key = b"A" * 32
    wrong_key = b"B" * 32
    state = crypto_secretstream_xchacha20poly1305_state()
    header = crypto_secretstream_xchacha20poly1305_init_push(state, key)
    ciphertext = crypto_secretstream_xchacha20poly1305_push(
        state,
        b"authenticated payload",
        ad=b"metadata",
        tag=crypto_secretstream_xchacha20poly1305_TAG_FINAL,
    )

    native_state = sodium.new_state()
    sodium.init_pull(native_state, header, wrong_key)

    with pytest.raises(ctypes_backend.SodiumOperationError):
        sodium.pull(native_state, ciphertext, ad=b"metadata")
