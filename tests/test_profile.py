from datetime import timezone

import pytest

from fsresourcetree import Directory, File, PhysicalProfile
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

    if provider.race_resistant:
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



def test_extended_profile_metadata_uses_native_stat_semantics(tmp_path):
    import os
    from datetime import datetime
    from fsresourcetree.providers import FilesystemProvider

    root = tmp_path / "sandbox"
    root.mkdir()
    physical = root / "allocated.bin"
    physical.write_bytes(b"metadata")
    model = Directory("root")
    resource = File("allocated.bin", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    native = physical.stat()
    observation = resource.profile()

    assert observation.metadata_changed_time == datetime.fromtimestamp(
        native.st_ctime, timezone.utc
    ) if os.name == "posix" else observation.metadata_changed_time is None
    if os.name == "nt":
        expected_creation = (
            native.st_birthtime if hasattr(native, "st_birthtime") else native.st_ctime
        )
        assert observation.creation_time == datetime.fromtimestamp(
            expected_creation, timezone.utc
        )
    else:
        assert observation.creation_time == (
            datetime.fromtimestamp(native.st_birthtime, timezone.utc)
            if hasattr(native, "st_birthtime")
            else None
        )
    if os.name == "posix" and hasattr(native, "st_blocks"):
        assert observation.block_count == native.st_blocks
        assert observation.allocated_size == native.st_blocks * 512
    else:
        assert observation.block_count is None
        assert observation.allocated_size is None
    expected_block_size = (
        getattr(native, "st_blksize", None) if os.name == "posix" else None
    )
    assert observation.block_size == expected_block_size
    if os.name == "posix":
        assert observation.hidden is None
        assert observation.read_only is None
        assert observation.system is None
        assert observation.archive is None
        assert observation.sparse is None
        assert observation.compressed is None
        assert observation.encrypted is None


def test_profile_serializes_extended_timestamps_and_optional_fields():
    from datetime import datetime

    observed = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)
    profile = PhysicalProfile(
        exists=True,
        observed_at=observed,
        metadata_changed_time=observed,
        allocated_size=4096,
        block_size=4096,
        block_count=8,
    )

    data = profile.to_dict()

    assert data["metadata_changed_time"] == observed.isoformat()
    assert data["allocated_size"] == 4096
    assert data["block_size"] == 4096
    assert data["block_count"] == 8
    assert data["hidden"] is None
    assert data["read_only"] is None
    assert data["system"] is None
    assert data["archive"] is None
    assert data["sparse"] is None
    assert data["compressed"] is None
    assert data["encrypted"] is None


def test_profile_preserves_windows_native_attributes_and_normalizes_known_bits(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace
    import stat

    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    resource = File("attributes.bin", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    bits = {
        "hidden": 0x00000002,
        "read_only": 0x00000001,
        "system": 0x00000004,
        "archive": 0x00000020,
        "sparse": 0x00000200,
        "compressed": 0x00000800,
        "encrypted": 0x00004000,
    }
    raw = 0
    for bit in bits.values():
        raw |= bit
    native = SimpleNamespace(
        st_mode=stat.S_IFREG | 0o644,
        st_size=17,
        st_atime=1,
        st_mtime=2,
        st_ctime=3,
        st_dev=4,
        st_ino=5,
        st_nlink=1,
        st_file_attributes=raw,
    )
    class NativePath:
        def lstat(self):
            return native

    monkeypatch.setattr(provider, "_stat_relative", lambda relative: native)
    monkeypatch.setattr(provider, "resolve", lambda *args, **kwargs: NativePath())

    observation = resource.profile()
    assert dict(observation.native_attributes)["st_file_attributes"] == raw

    for field, bit in bits.items():
        native.st_file_attributes = bit
        isolated = resource.profile()
        for candidate, candidate_bit in bits.items():
            assert getattr(isolated, candidate) is (candidate == field), (
                f"{candidate} must be derived only from FILE_ATTRIBUTE bit "
                f"0x{candidate_bit:08x}"
            )


def test_profile_capabilities_only_advertise_native_extended_fields(tmp_path):
    import os
    import stat

    root = tmp_path / "sandbox"
    root.mkdir()
    provider = FilesystemProvider(root, resource_root=Directory("root"))
    fields = provider.capabilities.metadata_fields

    assert ("block_count" in fields) is (
        os.name == "posix" and hasattr(os.stat_result, "st_blocks")
    )
    assert ("allocated_size" in fields) is (
        os.name == "posix" and hasattr(os.stat_result, "st_blocks")
    )
    assert ("block_size" in fields) is (
        os.name == "posix" and hasattr(os.stat_result, "st_blksize")
    )
    assert ("metadata_changed_time" in fields) is (os.name == "posix")
    assert ("creation_time" in fields) is (
        hasattr(os.stat_result, "st_birthtime") or os.name == "nt"
    )
    windows_attributes = hasattr(os.stat_result, "st_file_attributes")
    assert ("hidden" in fields) is windows_attributes
    assert ("read_only" in fields) is windows_attributes
    assert ("system" in fields) is windows_attributes
    assert ("archive" in fields) is windows_attributes
    assert ("sparse" in fields) is windows_attributes
    assert ("compressed" in fields) is windows_attributes
    assert ("encrypted" in fields) is windows_attributes
    if os.name == "nt":
        assert "metadata_changed_time" not in fields
