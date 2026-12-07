""""Linux-only spike tests for descriptor-bound timestamp mutation.

These tests validate the native primitive proposed by
docs/design/set-times-operation.md. They do not add a public API or change
FilesystemProvider behavior.
"""

from __future__ import annotations

import ctypes
import errno
import os
import stat
import sys

import pytest


pytestmark = pytest.mark.skipif(
    sys.platform not in {"linux", "android"},
    reason="requires Linux kernel O_PATH descriptors",
)

# Some Android/Bionic Python builds do not export O_PATH in os even though
# the Linux kernel flag may be accepted by openat(2).
_O_PATH = getattr(os, "O_PATH", 0o10000000)
_AT_EMPTY_PATH = 0x1000


class _Timespec(ctypes.Structure):
    _fields_ = [
        ("tv_sec", ctypes.c_long),
        ("tv_nsec", ctypes.c_long),
    ]


def _open_path(path, flags: int, *, dir_fd: int | None = None) -> int:
    try:
        return os.open(path, flags, dir_fd=dir_fd)
    except OSError as error:
        if error.errno in {errno.EINVAL, errno.EOPNOTSUPP, errno.ENOSYS}:
            pytest.skip(f"kernel/filesystem does not support O_PATH: {error}")
        raise


def _native_utimensat():
    if ctypes.sizeof(ctypes.c_long) != 8:
        pytest.skip("spike currently validates the 64-bit Linux time_t ABI only")
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        function = libc.utimensat
    except (OSError, AttributeError):
        pytest.skip("libc does not expose utimensat")

    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.POINTER(_Timespec),
        ctypes.c_int,
    ]
    function.restype = ctypes.c_int
    return function


def _timespec(timestamp_ns: int) -> _Timespec:
    seconds, nanoseconds = divmod(timestamp_ns, 1_000_000_000)
    return _Timespec(seconds, nanoseconds)


def _set_times_on_descriptor(fd: int, atime_ns: int, mtime_ns: int) -> None:
    function = _native_utimensat()
    times = (_Timespec * 2)(
        _timespec(atime_ns),
        _timespec(mtime_ns),
    )
    result = function(fd, b"", times, _AT_EMPTY_PATH)
    if result == 0:
        return

    error = ctypes.get_errno()
    if error in {errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP}:
        pytest.skip(
            "kernel/filesystem does not support utimensat(AT_EMPTY_PATH): "
            f"{os.strerror(error)}"
        )
    raise OSError(error, os.strerror(error))


def _open_path_at(parent_fd: int, name: str) -> int:
    return _open_path(
        name,
        _O_PATH | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
        dir_fd=parent_fd,
    )


def _assert_times(path, atime_ns: int, mtime_ns: int) -> None:
    observed = os.stat(path, follow_symlinks=False)
    assert observed.st_atime_ns == atime_ns
    assert observed.st_mtime_ns == mtime_ns


@pytest.mark.parametrize("entry_type", ["root", "directory", "file"])
def test_utimensat_at_empty_path_updates_the_opened_object(tmp_path, entry_type):
    root = tmp_path / "root"
    root.mkdir()
    nested = root / "nested"
    nested.mkdir()
    item = nested / "payload.bin"
    item.write_bytes(b"opaque")

    root_fd = _open_path(
        root,
        _O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW,
    )
    parent_fd = directory_fd = target_fd = None
    try:
        if entry_type == "root":
            target_fd = os.dup(root_fd)
            target_path = root
        elif entry_type == "directory":
            target_fd = _open_path_at(root_fd, "nested")
            target_path = nested
        else:
            parent_fd = _open_path_at(root_fd, "nested")
            directory_fd = os.dup(parent_fd)
            target_fd = _open_path_at(directory_fd, "payload.bin")
            target_path = item

        opened = os.fstat(target_fd)
        assert not stat.S_ISLNK(opened.st_mode)
        assert (
            stat.S_ISDIR(opened.st_mode)
            if entry_type in {"root", "directory"}
            else stat.S_ISREG(opened.st_mode)
        )

        atime_ns = 1_700_000_000_123_456_789
        mtime_ns = 1_700_000_100_987_654_321
        _set_times_on_descriptor(target_fd, atime_ns, mtime_ns)
        _assert_times(target_path, atime_ns, mtime_ns)
    finally:
        for descriptor in (target_fd, directory_fd, parent_fd, root_fd):
            if descriptor is not None:
                os.close(descriptor)


def test_utimensat_at_empty_path_does_not_require_file_read_permission(tmp_path):
    item = tmp_path / "unreadable.bin"
    item.write_bytes(b"opaque")
    item.chmod(0)

    descriptor = _open_path(
        item,
        _O_PATH | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
    )
    try:
        assert stat.S_ISREG(os.fstat(descriptor).st_mode)
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            with pytest.raises(PermissionError):
                os.open(item, os.O_RDONLY)

        atime_ns = 1_700_000_200_123_456_789
        mtime_ns = 1_700_000_300_987_654_321
        _set_times_on_descriptor(descriptor, atime_ns, mtime_ns)
        _assert_times(item, atime_ns, mtime_ns)
    finally:
        os.close(descriptor)
        item.chmod(0o600)


def test_open_path_nofollow_exposes_symlink_for_rejection(tmp_path):
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"protected")
    link = tmp_path / "link.bin"
    link.symlink_to(outside)

    before = os.stat(outside)
    descriptor = _open_path(
        link,
        _O_PATH | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
    )
    try:
        opened = os.fstat(descriptor)
        assert stat.S_ISLNK(opened.st_mode)
        # The provider must reject this descriptor before invoking utimensat.
        assert (opened.st_dev, opened.st_ino) != (
            os.stat(outside).st_dev,
            os.stat(outside).st_ino,
        )
    finally:
        os.close(descriptor)

    after = os.stat(outside)
    assert (after.st_atime_ns, after.st_mtime_ns) == (
        before.st_atime_ns,
        before.st_mtime_ns,
    )


def test_open_descriptor_is_not_redirected_by_final_name_replacement(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    original_path = root / "entry.bin"
    detached_path = root / "detached.bin"
    original_path.write_bytes(b"original")

    root_fd = _open_path(
        root,
        _O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW,
    )
    descriptor = None
    try:
        descriptor = _open_path_at(root_fd, "entry.bin")
        opened_identity = os.fstat(descriptor)
        os.rename(original_path, detached_path)
        original_path.write_bytes(b"replacement")
        replacement_before = os.stat(original_path)

        atime_ns = 1_700_000_400_123_456_789
        mtime_ns = 1_700_000_500_987_654_321
        _set_times_on_descriptor(descriptor, atime_ns, mtime_ns)

        detached = os.stat(detached_path)
        replacement_after = os.stat(original_path)
        assert (detached.st_dev, detached.st_ino) == (
            opened_identity.st_dev,
            opened_identity.st_ino,
        )
        assert (detached.st_atime_ns, detached.st_mtime_ns) == (
            atime_ns,
            mtime_ns,
        )
        assert (replacement_after.st_dev, replacement_after.st_ino) != (
            opened_identity.st_dev,
            opened_identity.st_ino,
        )
        assert (replacement_after.st_atime_ns, replacement_after.st_mtime_ns) == (
            replacement_before.st_atime_ns,
            replacement_before.st_mtime_ns,
        )
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(root_fd)



def test_diagnose_utimensat_path_vs_regular_fd_vs_o_path(tmp_path, capsys):
    """Report which utimensat invocation form is supported on this runtime.

    Unlike the capability tests above, EINVAL is recorded rather than treated
    as a skip. Run with pytest -s to see the diagnostic matrix.
    """
    function = _native_utimensat()
    item = tmp_path / "diagnostic.bin"
    item.write_bytes(b"diagnostic")

    # Distinct, valid timestamps make it possible to verify each successful
    # invocation independently. All are owned by the test process.
    cases = [
        ("pathname", -100, os.fsencode(item), 0, 1_700_001_000_123_456_789),
    ]
    regular_fd = os.open(item, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
    path_fd = _open_path(
        item,
        _O_PATH | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
    )
    try:
        cases.extend(
            [
                ("regular_fd_empty_path", regular_fd, b"", _AT_EMPTY_PATH,
                 1_700_001_100_123_456_789),
                ("o_path_empty_path", path_fd, b"", _AT_EMPTY_PATH,
                 1_700_001_200_123_456_789),
            ]
        )

        outcomes = []
        for name, dirfd, pathname, flags, base_ns in cases:
            times = (_Timespec * 2)(
                _timespec(base_ns),
                _timespec(base_ns + 1_000_000),
            )
            ctypes.set_errno(0)
            result = function(dirfd, pathname, times, flags)
            if result == 0:
                observed = os.stat(item, follow_symlinks=False)
                expected = (base_ns, base_ns + 1_000_000)
                actual = (observed.st_atime_ns, observed.st_mtime_ns)
                outcome = f"success (timestamps_match={actual == expected})"
            else:
                error = ctypes.get_errno()
                outcome = f"errno={error} ({os.strerror(error)})"
            outcomes.append((name, outcome))

        print("utimensat diagnostic:")
        for name, outcome in outcomes:
            print(f"  {name}: {outcome}")

        assert len(outcomes) == 3
    finally:
        os.close(path_fd)
        os.close(regular_fd)
