"""Full-file FSCR v1 interoperability tests for PyNaCl and ctypes/libsodium.

The production backend remains unchanged. These tests exercise the existing
file format in both directions and validate chunk-boundary behavior.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from crypt_stream.backend import SecretStreamBackend
from crypt_stream.exceptions import AuthenticationError, TruncatedFileError


MODULE_PATH = Path(__file__).with_name("ctypes_bindings.py")
SPEC = importlib.util.spec_from_file_location(
    "crypt_stream_ctypes_file_interop_experiment",
    MODULE_PATH,
)
assert SPEC is not None and SPEC.loader is not None
ctypes_backend = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ctypes_backend)

CHUNK_SIZE = SecretStreamBackend.CHUNK_SIZE
FILE_PREFIX = SecretStreamBackend.FILE_PREFIX


@pytest.fixture(scope="module")
def sodium():
    try:
        return ctypes_backend.Libsodium()
    except ctypes_backend.SodiumUnavailableError as exc:
        pytest.skip(f"libsodium is not available: {exc}")


def _ctypes_encrypt_file(source: Path, destination: Path, key: bytes, sodium):
    state = sodium.new_state()
    header = sodium.init_push(state, key)

    with source.open("rb") as src, destination.open("wb") as dst:
        dst.write(FILE_PREFIX)
        dst.write(header)

        current = src.read(CHUNK_SIZE)
        if not current:
            dst.write(
                sodium.push(
                    state,
                    b"",
                    ad=FILE_PREFIX,
                    tag=ctypes_backend.TAG_FINAL,
                )
            )
            return

        while True:
            next_chunk = src.read(CHUNK_SIZE)
            final = not next_chunk
            dst.write(
                sodium.push(
                    state,
                    current,
                    ad=FILE_PREFIX,
                    tag=(
                        ctypes_backend.TAG_FINAL
                        if final
                        else ctypes_backend.TAG_MESSAGE
                    ),
                )
            )
            if final:
                return
            current = next_chunk


def _ctypes_decrypt_file(source: Path, destination: Path, key: bytes, sodium):
    with source.open("rb") as src:
        prefix = src.read(len(FILE_PREFIX))
        assert prefix == FILE_PREFIX

        header = src.read(sodium.header_bytes)
        assert len(header) == sodium.header_bytes

        state = sodium.new_state()
        sodium.init_pull(state, header, key)

        with destination.open("wb") as dst:
            while True:
                ciphertext = src.read(CHUNK_SIZE + sodium.tag_bytes)
                if not ciphertext:
                    raise AssertionError("FSCR stream ended without TAG_FINAL")

                plaintext, tag = sodium.pull(
                    state,
                    ciphertext,
                    ad=FILE_PREFIX,
                )
                dst.write(plaintext)

                if tag == ctypes_backend.TAG_FINAL:
                    assert src.read(1) == b""
                    return


@pytest.mark.parametrize(
    "size",
    [
        0,
        1,
        CHUNK_SIZE - 1,
        CHUNK_SIZE,
        CHUNK_SIZE + 1,
        2 * CHUNK_SIZE,
        2 * CHUNK_SIZE + 1,
    ],
)
def test_pynacl_file_encrypt_ctypes_file_decrypt(tmp_path, sodium, size):
    key = bytes(range(32))
    original = bytes((index % 251 for index in range(size)))
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "source.bin.fscr"
    recovered = tmp_path / "recovered.bin"
    source.write_bytes(original)

    SecretStreamBackend().encrypt_file(source, encrypted, key)
    _ctypes_decrypt_file(encrypted, recovered, key, sodium)

    assert recovered.read_bytes() == original


@pytest.mark.parametrize(
    "size",
    [
        0,
        1,
        CHUNK_SIZE - 1,
        CHUNK_SIZE,
        CHUNK_SIZE + 1,
        2 * CHUNK_SIZE,
        2 * CHUNK_SIZE + 1,
    ],
)
def test_ctypes_file_encrypt_pynacl_file_decrypt(tmp_path, sodium, size):
    key = b"F" * 32
    original = bytes((index % 239 for index in range(size)))
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "source.bin.fscr"
    recovered = tmp_path / "recovered.bin"
    source.write_bytes(original)

    _ctypes_encrypt_file(source, encrypted, key, sodium)
    SecretStreamBackend().decrypt_file(encrypted, recovered, key)

    assert recovered.read_bytes() == original


def test_pynacl_backend_rejects_truncated_ctypes_file(tmp_path, sodium):
    key = b"T" * 32
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "source.bin.fscr"
    recovered = tmp_path / "recovered.bin"
    source.write_bytes(b"payload")

    _ctypes_encrypt_file(source, encrypted, key, sodium)
    encrypted.write_bytes(encrypted.read_bytes()[:-1])

    with pytest.raises((AuthenticationError, TruncatedFileError)):
        SecretStreamBackend().decrypt_file(encrypted, recovered, key)
    assert not recovered.exists()
