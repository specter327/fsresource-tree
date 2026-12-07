import ctypes
import errno
import os
import stat
import sys

import pytest

from fsresourcetree import (
    Directory, File, UnsupportedOperationError, set_ownership,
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
        with open("/proc/self/status", encoding="ascii") as stream:
            for line in stream:
                if line.startswith("CapEff:"):
                    return bool(int(line.split(":", 1)[1].strip(), 16) & 1)
    except (OSError, ValueError):
        pass
    return os.geteuid() == 0


def test_provider_advertises_set_ownership_on_validated_linux_abi(provider_and_root):
    provider, _, _ = provider_and_root
    if os.uname().machine.lower() not in {"x86_64", "amd64"}:
        pytest.skip("ownership ABI is validated only for x86_64")
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("ownership ABI is validated only for 64-bit processes")
    assert "set_ownership" in provider.capabilities.operations
    assert provider._fchownat is not None


@pytest.mark.parametrize("entry_type", ["file", "directory"])
def test_set_ownership_preserves_uid_and_sets_current_group(provider_and_root, entry_type):
    provider, root, root_path = provider_and_root
    physical = root_path / ("payload" if entry_type == "file" else "folder")
    if entry_type == "file":
        physical.touch()
        resource = File(physical.name, parent=root)
    else:
        physical.mkdir()
        resource = Directory(physical.name, parent=root)
    before = physical.stat()
    resource.profile(update_cache=True)
    assert resource.physical_profile is not None

    set_ownership(resource, None, os.getgid())

    after = physical.stat()
    assert after.st_uid == before.st_uid
    assert after.st_gid == os.getgid()
    assert resource.physical_profile is None


def test_resource_method_sets_group_without_explicit_provider(provider_and_root):
    _, root, root_path = provider_and_root
    physical = root_path / "payload"
    physical.touch()
    resource = File("payload", parent=root)
    resource.set_ownership(None, os.getgid())
    assert physical.stat().st_gid == os.getgid()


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


@pytest.mark.parametrize("uid,gid", [(None, None), (True, None), (None, False), ("1000", None), (None, 2.5)])
def test_set_ownership_rejects_invalid_identity_types(provider_and_root, uid, gid):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    with pytest.raises((TypeError, ValueError)):
        set_ownership(resource, uid, gid, provider=provider)


@pytest.mark.parametrize("uid,gid", [(-1, None), (None, -1), (2**32 - 1, None), (None, 2**32 - 1), (2**32, None)])
def test_set_ownership_rejects_out_of_range_ids(provider_and_root, uid, gid):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    with pytest.raises(ValueError, match="range"):
        set_ownership(resource, uid, gid, provider=provider)


def test_uid_change_requires_cap_chown(provider_and_root):
    if not _has_cap_chown():
        pytest.skip("changing file owner requires effective CAP_CHOWN")
    provider, root, root_path = provider_and_root
    physical = root_path / "payload"
    physical.touch()
    resource = File("payload", parent=root)
    requested_uid = 65534 if os.getuid() != 65534 else 65533
    set_ownership(resource, requested_uid, None, provider=provider)
    assert physical.stat().st_uid == requested_uid
    assert physical.stat().st_gid == os.getgid()


def test_combined_uid_gid_change_requires_cap_chown(provider_and_root):
    if not _has_cap_chown():
        pytest.skip("combined UID/GID mutation requires effective CAP_CHOWN")
    provider, root, root_path = provider_and_root
    physical = root_path / "payload"
    physical.touch()
    resource = File("payload", parent=root)
    requested_uid = 65534 if os.getuid() != 65534 else 65533
    requested_gid = 65534 if os.getgid() != 65534 else 65533
    set_ownership(resource, requested_uid, requested_gid, provider=provider)
    observed = physical.stat()
    assert (observed.st_uid, observed.st_gid) == (requested_uid, requested_gid)


def test_final_name_replacement_does_not_redirect_ownership_mutation(provider_and_root, monkeypatch):
    if not _has_cap_chown():
        pytest.skip("final-name replacement test requires effective CAP_CHOWN")
    provider, root, root_path = provider_and_root
    target = root_path / "payload"
    detached = root_path / "detached"
    target.touch()
    resource = File("payload", parent=root)
    original = provider._invoke_fchownat
    requested_uid = 65534 if os.getuid() != 65534 else 65533

    def replace_then_mutate(descriptor, uid, gid):
        target.rename(detached)
        target.touch()
        original(descriptor, uid, gid)

    monkeypatch.setattr(provider, "_invoke_fchownat", replace_then_mutate)
    set_ownership(resource, requested_uid, None, provider=provider)
    assert detached.stat().st_uid == requested_uid
    assert target.stat().st_uid == os.getuid()


def test_enosys_disables_capability_and_invalidates_cache(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    resource.profile(update_cache=True)

    def unavailable(descriptor, uid, gid):
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))

    monkeypatch.setattr(provider, "_invoke_fchownat", unavailable)
    with pytest.raises(UnsupportedOperationError, match="unavailable"):
        resource.set_ownership(None, os.getgid())
    assert resource.physical_profile is None
    assert "set_ownership" not in provider.capabilities.operations


def test_einval_is_not_cached_as_unsupported(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    calls = []

    def reject_once(descriptor, uid, gid):
        calls.append((uid, gid))
        if len(calls) == 1:
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))

    monkeypatch.setattr(provider, "_invoke_fchownat", reject_once)
    with pytest.raises(UnsupportedOperationError, match="undetermined"):
        resource.set_ownership(None, os.getgid())
    resource.set_ownership(None, os.getgid())
    assert len(calls) == 2
    assert "set_ownership" in provider.capabilities.operations


def test_unsupported_mount_does_not_disable_other_mounts(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    (root_path / "first").touch()
    (root_path / "second").touch()
    first = File("first", parent=root)
    second = File("second", parent=root)
    mount_by_inode = {
        os.stat(root_path / "first").st_ino: 101,
        os.stat(root_path / "second").st_ino: 202,
    }
    monkeypatch.setattr(
        provider,
        "_filesystem_mount_id",
        lambda descriptor: mount_by_inode[os.fstat(descriptor).st_ino],
    )
    calls = []

    def reject_first_mount(descriptor, uid, gid):
        calls.append(descriptor)
        if len(calls) == 1:
            raise OSError(errno.EOPNOTSUPP, os.strerror(errno.EOPNOTSUPP))

    monkeypatch.setattr(provider, "_invoke_fchownat", reject_first_mount)
    with pytest.raises(UnsupportedOperationError, match="filesystem"):
        first.set_ownership(None, os.getgid())
    assert "set_ownership" in provider.capabilities.operations
    second.set_ownership(None, os.getgid())
    assert len(calls) == 2
    with pytest.raises(UnsupportedOperationError, match="mount 101"):
        first.set_ownership(None, os.getgid())
    assert len(calls) == 2


def test_permission_error_is_not_converted_to_unsupported(provider_and_root, monkeypatch):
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
