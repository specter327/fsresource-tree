from __future__ import annotations

import errno
import os

import pytest

from crypt_stream import key
from crypt_stream.exceptions import (
    CleanupError,
    InvalidKeyError,
    LockError,
    ReplaceError,
    SourceAccessError,
    VerificationError,
)
from crypt_stream.manager import Manager


def test_manager_encrypt_decrypt_in_place(tmp_path):
    target = tmp_path / "document.bin"
    original = b"manager round-trip" * 8192
    secret = key.generate()
    target.write_bytes(original)
    target.chmod(0o640)

    manager = Manager(secret)
    try:
        assert manager.file.encrypt(target) == target
        assert target.read_bytes().startswith(b"FSCR\x01")
        if os.name != "nt":
            assert target.stat().st_mode & 0o777 == 0o640
        else:
            assert target.stat().st_mode & 0o222

        assert manager.file.decrypt(target) == target
        assert target.read_bytes() == original
        if os.name != "nt":
            assert target.stat().st_mode & 0o777 == 0o640
        else:
            assert target.stat().st_mode & 0o222
    finally:
        manager.close()


def test_invalid_base64_key_is_normalized():
    with pytest.raises(InvalidKeyError):
        Manager("not valid base64!")


def test_missing_source_has_structured_context(tmp_path):
    target = tmp_path / "missing.bin"
    manager = Manager(key.generate())

    try:
        with pytest.raises(SourceAccessError) as captured:
            manager.file.encrypt(target)
    finally:
        manager.close()

    assert captured.value.operation == "encrypt"
    assert captured.value.stage == "inspect_source"
    assert captured.value.source == target


def test_lock_open_failure_is_explicit(tmp_path, monkeypatch):
    import crypt_stream.manager as manager_module

    target = tmp_path / "source.bin"
    target.write_bytes(b"payload")
    manager = Manager(key.generate())

    def fail_open(*args, **kwargs):
        raise OSError(errno.EIO, "simulated lock storage failure")

    monkeypatch.setattr(manager_module.os, "open", fail_open)

    try:
        with pytest.raises(LockError) as captured:
            manager.file.encrypt(target)
    finally:
        manager.close()

    assert captured.value.operation == "encrypt"
    assert captured.value.stage == "open_lock_file"
    assert captured.value.errno == errno.EIO


def test_original_change_during_transform_prevents_replacement(
    tmp_path,
    monkeypatch,
):
    import crypt_stream.manager as manager_module

    target = tmp_path / "source.bin"
    target.write_bytes(b"original content")
    manager = Manager(key.generate())

    class MutatingBackend:
        def encrypt_file(self, source, destination, secret):
            destination.write_bytes(b"transformed content")
            source.write_bytes(b"externally modified")

        def decrypt_file(self, source, destination, secret):
            raise AssertionError("Unexpected decrypt operation")

    monkeypatch.setattr(
        manager_module,
        "SecretStreamBackend",
        MutatingBackend,
    )

    try:
        with pytest.raises(VerificationError) as captured:
            manager.file.encrypt(target)
    finally:
        manager.close()

    assert captured.value.operation == "encrypt"
    assert captured.value.stage in {
        "verify_original_identity",
        "verify_original_stability",
        "verify_original_content",
    }
    assert target.read_bytes() == b"externally modified"


def test_replace_failure_preserves_original(tmp_path, monkeypatch):
    import crypt_stream.manager as manager_module

    target = tmp_path / "source.bin"
    original = b"keep original"
    target.write_bytes(original)
    manager = Manager(key.generate())

    def fail_replace(*args, **kwargs):
        raise OSError(errno.EIO, "simulated replace failure")

    monkeypatch.setattr(manager_module.os, "replace", fail_replace)

    try:
        with pytest.raises(ReplaceError) as captured:
            manager.file.encrypt(target)
    finally:
        manager.close()

    assert captured.value.operation == "encrypt"
    assert captured.value.stage == "replace_original"
    assert captured.value.errno == errno.EIO
    assert target.read_bytes() == original


def test_cleanup_failure_reports_that_original_was_replaced(
    tmp_path,
    monkeypatch,
):
    import crypt_stream.manager as manager_module

    target = tmp_path / "source.bin"
    original = b"cleanup diagnostics"
    target.write_bytes(original)
    manager = Manager(key.generate())

    def fail_cleanup(*args, **kwargs):
        raise OSError(errno.EIO, "simulated cleanup failure")

    monkeypatch.setattr(manager_module.shutil, "rmtree", fail_cleanup)

    try:
        with pytest.raises(CleanupError) as captured:
            manager.file.encrypt(target)
    finally:
        manager.close()

    assert captured.value.operation == "encrypt"
    assert captured.value.stage == "cleanup_transformation_directory"
    assert "original_replaced" in captured.value.partial_effects
    assert target.read_bytes() != original
    assert target.read_bytes().startswith(b"FSCR\x01")



def test_cleanup_failure_does_not_mask_primary_error(tmp_path, monkeypatch):
    import crypt_stream.manager as manager_module

    target = tmp_path / "source.bin"
    target.write_bytes(b"original content")
    manager = Manager(key.generate())

    class FailingBackend:
        def encrypt_file(self, source, destination, secret):
            destination.write_bytes(b"temporary result")
            raise VerificationError(
                "simulated verification failure",
                operation="encrypt",
                stage="verify_backend_output",
                source=source,
                destination=destination,
            )

        def decrypt_file(self, source, destination, secret):
            raise AssertionError("Unexpected decrypt operation")

    def fail_cleanup(*args, **kwargs):
        raise OSError(errno.EIO, "simulated cleanup failure")

    monkeypatch.setattr(
        manager_module,
        "SecretStreamBackend",
        FailingBackend,
    )
    monkeypatch.setattr(manager_module.shutil, "rmtree", fail_cleanup)

    try:
        with pytest.raises(VerificationError) as captured:
            manager.file.encrypt(target)
    finally:
        manager.close()

    assert str(captured.value) == "simulated verification failure"
    assert isinstance(captured.value.cleanup_error, OSError)
    assert captured.value.cleanup_error.errno == errno.EIO
    assert target.read_bytes() == b"original content"



def test_lock_release_failure_reports_completed_replacement(
    tmp_path,
    monkeypatch,
):
    import crypt_stream.manager as manager_module

    if manager_module._fcntl is None:
        pytest.skip("POSIX flock is not available")

    target = tmp_path / "source.bin"
    target.write_bytes(b"original content")
    manager = Manager(key.generate())
    original_flock = manager_module._fcntl.flock
    calls = 0

    def fail_unlock(fd, operation):
        nonlocal calls
        calls += 1
        if calls == 1:
            return original_flock(fd, operation)
        raise OSError(errno.EIO, "simulated unlock failure")

    monkeypatch.setattr(manager_module._fcntl, "flock", fail_unlock)

    try:
        with pytest.raises(LockError) as captured:
            manager.file.encrypt(target)
    finally:
        manager.close()

    assert captured.value.stage == "release_lock"
    assert "original_replaced" in captured.value.partial_effects
    assert target.read_bytes().startswith(b"FSCR\x01")
