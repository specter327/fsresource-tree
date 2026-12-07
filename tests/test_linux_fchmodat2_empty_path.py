"""Linux-only native spike for descriptor-bound POSIX mode mutation.

This module deliberately does not import fsresourcetree or modify production
providers. It tests the kernel primitive in isolation using libc.syscall and
an explicitly allow-listed syscall ABI.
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
    sys.platform != "linux",
    reason="fchmodat2 spike is GNU/Linux-only; Android/Termux is excluded",
)

_AT_EMPTY_PATH = 0x1000
_O_PATH = getattr(os, "O_PATH", 0o10000000)

# Linux syscall assignment exercised by the current Ubuntu CI matrix.
# Add another architecture only after it has its own native CI execution.
_SYSCALL_NUMBERS = {
    "x86_64": 452,
}


def _native_fchmodat2():
    machine = platform.machine().lower()
    syscall_number = _SYSCALL_NUMBERS.get(machine)
    if syscall_number is None:
        pytest.skip(f"fchmodat2 syscall ABI is not validated for {machine!r}")

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        syscall = libc.syscall
    except (OSError, AttributeError):
        pytest.skip("libc does not expose syscall(2)")

    syscall.restype = ctypes.c_long
    # syscall() is variadic. Passing each argument with an explicit ctypes
    # type avoids Python's default integer conversion at the FFI boundary.
    return syscall, syscall_number


def _invoke_fchmodat2(fd: int, mode: int) -> None:
    syscall, syscall_number = _native_fchmodat2()
    ctypes.set_errno(0)
    result = syscall(
        ctypes.c_long(syscall_number),
        ctypes.c_int(fd),
        ctypes.c_char_p(b""),
        ctypes.c_uint(mode),
        ctypes.c_uint(_AT_EMPTY_PATH),
    )
    if result == 0:
        return

    error = ctypes.get_errno()
    if error in {errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP, errno.ENOTSUP}:
        pytest.skip(
            "runtime does not support fchmodat2(AT_EMPTY_PATH): "
            f"errno={error} ({os.strerror(error)})"
        )
    raise OSError(error, os.strerror(error))


def _open_path(path, *, directory: bool = False) -> int:
    flags = _O_PATH | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    if directory:
        flags |= os.O_DIRECTORY
    try:
        return os.open(path, flags)
    except OSError as error:
        if error.errno in {errno.EINVAL, errno.EOPNOTSUPP, errno.ENOSYS}:
            pytest.skip(f"runtime does not support O_PATH: {error}")
        raise


def _assert_mode(path, expected: int) -> None:
    observed = os.stat(path, follow_symlinks=False)
    assert stat.S_IMODE(observed.st_mode) == expected


@pytest.mark.parametrize("entry_type", ["file", "directory"])
def test_fchmodat2_at_empty_path_changes_mode_of_opened_object(
    tmp_path, entry_type
):
    target = tmp_path / ("payload.bin" if entry_type == "file" else "directory")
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

        requested_mode = 0o640 if entry_type == "file" else 0o750
        _invoke_fchmodat2(descriptor, requested_mode)

        after = os.fstat(descriptor)
        assert stat.S_IMODE(after.st_mode) == requested_mode
        _assert_mode(target, requested_mode)
    finally:
        os.close(descriptor)


def test_fchmodat2_does_not_require_read_access_to_file_contents(tmp_path):
    target = tmp_path / "unreadable.bin"
    target.write_bytes(b"opaque")
    target.chmod(0)

    descriptor = _open_path(target)
    try:
        assert stat.S_ISREG(os.fstat(descriptor).st_mode)
        if os.geteuid() != 0:
            with pytest.raises(PermissionError):
                os.open(target, os.O_RDONLY)

        _invoke_fchmodat2(descriptor, 0o600)
        assert stat.S_IMODE(os.fstat(descriptor).st_mode) == 0o600
        _assert_mode(target, 0o600)
    finally:
        os.close(descriptor)
        target.chmod(0o600)


def test_nofollow_descriptor_identifies_symlink_for_pre_mutation_rejection(
    tmp_path,
):
    target = tmp_path / "target.bin"
    target.write_bytes(b"protected")
    link = tmp_path / "link.bin"
    link.symlink_to(target)

    descriptor = _open_path(link)
    try:
        opened = os.fstat(descriptor)
        assert stat.S_ISLNK(opened.st_mode)

        # Production code must reject this descriptor before calling the
        # native mutation. This test intentionally does not chmod the link.
        target_before = os.stat(target)
        assert (opened.st_dev, opened.st_ino) != (
            target_before.st_dev,
            target_before.st_ino,
        )
    finally:
        os.close(descriptor)


def test_final_name_replacement_does_not_redirect_descriptor_mutation(
    tmp_path,
):
    original_name = tmp_path / "entry.bin"
    detached_name = tmp_path / "detached.bin"
    original_name.write_bytes(b"original")

    descriptor = _open_path(original_name)
    try:
        opened_identity = os.fstat(descriptor)
        os.rename(original_name, detached_name)
        original_name.write_bytes(b"replacement")
        replacement_before = os.stat(original_name)

        _invoke_fchmodat2(descriptor, 0o640)

        detached = os.stat(detached_name)
        replacement_after = os.stat(original_name)
        assert (detached.st_dev, detached.st_ino) == (
            opened_identity.st_dev,
            opened_identity.st_ino,
        )
        assert stat.S_IMODE(detached.st_mode) == 0o640
        assert (replacement_after.st_dev, replacement_after.st_ino) != (
            opened_identity.st_dev,
            opened_identity.st_ino,
        )
        assert stat.S_IMODE(replacement_after.st_mode) == stat.S_IMODE(
            replacement_before.st_mode
        )
    finally:
        os.close(descriptor)


def test_fchmodat2_runtime_diagnostic(tmp_path):
    """Print ABI/runtime facts and prove the primitive can be invoked."""
    syscall, syscall_number = _native_fchmodat2()
    libc = ctypes.CDLL(None)
    target = tmp_path / "diagnostic.bin"
    target.write_bytes(b"diagnostic")
    descriptor = _open_path(target)
    try:
        _invoke_fchmodat2(descriptor, 0o604)
        assert stat.S_IMODE(os.fstat(descriptor).st_mode) == 0o604

        print(f"machine: {platform.machine()}")
        print(f"kernel: {platform.release()}")
        print(f"libc: {platform.libc_ver()}")
        print(f"syscall_number: {syscall_number}")
        print(f"syscall_symbol: {getattr(syscall, '__name__', 'syscall')}")
        print(f"libc_name: {getattr(libc, '_name', 'process libc')}")
    finally:
        os.close(descriptor)
