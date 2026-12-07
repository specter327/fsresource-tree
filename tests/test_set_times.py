from datetime import datetime, timedelta, timezone
import errno
import os
import sys

import pytest

from fsresourcetree import Directory, File, UnsupportedOperationError, set_times
from fsresourcetree.providers import FilesystemProvider


pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or bool(os.environ.get("TERMUX_VERSION")),
    reason="descriptor-bound set_times is initially GNU/Linux-only",
)


@pytest.fixture
def provider_and_root(tmp_path):
    root_path = tmp_path / "sandbox"
    root_path.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    try:
        yield provider, root, root_path
    finally:
        provider.close()


def _ns(value):
    normalized = value.astimezone(timezone.utc)
    delta = normalized - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1_000


def _times():
    access = datetime(2024, 2, 3, 4, 5, 6, 123456, tzinfo=timezone(timedelta(hours=2)))
    modified = datetime(2025, 6, 7, 8, 9, 10, 654321, tzinfo=timezone.utc)
    return access, modified


def test_linux_provider_advertises_descriptor_bound_set_times(provider_and_root):
    provider, _, _ = provider_and_root
    assert "set_times" in provider.capabilities.operations
    assert provider._utimensat is not None


def test_set_times_updates_file_without_read_permission_and_invalidates_cache(
    provider_and_root,
):
    provider, root, root_path = provider_and_root
    physical = root_path / "private.bin"
    physical.touch()
    resource = File("private.bin", parent=root)
    resource.profile(update_cache=True)
    assert resource.physical_profile is not None
    physical.chmod(0)

    access, modified = _times()
    set_times(resource, access, modified, provider=provider)

    observed = physical.stat()
    expected_access = _ns(access)
    expected_modified = _ns(modified)
    assert observed.st_atime_ns == expected_access
    assert observed.st_mtime_ns == expected_modified
    assert resource.physical_profile is None
    physical.chmod(0o600)


def test_resource_method_sets_directory_timestamps(provider_and_root):
    provider, root, root_path = provider_and_root
    physical = root_path / "folder"
    physical.mkdir()
    resource = Directory("folder", parent=root)
    access, modified = _times()

    resource.set_times(access, modified)

    observed = physical.stat()
    expected_access = _ns(access)
    expected_modified = _ns(modified)
    assert observed.st_atime_ns == expected_access
    assert observed.st_mtime_ns == expected_modified


def test_set_times_rejects_symlink_without_touching_target(provider_and_root):
    provider, root, root_path = provider_and_root
    target = root_path / "target"
    target.touch()
    before = target.stat().st_mtime_ns
    (root_path / "link").symlink_to(target)
    resource = File("link", parent=root)
    access, modified = _times()

    with pytest.raises(ValueError, match="symbolic links"):
        set_times(resource, access, modified, provider=provider)

    assert target.stat().st_mtime_ns == before


def test_final_name_replacement_does_not_redirect_mutation(
    provider_and_root, monkeypatch,
):
    provider, root, root_path = provider_and_root
    target = root_path / "payload"
    moved_original = root_path / "opened-original"
    target.touch()
    replacement_mtime = target.stat().st_mtime_ns + 2_000_000_000
    resource = File("payload", parent=root)
    access, modified = _times()
    original_invoke = provider._invoke_utimensat

    def replace_name_then_mutate(descriptor, times):
        target.rename(moved_original)
        target.touch()
        os.utime(target, ns=(replacement_mtime, replacement_mtime))
        original_invoke(descriptor, times)

    monkeypatch.setattr(provider, "_invoke_utimensat", replace_name_then_mutate)
    set_times(resource, access, modified, provider=provider)

    expected_modified = _ns(modified)
    assert moved_original.stat().st_mtime_ns == expected_modified
    assert target.stat().st_mtime_ns == replacement_mtime


@pytest.mark.parametrize(
    ("access", "modified", "error", "message"),
    [
        (None, datetime.now(timezone.utc), TypeError, "access_time"),
        (datetime.now(timezone.utc), None, TypeError, "modification_time"),
        (datetime(2024, 1, 1), datetime.now(timezone.utc), ValueError, "timezone-aware"),
        (datetime.now(timezone.utc), datetime(2024, 1, 1), ValueError, "timezone-aware"),
    ],
)
def test_set_times_rejects_invalid_timestamp_values(
    provider_and_root, access, modified, error, message,
):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)

    with pytest.raises(error, match=message):
        set_times(resource, access, modified, provider=provider)


@pytest.mark.parametrize(
    "error_number",
    sorted({
        errno.EINVAL,
        getattr(errno, "EOPNOTSUPP", errno.EINVAL),
        getattr(errno, "ENOTSUP", errno.EINVAL),
    }),
)
def test_unsupported_mount_does_not_disable_other_mounts(
    provider_and_root, monkeypatch,
):
    provider, root, root_path = provider_and_root
    (root_path / "first").touch()
    (root_path / "second").touch()
    first = File("first", parent=root)
    second = File("second", parent=root)
    first.profile(update_cache=True)
    access, modified = _times()

    mount_by_inode = {
        os.stat(root_path).st_ino: 99,
        os.stat(root_path / "first").st_ino: 101,
        os.stat(root_path / "second").st_ino: 202,
    }
    monkeypatch.setattr(
        provider,
        "_filesystem_mount_id",
        lambda descriptor: mount_by_inode[os.fstat(descriptor).st_ino],
    )
    native_calls = []

    def reject_first_mount_then_succeed(descriptor, times):
        native_calls.append(descriptor)
        if len(native_calls) == 1:
            raise OSError(errno.EOPNOTSUPP, os.strerror(errno.EOPNOTSUPP))

    monkeypatch.setattr(provider, "_invoke_utimensat", reject_first_mount_then_succeed)

    with pytest.raises(UnsupportedOperationError, match="mount"):
        first.set_times(access, modified)
    assert first.physical_profile is None
    assert "set_times" in provider.capabilities.operations

    # A different mount remains eligible after the first mount rejects the
    # native operation.
    second.set_times(access, modified)
    assert len(native_calls) == 2
    assert "set_times" in provider.capabilities.operations

    # The negative result is remembered only for the original mount.
    with pytest.raises(UnsupportedOperationError, match="mount"):
        first.set_times(access, modified)
    assert len(native_calls) == 2



def test_einval_is_not_cached_as_a_mount_wide_rejection(
    provider_and_root, monkeypatch,
):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    access, modified = _times()
    monkeypatch.setattr(provider, "_filesystem_mount_id", lambda descriptor: 101)
    native_calls = []

    def reject_once(descriptor, times):
        native_calls.append(descriptor)
        if len(native_calls) == 1:
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))

    monkeypatch.setattr(provider, "_invoke_utimensat", reject_once)
    with pytest.raises(UnsupportedOperationError, match="support remains undetermined"):
        resource.set_times(access, modified)

    # EINVAL may be entry-specific or ABI-related; it is not safe to cache as
    # a mount-wide negative result.
    resource.set_times(access, modified)
    assert len(native_calls) == 2
    assert "set_times" in provider.capabilities.operations


def test_missing_native_syscall_disables_capability_and_invalidates_cache(
    provider_and_root, monkeypatch,
):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    resource.profile(update_cache=True)
    access, modified = _times()

    def unavailable(descriptor, times):
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))

    monkeypatch.setattr(provider, "_invoke_utimensat", unavailable)
    with pytest.raises(UnsupportedOperationError, match="runtime"):
        resource.set_times(access, modified)

    assert resource.physical_profile is None
    assert "set_times" not in provider.capabilities.operations


def test_termux_runtime_never_advertises_linux_set_times(tmp_path, monkeypatch):
    monkeypatch.setenv("TERMUX_VERSION", "test")
    root_path = tmp_path / "sandbox"
    root_path.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    try:
        assert "set_times" not in provider.capabilities.operations
        with pytest.raises(UnsupportedOperationError):
            root.set_times(*_times())
    finally:
        provider.close()
