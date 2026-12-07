import os
import pytest
from fsresourcetree import Directory, FSResourceTree, File, FilesystemProvider
from fsresourcetree.operations import scan

def test_scan_materializes_nested_files_and_directories(tmp_path):
    physical = tmp_path / "root"
    (physical / "docs" / "nested").mkdir(parents=True)
    (physical / "docs" / "nested" / "report.txt").touch()
    (physical / "README").touch()
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        result = scan(root, provider=provider)
        assert result.count == 4
        assert {item.name for item in result.discovered} == {"docs", "nested", "report", "README"}
        assert isinstance(root.find("docs"), Directory)
        assert isinstance(root.find("README"), File)
    finally:
        provider.close()

def test_scan_updates_tree_index_when_root_is_mounted(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "new.txt").touch()
    root = Directory("root")
    tree = FSResourceTree(roots=[root])
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        result = scan(root, provider=provider)
        assert result.count == 1
        item = root.find("new")
        assert isinstance(item, File)
        assert tree.get(item.uid) is item
    finally:
        provider.close()

def test_scan_is_additive_and_reuses_existing_model_children(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "known.txt").touch()
    (physical / "new.txt").touch()
    root = Directory("root")
    known = File("known", extension="txt", parent=root)
    stale = File("stale", extension="txt", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        first = scan(root, provider=provider)
        second = scan(root, provider=provider)
        assert first.count == 1
        assert second.count == 0
        assert root.find("known") is known
        assert root.find("stale") is stale
    finally:
        provider.close()

def test_scan_supports_exclusions_and_non_recursive_mode(tmp_path):
    physical = tmp_path / "root"
    (physical / "skip").mkdir(parents=True)
    (physical / "skip" / "hidden.txt").touch()
    (physical / "visible").mkdir()
    (physical / "visible" / "nested.txt").touch()
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        result = scan(root, provider=provider, recursive=False, excluded_names={"skip"})
        assert result.count == 1
        assert isinstance(root.find("visible"), Directory)
        assert root.find("skip") is None
    finally:
        provider.close()

def test_scan_rejects_model_physical_type_conflicts(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "conflict").touch()
    root = Directory("root")
    Directory("conflict", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        with pytest.raises(TypeError, match="type conflict"):
            scan(root, provider=provider)
    finally:
        provider.close()

def test_scan_never_follows_or_materializes_symlinks(tmp_path):
    if os.name != "posix":
        pytest.skip("symlink test uses POSIX semantics")
    physical = tmp_path / "root"
    physical.mkdir()
    outside = tmp_path / "outside.txt"
    outside.touch()
    (physical / "linked.txt").symlink_to(outside)
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        result = scan(root, provider=provider)
        assert result.count == 0
        assert root.children == ()
        assert result.skipped == ((str(physical / "linked.txt"), "symbolic link or reparse point"),)
    finally:
        provider.close()

def test_scan_requires_existing_physical_directory(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    root = Directory("root")
    missing = Directory("missing", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        with pytest.raises(FileNotFoundError):
            scan(missing, provider=provider)
    finally:
        provider.close()


def test_scan_reports_descriptor_observed_mount_boundary(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("mount IDs require the POSIX descriptor provider")
    physical = tmp_path / "root"
    mounted = physical / "mounted"
    mounted.mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    if not provider.race_resistant:
        provider.close()
        pytest.skip("requires descriptor-relative provider operations")
    root_inode = physical.stat().st_ino
    observed_descriptors = []

    def mount_id_for_descriptor(descriptor):
        info = os.fstat(descriptor)
        observed_descriptors.append(info.st_ino)
        return 101 if info.st_ino == root_inode else 202

    monkeypatch.setattr(provider, "_descriptor_mount_id", mount_id_for_descriptor)
    try:
        result = scan(root, provider=provider, recursive=False)
        child = root.find("mounted")
        assert result.mount_boundaries == (
            __import__("fsresourcetree").MountBoundary(
                directory=child, parent_mount_id=101, child_mount_id=202
            ),
        )
        assert result.mount_boundaries[0].directory is child
        assert result.mount_boundaries[0].parent_mount_id != result.mount_boundaries[0].child_mount_id
        assert root.stat if False else True
        assert physical.stat().st_dev == mounted.stat().st_dev
        assert root_inode in observed_descriptors
        assert mounted.stat().st_ino in observed_descriptors
    finally:
        provider.close()


def test_scan_omits_boundary_when_either_mount_id_is_unavailable(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("mount IDs require the POSIX descriptor provider")
    physical = tmp_path / "root"
    (physical / "child").mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    if not provider.race_resistant:
        provider.close()
        pytest.skip("requires descriptor-relative provider operations")
    monkeypatch.setattr(provider, "_descriptor_mount_id", lambda descriptor: None)
    try:
        result = scan(root, provider=provider, recursive=False)
        assert result.mount_boundaries == ()
        assert isinstance(root.find("child"), Directory)
    finally:
        provider.close()


def test_scan_does_not_report_excluded_mount_boundary(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("mount IDs require the POSIX descriptor provider")
    physical = tmp_path / "root"
    (physical / "hidden").mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    if not provider.race_resistant:
        provider.close()
        pytest.skip("requires descriptor-relative provider operations")
    root_inode = physical.stat().st_ino
    monkeypatch.setattr(
        provider,
        "_descriptor_mount_id",
        lambda descriptor: 1 if os.fstat(descriptor).st_ino == root_inode else 2,
    )
    try:
        result = scan(root, provider=provider, recursive=False, excluded_names={"hidden"})
        assert result.mount_boundaries == ()
        assert root.find("hidden") is None
    finally:
        provider.close()
