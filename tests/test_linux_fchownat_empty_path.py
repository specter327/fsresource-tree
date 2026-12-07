"""Linux-only native spike for descriptor-bound POSIX ownership mutation.

This module deliberately does not import fsresourcetree or modify production
providers. It exercises libc fchownat with AT_EMPTY_PATH against O_PATH
descriptors and records privilege-dependent skips explicitly.
"""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import stat
import sys

import pytest


pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or bool(os.environ.get("TERMUX_VERSION")),
    reason="fchownat(AT_EMPTY_PATH) spike is GNU/Linux-only; Android/Termux excluded",
)

_AT_EMPTY_PATH = 0x1000
_AT_SYMLINK_NOFOLLOW = 0x100
_O_PATH = getattr(os, "O_PATH", 0o10000000)
_UID_GID_MAX = (1 << 32) - 2
_NATIVE_UNCHANGED = (1 << 32) - 1


def _native_fchownat():
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        function = libc.fchownat
    except (OSError, AttributeError):
        pytest.skip("libc does not expose fchownat(2)")

    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_int,
    ]
    function.restype = ctypes.c_int
    return function, libc


def _open_path(path, *, directory: bool = False) -> int:
    flags = _O_PATH | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    if directory:
        flags |= os.O_DIRECTORY
    try:
        return os.open(path, flags)
    except OSError as error:
        if error.errno in {errno.EINVAL, errno.EOPNOTSUPP, errno.ENOSYS}:
            pytest.skip(f"runtime does not support required O_PATH flags: {error}")
        raise


def _invoke_fchownat(fd: int, uid: int | None, gid: int | None) -> None:
    function, _ = _native_fchownat()
    native_uid = _NATIVE_UNCHANGED if uid is None else uid
    native_gid = _NATIVE_UNCHANGED if gid is None else gid
    ctypes.set_errno(0)
    result = function(
        ctypes.c_int(fd),
        ctypes.c_char_p(b""),
        ctypes.c_uint(native_uid),
        ctypes.c_uint(native_gid),
        ctypes.c_int(_AT_EMPTY_PATH | _AT_SYMLINK_NOFOLLOW),
    )
    if result == 0:
        return
    error = ctypes.get_errno()
    raise OSError(error, os.strerror(error))


def _has_cap_chown() -> bool:
    """Read the effective capability bit without requiring external tools."""
    try:
        with open("/proc/self/status", "r", encoding="ascii") as status_file:
            for line in status_file:
                if line.startswith("CapEff:"):
                    effective = int(line.split(":", 1)[1].strip(), 16)
                    return bool(effective & (1 << 0))  # CAP_CHOWN
    except (OSError, ValueError):
        pass
    return os.geteuid() == 0


def _assert_identity(path, uid: int, gid: int) -> None:
    observed = os.stat(path, follow_symlinks=False)
    assert observed.st_uid == uid
    assert observed.st_gid == gid


@pytest.mark.parametrize("entry_type", ["file", "directory"])
def test_fchownat_at_empty_path_accepts_opened_file_and_directory(
    tmp_path, entry_type
):
    target = tmp_path / ("entry.bin" if entry_type == "file" else "directory")
    if entry_type == "file":
        target.write_bytes(b"opaque")
    else:
        target.mkdir()

    descriptor = _open_path(target, directory=entry_type == "directory")
    try:
        before = os.fstat(descriptor)
        assert (
            stat.S_ISREG(before.st_mode)
            if entry_type == "file"
            else stat.S_ISDIR(before.st_mode)
        )
        _invoke_fchownat(descriptor, None, os.getgid())
        after = os.fstat(descriptor)
        assert (after.st_dev, after.st_ino) == (before.st_dev, before.st_ino)
        assert after.st_uid == before.st_uid
        assert after.st_gid == os.getgid()
        _assert_identity(target, before.st_uid, os.getgid())
    finally:
        os.close(descriptor)


def test_fchownat_changes_uid_when_cap_chown_is_effective(tmp_path):
    if not _has_cap_chown():
        pytest.skip("changing file owner requires effective CAP_CHOWN")

    target = tmp_path / "owner.bin"
    target.write_bytes(b"opaque")
    requested_uid = 65534 if os.getuid() != 65534 else 65533
    descriptor = _open_path(target)
    try:
        _invoke_fchownat(descriptor, requested_uid, None)
        observed = os.fstat(descriptor)
        assert observed.st_uid == requested_uid
        assert observed.st_gid == os.getgid()
        _assert_identity(target, requested_uid, os.getgid())
    finally:
        os.close(descriptor)


def test_fchownat_changes_uid_and_gid_when_cap_chown_is_effective(tmp_path):
    if not _has_cap_chown():
        pytest.skip("combined UID/GID mutation requires effective CAP_CHOWN")

    target = tmp_path / "combined.bin"
    target.write_bytes(b"opaque")
    requested_uid = 65534 if os.getuid() != 65534 else 65533
    requested_gid = 65534 if os.getgid() != 65534 else 65533
    descriptor = _open_path(target)
    try:
        _invoke_fchownat(descriptor, requested_uid, requested_gid)
        observed = os.fstat(descriptor)
        assert observed.st_uid == requested_uid
        assert observed.st_gid == requested_gid
        _assert_identity(target, requested_uid, requested_gid)
    finally:
        os.close(descriptor)


def test_nofollow_descriptor_identifies_symlink_before_mutation(tmp_path):
    target = tmp_path / "target.bin"
    target.write_bytes(b"protected")
    link = tmp_path / "link.bin"
    link.symlink_to(target)
    descriptor = _open_path(link)
    try:
        opened = os.fstat(descriptor)
        assert stat.S_ISLNK(opened.st_mode)
        target_before = os.stat(target, follow_symlinks=False)
        assert (opened.st_dev, opened.st_ino) != (
            target_before.st_dev,
            target_before.st_ino,
        )
    finally:
        os.close(descriptor)


def test_final_name_replacement_does_not_redirect_ownership_mutation(tmp_path):
    if not _has_cap_chown():
        pytest.skip("race test needs an observable UID change via CAP_CHOWN")

    original_name = tmp_path / "entry.bin"
    detached_name = tmp_path / "detached.bin"
    original_name.write_bytes(b"original")
    requested_uid = 65534 if os.getuid() != 65534 else 65533
    descriptor = _open_path(original_name)
    try:
        opened_identity = os.fstat(descriptor)
        os.rename(original_name, detached_name)
        original_name.write_bytes(b"replacement")
        replacement_before = os.stat(original_name)
        _invoke_fchownat(descriptor, requested_uid, None)
        detached = os.stat(detached_name)
        replacement_after = os.stat(original_name)
        assert (detached.st_dev, detached.st_ino) == (
            opened_identity.st_dev,
            opened_identity.st_ino,
        )
        assert detached.st_uid == requested_uid
        assert (replacement_after.st_dev, replacement_after.st_ino) != (
            opened_identity.st_dev,
            opened_identity.st_ino,
        )
        assert replacement_after.st_uid == replacement_before.st_uid
    finally:
        os.close(descriptor)


def test_fchownat_runtime_diagnostic(tmp_path):
    function, libc = _native_fchownat()
    target = tmp_path / "diagnostic.bin"
    target.write_bytes(b"diagnostic")
    descriptor = _open_path(target)
    try:
        before = os.fstat(descriptor)
        _invoke_fchownat(descriptor, None, os.getgid())
        after = os.fstat(descriptor)
        assert after.st_uid == before.st_uid
        assert after.st_gid == os.getgid()
        print(f"machine: {platform.machine()}")
        print(f"kernel: {platform.release()}")
        print(f"libc: {platform.libc_ver()}")
        print(f"fchownat_symbol: {getattr(function, '__name__', 'fchownat')}")
        print(f"libc_name: {getattr(libc, '_name', 'process libc')}")
        print(f"effective_CAP_CHOWN: {_has_cap_chown()}")
    finally:
        os.close(descriptor)


def test_uid_gid_validation_domain_is_representable():
    assert _UID_GID_MAX == 4294967294
    assert _NATIVE_UNCHANGED == 4294967295
