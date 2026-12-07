"""GNU/Linux descriptor-bound set_ownership acceptance tests."""

import errno
import os
import stat
import sys

import pytest

from fsresourcetree import (
    Directory,
    File,
    UnsupportedOperationError,
    set_ownership,
)
from fsresourcetree.providers import FilesystemProvider


pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or bool(os.environ.get("TERMUX_VERSION")),
    reason="descriptor-bound set_ownership is initially GNU/Linux-only",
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


def _has_cap_chown():
    try:
        with open("/proc/self/status", encoding="ascii") as status:
            for line in status:
                if line.startswith("CapEff:"):
                    return bool(int(line.split(":", 1)[1].strip(), 16) & 1)
    except (OSError, ValueError):
        pass
    return os.geteuid() == 0


def test_linux_provider_advertises_descriptor_bound_set_ownership(provider_and_root):
    provider, _, _ = provider_and_root
    if os.uname().machine.lower() not in {"x86_64", "amd64"}:
        pytest.skip("fchownat ABI is validated only on x86_64")
    if __import__("ctypes").sizeof(__import__("ctypes").c_void_p) != 8:
        pytest.skip("fchownat ABI is validated only for 64-bit processes")
    assert "set_ownership" in provider.capabilities.operations
    assert provider._fchownat is not None


def test_set_ownership_changes_file_group_without_cap_chown(provider_and_root):
    _, root, root_path = provider_and_root
    physical = root_path / "payload"
    physical.write_bytes(b"opaque")
    resource = File("payload", parent=root)
    resource.profile(update_cache=True)
    assert resource.physical_profile is not None

    set_ownership(resource, None, os.getgid())

    observed = physical.stat()
    assert observed.st_uid == os.getuid()
    assert observed.st_gid == os.getgid()
    assert resource.physical_profile is None


def test_set_ownership_changes_uid_when_cap_chown_is_effective(provider_and_root):
    if not _has_cap_chown():
        pytest.skip("changing owner requires effective CAP_CHOWN")
    _, root, root_path = provider_and_root
    physical = root_path / "owner"
    physical.touch()
    resource = File("owner", parent=root)
    requested_uid = 65534 if os.getuid() != 65534 else 65533

    resource.set_ownership(requested_uid, None)

    assert physical.stat().st_uid == requested_uid
    assert physical.stat().st_gid == os.getgid()


def test_set_ownership_changes_uid_and_gid_when_cap_chown_is_effective(provider_and_root):
    if not _has_cap_chown():
        pytest.skip("combined owner/group change requires effective CAP_CHOWN")
    _, root, root_path = provider_and_root
    physical = root_path / "combined"
    physical.touch()
    resource = File("combined", parent=root)
    requested_uid = 65534 if os.getuid() != 65534 else 65533
    requested_gid = 65534 if os.getgid() != 65534 else 65533

    resource.set_ownership(requested_uid, requested_gid)

    observed = physical.stat()
    assert observed.st_uid == requested_uid
    assert observed.st_gid == requested_gid


def test_resource_method_changes_directory_group(provider_and_root):
    _, root, root_path = provider_and_root
    physical = root_path / "folder"
    physical.mkdir()
    resource = Directory("folder", parent=root)

    resource.set_ownership(None, os.getgid())

    observed = physical.stat()
    assert stat.S_ISDIR(observed.st_mode)
    assert observed.st_gid == os.getgid()


def test_set_ownership_rejects_symlink_without_touching_target(provider_and_root):
    provider, root, root_path = provider_and_root
    target = root_path / "target"
    target.touch()
    before = target.stat()
    (root_path / "link").symlink_to(target)
    resource = File("link", parent=root)

    with pytest.raises(ValueError, match="symbolic links"):
        set_ownership(resource, None, os.getgid(), provider=provider)

    after = target.stat()
    assert (after.st_uid, after.st_gid) == (before.st_uid, before.st_gid)


@pytest.mark.parametrize("uid,gid", [(None, None), (-1, None), (None, -1), (4294967295, None)])
def test_set_ownership_rejects_invalid_numeric_ids(provider_and_root, uid, gid):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    expected = ValueError
    with pytest.raises(expected):
        set_ownership(resource, uid, gid, provider=provider)


@pytest.mark.parametrize("uid,gid", [(True, None), (None, False), ("1000", None), (None, 1000.0)])
def test_set_ownership_rejects_non_integer_ids(provider_and_root, uid, gid):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    with pytest.raises(TypeError):
        set_ownership(resource, uid, gid, provider=provider)


def test_set_ownership_rejects_missing_and_wrong_type_resources(provider_and_root):
    provider, root, root_path = provider_and_root
    directory = root_path / "directory"
    directory.mkdir()
    modeled_file = File("directory", parent=root)
    with pytest.raises(IsADirectoryError):
        set_ownership(modeled_file, None, os.getgid(), provider=provider)

    missing = File("missing", parent=root)
    with pytest.raises(FileNotFoundError):
        set_ownership(missing, None, os.getgid(), provider=provider)


def test_final_name_replacement_does_not_redirect_ownership_mutation(
    provider_and_root, monkeypatch
):
    if not _has_cap_chown():
        pytest.skip("final-name ownership race test requires effective CAP_CHOWN")
    provider, root, root_path = provider_and_root
    target = root_path / "payload"
    detached = root_path / "detached"
    target.write_bytes(b"original")
    resource = File("payload", parent=root)
    original_invoke = provider._invoke_fchownat
    requested_uid = 65534 if os.getuid() != 65534 else 65533

    def replace_then_mutate(descriptor, uid, gid):
        target.rename(detached)
        target.write_bytes(b"replacement")
        original_invoke(descriptor, uid, gid)

    monkeypatch.setattr(provider, "_invoke_fchownat", replace_then_mutate)
    set_ownership(resource, requested_uid, None)

    assert detached.stat().st_uid == requested_uid
    assert target.stat().st_uid != requested_uid


def test_native_failure_invalidates_profile_and_keeps_permission_error(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    resource.profile(update_cache=True)

    def denied(descriptor, uid, gid):
        raise OSError(errno.EPERM, os.strerror(errno.EPERM))

    monkeypatch.setattr(provider, "_invoke_fchownat", denied)
    with pytest.raises(PermissionError):
        resource.set_ownership(None, os.getgid())
    assert resource.physical_profile is None
    assert "set_ownership" in provider.capabilities.operations


def test_unsupported_mount_is_cached_only_for_that_mount(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    (root_path / "first").touch()
    (root_path / "second").touch()
    first = File("first", parent=root)
    second = File("second", parent=root)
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
    calls = []

    def reject_first(descriptor, uid, gid):
        calls.append(descriptor)
        if len(calls) == 1:
            raise OSError(errno.EOPNOTSUPP, os.strerror(errno.EOPNOTSUPP))

    monkeypatch.setattr(provider, "_invoke_fchownat", reject_first)
    with pytest.raises(UnsupportedOperationError, match="mount 101"):
        first.set_ownership(None, os.getgid())
    assert "set_ownership" in provider.capabilities.operations
    second.set_ownership(None, os.getgid())
    with pytest.raises(UnsupportedOperationError, match="mount 101"):
        first.set_ownership(None, os.getgid())
    assert len(calls) == 2


def test_enosys_disables_capability_and_invalidates_profile(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    resource.profile(update_cache=True)

    def unavailable(descriptor, uid, gid):
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))

    monkeypatch.setattr(provider, "_invoke_fchownat", unavailable)
    with pytest.raises(UnsupportedOperationError, match="runtime"):
        resource.set_ownership(None, os.getgid())

    assert resource.physical_profile is None
    assert "set_ownership" not in provider.capabilities.operations


def test_termux_runtime_never_advertises_set_ownership(tmp_path, monkeypatch):
    monkeypatch.setenv("TERMUX_VERSION", "test")
    root_path = tmp_path / "sandbox"
    root_path.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    try:
        assert "set_ownership" not in provider.capabilities.operations
        with pytest.raises(UnsupportedOperationError):
            root.set_ownership(None, os.getgid())
    finally:
        provider.close()
