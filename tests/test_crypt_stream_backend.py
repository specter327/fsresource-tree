from __future__ import annotations

import pytest

from crypt_stream import key
from crypt_stream.backend import SecretStreamBackend
from crypt_stream.exceptions import (
    AuthenticationError,
    DestinationExistsError,
    SourceAccessError,
    TemporaryResourceError,
    TruncatedFileError,
    UnsupportedFileVersionError,
)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"single segment",
        b"x" * (64 * 1024),
        b"x" * (64 * 1024 + 37),
        bytes(range(256)) * 1024,
    ],
)
def test_encrypt_decrypt_round_trip(tmp_path, payload):
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "source.fscr"
    decrypted = tmp_path / "restored.bin"
    secret = key.generate()
    source.write_bytes(payload)

    SecretStreamBackend().encrypt_file(source, encrypted, secret)
    SecretStreamBackend().decrypt_file(encrypted, decrypted, secret)

    assert decrypted.read_bytes() == payload
    assert encrypted.read_bytes().startswith(b"FSCR\x01")


def test_missing_source_has_structured_context(tmp_path):
    source = tmp_path / "missing.bin"
    destination = tmp_path / "output.fscr"

    with pytest.raises(SourceAccessError) as captured:
        SecretStreamBackend().encrypt_file(source, destination, key.generate())

    error = captured.value
    assert error.operation == "encrypt"
    assert error.stage == "open_source"
    assert error.source == source
    assert error.destination == destination
    assert error.errno is not None


def test_missing_destination_directory_is_temporary_resource_error(tmp_path):
    source = tmp_path / "source.bin"
    destination = tmp_path / "missing" / "output.fscr"
    source.write_bytes(b"payload")

    with pytest.raises(TemporaryResourceError) as captured:
        SecretStreamBackend().encrypt_file(source, destination, key.generate())

    error = captured.value
    assert error.operation == "encrypt"
    assert error.stage == "create_temporary"
    assert error.source == source
    assert error.destination == destination


def test_existing_destination_is_not_overwritten(tmp_path):
    source = tmp_path / "source.bin"
    destination = tmp_path / "output.fscr"
    source.write_bytes(b"new content")
    destination.write_bytes(b"preserve this")

    with pytest.raises(DestinationExistsError) as captured:
        SecretStreamBackend().encrypt_file(source, destination, key.generate())

    error = captured.value
    assert isinstance(error, FileExistsError)
    assert error.operation == "encrypt"
    assert error.stage == "publish_destination"
    assert error.destination == destination
    assert destination.read_bytes() == b"preserve this"


def test_truncated_prefix_has_specific_error(tmp_path):
    source = tmp_path / "truncated.fscr"
    destination = tmp_path / "restored.bin"
    source.write_bytes(b"FSCR")

    with pytest.raises(TruncatedFileError) as captured:
        SecretStreamBackend().decrypt_file(source, destination, key.generate())

    assert captured.value.operation == "decrypt"
    assert captured.value.stage == "read_file_prefix"


def test_unsupported_file_version_has_specific_error(tmp_path):
    source = tmp_path / "future.fscr"
    destination = tmp_path / "restored.bin"
    source.write_bytes(b"FSCR\x02")

    with pytest.raises(UnsupportedFileVersionError) as captured:
        SecretStreamBackend().decrypt_file(source, destination, key.generate())

    assert captured.value is not None
    assert not destination.exists()


def test_missing_final_tag_is_reported_as_truncation(tmp_path):
    source = tmp_path / "header-only.fscr"
    destination = tmp_path / "restored.bin"
    secret = key.generate()
    backend = SecretStreamBackend()
    header = backend.init_encrypt(secret)
    backend.close()
    source.write_bytes(backend.FILE_PREFIX + header)

    with pytest.raises(TruncatedFileError) as captured:
        SecretStreamBackend().decrypt_file(source, destination, secret)

    assert captured.value.stage == "read_encrypted_segment"
    assert not destination.exists()


def test_wrong_key_fails_authentication_without_publishing_output(tmp_path):
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "source.fscr"
    destination = tmp_path / "restored.bin"
    source.write_bytes(b"authenticated content")

    SecretStreamBackend().encrypt_file(source, encrypted, key.generate())

    with pytest.raises(AuthenticationError):
        SecretStreamBackend().decrypt_file(encrypted, destination, key.generate())

    assert not destination.exists()
