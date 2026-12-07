from datetime import datetime, timezone
import ctypes
import errno
import os
import stat
import sys

import pytest

from fsresourcetree import Directory, File, UnsupportedOperationError, set_permissions
from fsresourcetree.providers import FilesystemProvider


pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or bool(os.environ.get("TERMUX_VERSION")),
    reason="descriptor-bound set_permissions is initially GNU/Linux-only",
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


def test_linux_provider_advertises_fchmodat2_on_validated_x86_64_runtime(provider_and_root):
    provider, _, _ = provider_and_root
    if os.uname().machine.lower() not in {"x86_64", "amd64"}:
        pytest.skip("fchmodat2 syscall number has not been validated for this architecture")
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("fchmodat2 syscall ABI is validated only for 64-bit processes")
    assert "set_permissions" in provider.capabilities.operations
    assert provider._fchmodat2 is not None


def test_provider_rejects_fchmodat2_on_a_32_bit_process_abi(
    provider_and_root, monkeypatch
):
    provider, _, _ = provider_and_root
    import fsresourcetree.providers.local as local_provider

    native_sizeof = ctypes.sizeof

    def simulated_sizeof(ctype):
        if ctype is ctypes.c_void_p:
            return 4
        return native_sizeof(ctype)

    monkeypatch.setattr(local_provider.ctypes, "sizeof", simulated_sizeof)

    assert not provider._supports_set_permissions
    assert "set_permissions" not in provider.capabilities.operations


def test_set_permissions_changes_file_mode_without_opening_contents(provider_and_root):
    provider, root, root_path = provider_and_root
    physical = root_path / "private.bin"
    physical.write_bytes(b"opaque")
    resource = File("private.bin", parent=root)
    resource.profile(update_cache=True)
    assert resource.physical_profile is not None

    set_permissions(resource, 0)

    assert stat.S_IMODE(physical.stat().st_mode) == 0
    assert resource.physical_profile is None
    set_permissions(resource, 0o640)
    assert stat.S_IMODE(physical.stat().st_mode) == 0o640


def test_resource_method_changes_directory_mode(provider_and_root):
    provider, root, root_path = provider_and_root
    physical = root_path / "folder"
    physical.mkdir()
    resource = Directory("folder", parent=root)

    resource.set_permissions(0o750)

    assert stat.S_IMODE(physical.stat().st_mode) == 0o750


def test_set_permissions_rejects_symlink_without_touching_target(provider_and_root):
    provider, root, root_path = provider_and_root
    target = root_path / "target"
    target.touch()
    before = stat.S_IMODE(target.stat().st_mode)
    (root_path / "link").symlink_to(target)
    resource = File("link", parent=root)

    with pytest.raises(ValueError, match="symbolic links"):
        set_permissions(resource, 0o600, provider=provider)

    assert stat.S_IMODE(target.stat().st_mode) == before


@pytest.mark.parametrize("mode", [True, False, 0o1000, 0o2000, 0o4000, 0o10000, -1, 0o100000])
def test_set_permissions_rejects_non_rwx_or_invalid_modes(provider_and_root, mode):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)

    error = TypeError if isinstance(mode, bool) else ValueError
    with pytest.raises(error):
        set_permissions(resource, mode, provider=provider)


@pytest.mark.parametrize("mode", [None, "755", 7.5])
def test_set_permissions_requires_integer_mode(provider_and_root, mode):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)

    with pytest.raises(TypeError, match="integer"):
        set_permissions(resource, mode, provider=provider)


def test_final_name_replacement_does_not_redirect_mutation(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    target = root_path / "payload"
    moved_original = root_path / "opened-original"
    target.touch()
    target.chmod(0o644)
    resource = File("payload", parent=root)
    original_invoke = provider._invoke_fchmodat2

    def replace_name_then_mutate(descriptor, mode):
        target.rename(moved_original)
        target.touch()
        target.chmod(0o604)
        original_invoke(descriptor, mode)

    monkeypatch.setattr(provider, "_invoke_fchmodat2", replace_name_then_mutate)
    set_permissions(resource, 0o600)

    assert stat.S_IMODE(moved_original.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.stat().st_mode) == 0o604


def test_unsupported_mount_does_not_disable_other_mounts(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    (root_path / "first").touch()
    (root_path / "second").touch()
    first = File("first", parent=root)
    second = File("second", parent=root)
    first.profile(update_cache=True)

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

    def reject_first_mount_then_succeed(descriptor, mode):
        native_calls.append(descriptor)
        if len(native_calls) == 1:
            raise OSError(errno.EOPNOTSUPP, os.strerror(errno.EOPNOTSUPP))

    monkeypatch.setattr(provider, "_invoke_fchmodat2", reject_first_mount_then_succeed)

    with pytest.raises(UnsupportedOperationError, match="mount"):
        first.set_permissions(0o600)
    assert first.physical_profile is None
    assert "set_permissions" in provider.capabilities.operations

    second.set_permissions(0o600)
    assert len(native_calls) == 2
    with pytest.raises(UnsupportedOperationError, match="mount"):
        first.set_permissions(0o600)
    assert len(native_calls) == 2


def test_einval_is_not_cached_as_mount_wide_rejection(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    monkeypatch.setattr(provider, "_filesystem_mount_id", lambda descriptor: 101)
    native_calls = []

    def reject_once(descriptor, mode):
        native_calls.append(descriptor)
        if len(native_calls) == 1:
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))

    monkeypatch.setattr(provider, "_invoke_fchmodat2", reject_once)
    with pytest.raises(UnsupportedOperationError, match="support remains undetermined"):
        resource.set_permissions(0o600)

    resource.set_permissions(0o600)
    assert len(native_calls) == 2
    assert "set_permissions" in provider.capabilities.operations


def test_enosys_disables_capability_and_invalidates_cache(provider_and_root, monkeypatch):
    provider, root, root_path = provider_and_root
    (root_path / "payload").touch()
    resource = File("payload", parent=root)
    resource.profile(update_cache=True)

    def unavailable(descriptor, mode):
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))

    monkeypatch.setattr(provider, "_invoke_fchmodat2", unavailable)
    with pytest.raises(UnsupportedOperationError, match="runtime"):
        resource.set_permissions(0o600)

    assert resource.physical_profile is None
    assert "set_permissions" not in provider.capabilities.operations


def test_termux_runtime_never_advertises_set_permissions(tmp_path, monkeypatch):
    monkeypatch.setenv("TERMUX_VERSION", "test")
    root_path = tmp_path / "sandbox"
    root_path.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    try:
        assert "set_permissions" not in provider.capabilities.operations
        with pytest.raises(UnsupportedOperationError):
            root.set_permissions(0o700)
    finally:
        provider.close()
