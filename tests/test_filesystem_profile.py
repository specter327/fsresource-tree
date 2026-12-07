import os
from datetime import timezone

import pytest

from fsresourcetree import Directory, FilesystemProfile
from fsresourcetree.exceptions import UnsupportedOperationError
from fsresourcetree.providers import FilesystemProvider, ProviderCapabilities
from fsresourcetree.providers.local import _decode_mountinfo_path, _parse_fdinfo_mount_id, _parse_mountinfo


def test_posix_directory_filesystem_profile_maps_fstatvfs(tmp_path, monkeypatch):
    if os.name != "posix" or not hasattr(os, "fstatvfs"):
        pytest.skip("descriptor-relative volume statistics require POSIX fstatvfs")

    root = tmp_path / "sandbox"
    root.mkdir()
    nested = root / "nested"
    nested.mkdir()
    model = Directory("root")
    directory = Directory("nested", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    original_open_directory = provider._open_directory_fd
    opened_directories = []

    def tracked_open_directory(relative):
        opened_directories.append(relative)
        return original_open_directory(relative)

    monkeypatch.setattr(provider, "_open_directory_fd", tracked_open_directory)
    expected = os.statvfs(nested)
    original_fstatvfs = os.fstatvfs
    observed_descriptors = []

    def checked_fstatvfs(descriptor):
        observed_descriptors.append(descriptor)
        return original_fstatvfs(descriptor)

    def forbidden_statvfs(*args, **kwargs):
        raise AssertionError("race-resistant provider must not use path-based statvfs")

    monkeypatch.setattr(os, "fstatvfs", checked_fstatvfs)
    monkeypatch.setattr(os, "statvfs", forbidden_statvfs)

    observation = directory.filesystem_profile()

    assert isinstance(observation, FilesystemProfile)
    assert observation.observed_at.tzinfo == timezone.utc
    assert observation.capacity_bytes == expected.f_blocks * expected.f_frsize
    assert observation.free_bytes == expected.f_bfree * expected.f_frsize
    assert observation.available_bytes == expected.f_bavail * expected.f_frsize
    assert observation.total_blocks == expected.f_blocks
    assert observation.free_blocks == expected.f_bfree
    assert observation.available_blocks == expected.f_bavail
    assert observation.fragment_size_bytes == expected.f_frsize
    assert observation.preferred_io_block_size_bytes == expected.f_bsize
    assert observation.device_id == nested.stat().st_dev
    assert len(observed_descriptors) == 1
    assert opened_directories == [provider.relative_path(directory)]
    assert "capacity_bytes" in provider.capabilities.filesystem_fields
    assert "free_bytes" in provider.capabilities.filesystem_fields
    assert "available_bytes" in provider.capabilities.filesystem_fields
    mount_fields = {"filesystem_type", "mount_point"}
    advertised = provider.capabilities.filesystem_fields.intersection(mount_fields)
    assert advertised in (frozenset(), frozenset(mount_fields))
    assert (observation.filesystem_type is not None) == ("filesystem_type" in advertised)
    assert (observation.mount_point is not None) == ("mount_point" in advertised)


def test_filesystem_profile_is_serializable_and_immutable():
    from dataclasses import FrozenInstanceError
    from datetime import datetime

    observed = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)
    profile = FilesystemProfile(
        observed_at=observed,
        capacity_bytes=1000,
        free_bytes=400,
        available_bytes=300,
        total_blocks=10,
        free_blocks=4,
        available_blocks=3,
        fragment_size_bytes=100,
        preferred_io_block_size_bytes=4096,
        device_id=7,
    )

    serialized = profile.to_dict()
    assert serialized["observed_at"] == observed.isoformat()
    assert serialized["capacity_bytes"] == 1000
    assert serialized["available_bytes"] == 300
    assert serialized["filesystem_type"] is None
    with pytest.raises(FrozenInstanceError):
        profile.capacity_bytes = 2000


def test_missing_directory_filesystem_profile_raises(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    missing = Directory("missing", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    with pytest.raises(FileNotFoundError):
        missing.filesystem_profile()


def test_windows_directory_filesystem_profile_does_not_fabricate_posix_fields(tmp_path):
    if os.name != "nt":
        pytest.skip("Windows-specific volume query contract")

    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    provider = FilesystemProvider(root, resource_root=model)

    observation = model.filesystem_profile()

    import shutil
    expected = shutil.disk_usage(root)
    assert observation.capacity_bytes == expected.total
    assert observation.free_bytes == expected.free
    assert observation.available_bytes is None
    assert observation.total_blocks is None
    assert observation.free_blocks is None
    assert observation.available_blocks is None
    assert observation.fragment_size_bytes is None
    assert observation.preferred_io_block_size_bytes is None
    assert "capacity_bytes" in provider.capabilities.filesystem_fields
    assert "free_bytes" in provider.capabilities.filesystem_fields
    assert "available_bytes" not in provider.capabilities.filesystem_fields



def test_filesystem_capabilities_default_is_empty_and_immutable():
    capabilities = ProviderCapabilities(
        "test",
        None,
        False,
        frozenset(),
        frozenset(),
    )

    assert capabilities.filesystem_fields == frozenset()
    with pytest.raises(AttributeError):
        capabilities.filesystem_fields.add("capacity_bytes")



def test_posix_provider_without_descriptor_mode_does_not_advertise_volume_queries(
    tmp_path,
):
    if os.name != "posix":
        pytest.skip("POSIX provider contract")

    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    provider = FilesystemProvider(root, resource_root=model)
    provider._descriptor_mode = False

    assert "filesystem_profile" not in provider.capabilities.operations
    assert not provider.capabilities.filesystem_fields
    with pytest.raises(UnsupportedOperationError):
        model.filesystem_profile()


def test_fdinfo_mount_id_requires_one_valid_identifier():
    assert _parse_fdinfo_mount_id("pos: 0\nflags: 0100000\nmnt_id: 42\n") == 42
    with pytest.raises(ValueError):
        _parse_fdinfo_mount_id("mnt_id: 42\nmnt_id: 43\n")
    with pytest.raises(ValueError):
        _parse_fdinfo_mount_id("mnt_id: invalid\n")


def test_mountinfo_matches_exact_mount_id_and_decodes_path_escapes():
    mountinfo = (
        "41 1 8:1 / /mnt/other rw - ext4 /dev/sda1 rw\n"
        "42 1 8:1 / /mnt/a\\040b\\011c\\012d\\134e rw - "
        "btrfs /dev/sda1 rw\n"
    )
    assert _parse_mountinfo(mountinfo, 42) == (
        "btrfs",
        "/mnt/a b\tc\nd\\e",
    )
    assert _parse_mountinfo(mountinfo, 41) == ("ext4", "/mnt/other")


def test_mountinfo_missing_duplicate_or_malformed_identity_is_rejected():
    record = "42 1 8:1 / /mnt/data rw - ext4 /dev/sda1 rw\n"
    with pytest.raises(ValueError):
        _parse_mountinfo(record, 99)
    with pytest.raises(ValueError):
        _parse_mountinfo(record + record, 42)
    with pytest.raises(ValueError):
        _parse_mountinfo("42 malformed\n", 42)


def test_mountinfo_rejects_unknown_path_escape():
    with pytest.raises(ValueError):
        _decode_mountinfo_path("/mnt/bad\\777")


def test_mount_id_capability_and_profile_are_independent_of_mountinfo(tmp_path, monkeypatch):
    if os.name != "posix" or not hasattr(os, "fstatvfs"):
        pytest.skip("requires POSIX descriptor-relative filesystem statistics")
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    provider = FilesystemProvider(root, resource_root=model)
    if not provider.race_resistant:
        provider.close()
        pytest.skip("requires descriptor-relative provider operations")

    monkeypatch.setattr(provider, "_descriptor_mount_id", lambda descriptor: 73)
    monkeypatch.setattr(provider, "_filesystem_mount_details", lambda mount_id: None)

    capabilities = provider.capabilities
    assert "mount_id" in capabilities.filesystem_fields
    assert "filesystem_type" not in capabilities.filesystem_fields
    assert "mount_point" not in capabilities.filesystem_fields

    observation = model.filesystem_profile()
    assert observation.mount_id == 73
    assert observation.filesystem_type is None
    assert observation.mount_point is None
    assert observation.to_dict()["mount_id"] == 73


def test_filesystem_profile_rejects_invalid_mount_ids():
    from datetime import datetime, timezone

    with pytest.raises(ValueError, match="mount_id"):
        FilesystemProfile(observed_at=datetime.now(timezone.utc), mount_id=-1)
    with pytest.raises(ValueError, match="mount_id"):
        FilesystemProfile(observed_at=datetime.now(timezone.utc), mount_id=True)
