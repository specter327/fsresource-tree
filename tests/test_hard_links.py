import os
import stat

import pytest

from fsresourcetree import (
    Directory,
    File,
    FilesystemProvider,
    PhysicalFileIdentity,
    UnsupportedOperationError,
    hard_link_groups,
)


def _require_posix_hard_link_creation():
    if os.name != "posix":
        pytest.skip("hard-link identity contract is POSIX-specific")
    if not callable(getattr(os, "link", None)):
        pytest.skip("this Python build does not expose os.link")


def test_hard_link_groups_only_the_supplied_distinct_file_resources(tmp_path):
    _require_posix_hard_link_creation()

    physical = tmp_path / "root"
    physical.mkdir()
    first_path = physical / "first.bin"
    second_path = physical / "second.bin"
    unrelated_path = physical / "unrelated.bin"
    first_path.touch()
    os.link(first_path, second_path)
    unrelated_path.touch()

    root = Directory("root")
    first = File("first.bin", parent=root)
    second = File("second.bin", parent=root)
    unrelated = File("unrelated.bin", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)

    try:
        groups = hard_link_groups(
            [first, unrelated, second],
            provider=provider,
        )

        assert len(groups) == 1
        group = groups[0]
        assert isinstance(group.identity, PhysicalFileIdentity)
        assert group.resources == (first, second)
        assert first is not second
        assert first.uid != second.uid
        assert first.parent is root
        assert second.parent is root
        assert group.identity.device_id == first_path.stat().st_dev
        assert group.identity.inode == first_path.stat().st_ino
    finally:
        provider.close()


def test_hard_link_query_reports_only_observed_aliases_not_native_link_count(tmp_path):
    _require_posix_hard_link_creation()

    physical = tmp_path / "root"
    physical.mkdir()
    first_path = physical / "first"
    first_path.touch()
    os.link(first_path, physical / "second")
    os.link(first_path, physical / "third")

    root = Directory("root")
    first = File("first", parent=root)
    second = File("second", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)

    try:
        groups = hard_link_groups((first, second), provider=provider)
        assert len(groups) == 1
        assert len(groups[0].resources) == 2
        assert first.profile().link_count == 3
    finally:
        provider.close()


def test_hard_link_query_refreshes_identity_after_path_replacement(tmp_path):
    _require_posix_hard_link_creation()

    physical = tmp_path / "root"
    physical.mkdir()
    first_path = physical / "first"
    second_path = physical / "second"
    first_path.touch()
    os.link(first_path, second_path)

    root = Directory("root")
    first = File("first", parent=root)
    second = File("second", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)

    try:
        assert len(hard_link_groups((first, second), provider=provider)) == 1
        second_path.unlink()
        second_path.touch()

        assert hard_link_groups((first, second), provider=provider) == ()
    finally:
        provider.close()


def test_hard_link_query_rejects_duplicate_or_non_file_resources(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "file").touch()
    root = Directory("root")
    resource = File("file", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)

    try:
        with pytest.raises(ValueError, match="more than once"):
            hard_link_groups((resource, resource), provider=provider)
        with pytest.raises(TypeError, match="only File"):
            hard_link_groups((root,), provider=provider)
        with pytest.raises(TypeError, match="iterable"):
            hard_link_groups("file", provider=provider)
    finally:
        provider.close()


def test_hard_link_query_propagates_missing_file(tmp_path):
    if os.name != "posix":
        pytest.skip("hard-link identity contract is POSIX-specific")

    physical = tmp_path / "root"
    physical.mkdir()
    root = Directory("root")
    missing = File("missing", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)

    try:
        with pytest.raises(FileNotFoundError):
            hard_link_groups((missing,), provider=provider)
    finally:
        provider.close()


def test_windows_provider_does_not_advertise_hard_link_identity(tmp_path):
    if os.name != "nt":
        pytest.skip("Windows capability contract")

    physical = tmp_path / "root"
    physical.mkdir()
    provider = FilesystemProvider(physical, resource_root=Directory("root"))

    try:
        assert "file_identity" not in provider.capabilities.operations
        with pytest.raises(UnsupportedOperationError, match="file_identity"):
            hard_link_groups((), provider=provider)
    finally:
        provider.close()



def test_file_identity_rejects_fifo_without_opening_it(tmp_path):
    if os.name != "posix" or not callable(getattr(os, "mkfifo", None)):
        pytest.skip("POSIX FIFO creation is unavailable")

    physical = tmp_path / "root"
    physical.mkdir()
    os.mkfifo(physical / "pipe")

    root = Directory("root")
    fifo = File("pipe", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)

    try:
        with pytest.raises(
            UnsupportedOperationError,
            match="only for regular files",
        ):
            provider.file_identity(fifo)
    finally:
        provider.close()


def test_file_identity_preserves_directory_error_for_directory_entries(tmp_path):
    if os.name != "posix":
        pytest.skip("POSIX file identity contract")

    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "directory").mkdir()

    root = Directory("root")
    directory_entry = File("directory", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)

    try:
        with pytest.raises(IsADirectoryError):
            provider.file_identity(directory_entry)
    finally:
        provider.close()



def test_file_identity_works_through_search_only_parent(tmp_path):
    if os.name != "posix" or not (
        hasattr(os, "O_PATH") or hasattr(os, "O_SEARCH")
    ):
        pytest.skip("search-only directory descriptors are unavailable")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root privileges bypass the directory permission scenario")

    physical = tmp_path / "root"
    nested = physical / "search-only"
    nested.mkdir(parents=True)
    target = nested / "known.txt"
    target.touch()
    original_mode = stat.S_IMODE(nested.stat().st_mode)

    root = Directory("root")
    search_only = Directory("search-only", parent=root)
    resource = File("known", extension="txt", parent=search_only)

    try:
        with FilesystemProvider(physical, resource_root=root) as provider:
            nested.chmod(0o111)
            identity = provider.file_identity(resource)
            assert identity.device_id == target.stat().st_dev
            assert identity.inode == target.stat().st_ino
    finally:
        nested.chmod(original_mode)
