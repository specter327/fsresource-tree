import os
import stat
from types import SimpleNamespace
from datetime import datetime, timezone

import pytest

from fsresourcetree import Directory, File, PathAnchoring, PhysicalProfile
from fsresourcetree.providers import FilesystemProvider


def test_file_profile_returns_metadata_without_mutating_resource(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    physical = root / "report.txt"
    physical.write_bytes(b"sample")
    model = Directory("root")
    resource = File("report", extension="txt", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    observation = resource.profile()

    assert isinstance(observation, PhysicalProfile)
    assert observation.exists is True
    assert observation.entry_type == "file"
    assert observation.size == 6
    assert observation.last_modified_time.tzinfo == timezone.utc
    assert observation.observed_at.tzinfo == timezone.utc
    assert resource.physical_profile is None


def test_profile_cache_update_is_explicit(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    (root / "report").touch()
    model = Directory("root")
    resource = File("report", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    observation = resource.profile(update_cache=True)

    assert resource.physical_profile is observation


def test_profile_absence_is_distinct_from_query_failure(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    resource = File("missing", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    absent = resource.profile()
    assert absent.exists is False
    assert absent.entry_type is None
    assert absent.size is None

    def denied(relative):
        raise PermissionError("denied")

    if provider.path_anchoring is PathAnchoring.DESCRIPTOR_RELATIVE:
        monkeypatch.setattr(provider, "_stat_relative", denied)
    else:
        class DeniedPath:
            def lstat(self):
                raise PermissionError("denied")

        monkeypatch.setattr(provider, "resolve", lambda *args, **kwargs: DeniedPath())

    with pytest.raises(PermissionError, match="denied"):
        resource.profile()


def test_profile_rejects_resource_type_mismatch(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    (root / "file").touch()
    model = Directory("root")
    resource = Directory("file", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    with pytest.raises(NotADirectoryError):
        resource.profile()


def test_directory_profile_reports_directory_metadata(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    (root / "folder").mkdir()
    model = Directory("root")
    resource = Directory("folder", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    observation = resource.profile()

    assert observation.exists is True
    assert observation.entry_type == "directory"
    assert observation.permissions is not None


def test_posix_profile_reports_extended_stat_metadata(tmp_path):
    if os.name != "posix":
        pytest.skip("extended stat metadata contract is POSIX-specific")

    root = tmp_path / "sandbox"
    root.mkdir()
    physical = root / "allocated.bin"
    physical.write_bytes(b"metadata-only")
    model = Directory("root")
    resource = File("allocated.bin", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    expected = physical.stat()
    observation = resource.profile()
    assert observation.size == expected.st_size

    if hasattr(expected, "st_blocks"):
        assert observation.allocated_size == expected.st_blocks * 512
        assert "allocated_size" in provider.capabilities.metadata_fields
    else:
        assert observation.allocated_size is None
        assert "allocated_size" not in provider.capabilities.metadata_fields

    if hasattr(expected, "st_ctime"):
        assert observation.metadata_change_time == datetime.fromtimestamp(
            expected.st_ctime, timezone.utc
        )
        assert observation.metadata_change_time.tzinfo == timezone.utc
        assert "metadata_change_time" in provider.capabilities.metadata_fields
        # POSIX ctime is metadata-change time, never birth/creation time.
        assert observation.creation_time is None
    else:
        assert observation.metadata_change_time is None
        assert "metadata_change_time" not in provider.capabilities.metadata_fields

    if hasattr(expected, "st_blksize"):
        assert observation.preferred_io_block_size == expected.st_blksize
        assert "preferred_io_block_size" in provider.capabilities.metadata_fields
    else:
        assert observation.preferred_io_block_size is None
        assert "preferred_io_block_size" not in provider.capabilities.metadata_fields


def test_extended_profile_fields_are_serialized_without_changing_existing_fields():
    observed = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)
    observation = PhysicalProfile(
        exists=True,
        observed_at=observed,
        size=100,
        native_attributes=(("st_flags", 1),),
        allocated_size=64,
        metadata_change_time=observed,
        preferred_io_block_size=4096,
    )

    serialized = observation.to_dict()

    assert serialized["size"] == 100
    assert serialized["native_attributes"] == {"st_flags": 1}
    assert serialized["allocated_size"] == 64
    assert serialized["metadata_change_time"] == observed.isoformat()
    assert serialized["preferred_io_block_size"] == 4096


def test_missing_profile_has_no_extended_metadata(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    resource = File("missing", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    observation = resource.profile()

    assert observation.exists is False
    assert observation.allocated_size is None
    assert observation.metadata_change_time is None
    assert observation.preferred_io_block_size is None


def test_windows_profile_does_not_fabricate_posix_extended_metadata(tmp_path):
    if os.name != "nt":
        pytest.skip("Windows-specific provider contract")

    root = tmp_path / "sandbox"
    root.mkdir()
    physical = root / "report.bin"
    physical.write_bytes(b"metadata")
    model = Directory("root")
    resource = File("report.bin", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    observation = resource.profile()

    assert observation.allocated_size is None
    assert observation.metadata_change_time is None
    assert observation.preferred_io_block_size is None
    assert "allocated_size" not in provider.capabilities.metadata_fields
    assert "metadata_change_time" not in provider.capabilities.metadata_fields
    assert "preferred_io_block_size" not in provider.capabilities.metadata_fields



def test_profile_preserves_epoch_zero_birth_time_and_native_attributes(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    resource = File("epoch.bin", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    info = SimpleNamespace(
        st_mode=stat.S_IFREG | 0o644,
        st_size=0,
        st_atime=1,
        st_mtime=2,
        st_ctime=3,
        st_birthtime=0,
        st_dev=1,
        st_ino=2,
        st_nlink=1,
        st_flags=0x1234,
        st_file_attributes=0,
    )

    if provider.path_anchoring is PathAnchoring.DESCRIPTOR_RELATIVE:
        monkeypatch.setattr(provider, "_stat_relative", lambda relative: info)
    else:
        class FakePath:
            def lstat(self):
                return info

        monkeypatch.setattr(provider, "resolve", lambda *args, **kwargs: FakePath())

    observation = resource.profile()

    assert observation.creation_time == datetime.fromtimestamp(0, timezone.utc)
    assert observation.native_attributes == (
        ("st_flags", 0x1234),
        ("st_file_attributes", 0),
    )
    assert observation.to_dict()["native_attributes"] == {
        "st_flags": 0x1234,
        "st_file_attributes": 0,
    }
