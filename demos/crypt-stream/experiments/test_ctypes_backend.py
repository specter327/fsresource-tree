"""File-operation tests for the experimental ctypes SecretStream backend."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from crypt_stream.backend import SecretStreamBackend
from crypt_stream.exceptions import (
    AuthenticationError,
    DestinationExistsError,
    InvalidFileError,
    InvalidKeyError,
    TruncatedFileError,
)

MODULE_PATH = Path(__file__).with_name("ctypes_backend.py")
SPEC = importlib.util.spec_from_file_location(
    "crypt_stream_ctypes_backend_experiment",
    MODULE_PATH,
)
assert SPEC is not None and SPEC.loader is not None
ctypes_backend_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ctypes_backend_module)
CtypesSecretStreamBackend = ctypes_backend_module.CtypesSecretStreamBackend

CHUNK_SIZE = SecretStreamBackend.CHUNK_SIZE


@pytest.fixture(scope="module")
def backend_available():
    try:
        CtypesSecretStreamBackend()
        return CtypesSecretStreamBackend
    except ctypes_backend_module._bindings.SodiumUnavailableError as exc:
        pytest.skip(f"libsodium is not available: {exc}")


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
def test_ctypes_file_round_trip(tmp_path, backend_available, size):
    key = bytes(range(32))
    original = bytes(index % 251 for index in range(size))
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "source.fscr"
    recovered = tmp_path / "recovered.bin"
    source.write_bytes(original)

    backend_available().encrypt_file(source, encrypted, key)
    backend_available().decrypt_file(encrypted, recovered, key)

    assert recovered.read_bytes() == original
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.parametrize(
    "size",
    [0, 1, CHUNK_SIZE, CHUNK_SIZE + 1, 2 * CHUNK_SIZE + 1],
)
def test_ctypes_encrypt_pynacl_decrypt(tmp_path, backend_available, size):
    key = b"P" * 32
    original = bytes(index % 239 for index in range(size))
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "encrypted.fscr"
    recovered = tmp_path / "recovered.bin"
    source.write_bytes(original)

    backend_available().encrypt_file(source, encrypted, key)
    SecretStreamBackend().decrypt_file(encrypted, recovered, key)

    assert recovered.read_bytes() == original


@pytest.mark.parametrize(
    "size",
    [0, 1, CHUNK_SIZE, CHUNK_SIZE + 1, 2 * CHUNK_SIZE + 1],
)
def test_pynacl_encrypt_ctypes_decrypt(tmp_path, backend_available, size):
    key = b"N" * 32
    original = bytes(index % 233 for index in range(size))
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "encrypted.fscr"
    recovered = tmp_path / "recovered.bin"
    source.write_bytes(original)

    SecretStreamBackend().encrypt_file(source, encrypted, key)
    backend_available().decrypt_file(encrypted, recovered, key)

    assert recovered.read_bytes() == original


def test_rejects_wrong_key_without_publishing_output(
    tmp_path, backend_available
):
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "encrypted.fscr"
    recovered = tmp_path / "recovered.bin"
    source.write_bytes(b"authenticated data")

    backend_available().encrypt_file(source, encrypted, b"A" * 32)

    with pytest.raises(AuthenticationError):
        backend_available().decrypt_file(encrypted, recovered, b"B" * 32)

    assert not recovered.exists()
    assert not list(tmp_path.glob(".recovered.bin.*.tmp"))


def test_rejects_truncated_file_without_publishing_output(
    tmp_path, backend_available
):
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "encrypted.fscr"
    recovered = tmp_path / "recovered.bin"
    source.write_bytes(b"payload")

    backend_available().encrypt_file(source, encrypted, b"T" * 32)
    encrypted.write_bytes(encrypted.read_bytes()[:-1])

    with pytest.raises((AuthenticationError, TruncatedFileError)):
        backend_available().decrypt_file(encrypted, recovered, b"T" * 32)

    assert not recovered.exists()


def test_rejects_data_after_final_tag(tmp_path, backend_available):
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "encrypted.fscr"
    recovered = tmp_path / "recovered.bin"
    source.write_bytes(b"payload")

    backend_available().encrypt_file(source, encrypted, b"X" * 32)
    encrypted.write_bytes(encrypted.read_bytes() + b"trailing")

    with pytest.raises(InvalidFileError):
        backend_available().decrypt_file(encrypted, recovered, b"X" * 32)

    assert not recovered.exists()


def test_does_not_overwrite_existing_destination(tmp_path, backend_available):
    source = tmp_path / "source.bin"
    destination = tmp_path / "destination.fscr"
    source.write_bytes(b"payload")
    destination.write_bytes(b"keep me")

    with pytest.raises(DestinationExistsError):
        backend_available().encrypt_file(source, destination, b"D" * 32)

    assert destination.read_bytes() == b"keep me"
    assert not list(tmp_path.glob(".destination.fscr.*.tmp"))


def test_rejects_invalid_key(tmp_path, backend_available):
    source = tmp_path / "source.bin"
    destination = tmp_path / "encrypted.fscr"
    source.write_bytes(b"payload")

    with pytest.raises(InvalidKeyError):
        backend_available().encrypt_file(source, destination, b"short")

    assert not destination.exists()
