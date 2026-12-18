from __future__ import annotations

import pytest

from crypt_stream import key
from crypt_stream.backend import SecretStreamBackend
from crypt_stream.exceptions import (
    AuthenticationError,
    InvalidKeyError,
    TruncatedFileError,
)


def test_tampered_ciphertext_fails_authentication_without_publishing(tmp_path):
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "source.fscr"
    destination = tmp_path / "restored.bin"
    source.write_bytes(b"authenticated payload" * 4096)
    secret = key.generate()

    SecretStreamBackend().encrypt_file(source, encrypted, secret)

    damaged = bytearray(encrypted.read_bytes())
    damaged[-1] ^= 0x01
    encrypted.write_bytes(damaged)

    with pytest.raises(AuthenticationError) as captured:
        SecretStreamBackend().decrypt_file(encrypted, destination, secret)

    assert captured.value.operation == "decrypt"
    assert captured.value.stage == "authenticate_segment"
    assert not destination.exists()
    assert not list(tmp_path.glob(".restored.bin.*.tmp"))


def test_truncated_header_has_specific_error_and_context(tmp_path):
    source = tmp_path / "truncated-header.fscr"
    destination = tmp_path / "restored.bin"
    source.write_bytes(b"FSCR\\x01short")

    with pytest.raises(TruncatedFileError) as captured:
        SecretStreamBackend().decrypt_file(source, destination, key.generate())

    assert captured.value.operation == "decrypt"
    assert captured.value.stage == "read_header"
    assert captured.value.source == source
    assert captured.value.destination == destination
    assert not destination.exists()


@pytest.mark.parametrize("secret", [b"", b"x" * 31, b"x" * 33])
def test_backend_rejects_invalid_encryption_key(secret):
    backend = SecretStreamBackend()

    with pytest.raises(InvalidKeyError):
        backend.init_encrypt(secret)


@pytest.mark.parametrize("secret", [b"", b"x" * 31, b"x" * 33])
def test_backend_rejects_invalid_decryption_key(secret):
    backend = SecretStreamBackend()
    valid_secret = key.generate()
    header = backend.init_encrypt(valid_secret)
    backend.close()

    with pytest.raises(InvalidKeyError):
        backend.init_decrypt(secret, header)


def test_backend_rejects_segments_after_finalization():
    backend = SecretStreamBackend()
    header = backend.init_encrypt(key.generate())
    assert header
    backend.encrypt_segment(b"payload", final=True)

    with pytest.raises(RuntimeError, match="finalizado"):
        backend.encrypt_segment(b"unexpected")

    backend.close()


def test_backend_close_resets_stream_state():
    backend = SecretStreamBackend()
    backend.init_encrypt(key.generate())
    backend.close()

    assert backend._stream is None
    assert backend._finalized is False

    with pytest.raises(RuntimeError, match="no inicializado"):
        backend.encrypt_segment(b"payload")
