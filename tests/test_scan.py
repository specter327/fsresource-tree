import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
import pytest
from fsresourcetree import Directory, FSResourceTree, File, FilesystemProvider, ScanEntryError
from fsresourcetree.providers import DirectoryEntryObservation, DirectoryScanObservation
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


def test_scan_reports_descriptor_observed_mount_boundary_and_reuses_directory(
    tmp_path, monkeypatch,
):
    if os.name != "posix":
        pytest.skip("descriptor mount ID observations require POSIX")
    physical = tmp_path / "root"
    mounted = physical / "mounted"
    mounted.mkdir(parents=True)
    (mounted / "inside.txt").touch()
    root = Directory("root")
    existing = Directory("mounted", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    root_inode = physical.stat().st_ino
    mounted_inode = mounted.stat().st_ino

    def observed_mount_id(descriptor):
        inode = os.fstat(descriptor).st_ino
        if inode == root_inode:
            return 101
        if inode == mounted_inode:
            return 202
        raise AssertionError("mount ID requested for an unexpected descriptor")

    monkeypatch.setattr(provider, "_filesystem_mount_id", observed_mount_id)
    try:
        result = scan(root, provider=provider)
        assert len(result.mount_boundaries) == 1
        boundary = result.mount_boundaries[0]
        assert boundary.directory is existing
        assert boundary.parent_mount_id == 101
        assert boundary.child_mount_id == 202
        assert root.find("mounted") is existing
        assert isinstance(existing.find("inside"), File)
    finally:
        provider.close()


def test_scan_does_not_report_boundary_when_mount_ids_are_equal(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("descriptor mount ID observations require POSIX")
    physical = tmp_path / "root"
    (physical / "ordinary").mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    monkeypatch.setattr(provider, "_filesystem_mount_id", lambda descriptor: 77)
    try:
        result = scan(root, provider=provider)
        assert result.mount_boundaries == ()
    finally:
        provider.close()


def test_scan_omits_boundary_when_either_mount_id_is_unavailable(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("descriptor mount ID observations require POSIX")
    physical = tmp_path / "root"
    (physical / "child").mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    monkeypatch.setattr(provider, "_filesystem_mount_id", lambda descriptor: None)
    try:
        result = scan(root, provider=provider)
        assert result.mount_boundaries == ()
        assert isinstance(root.find("child"), Directory)
    finally:
        provider.close()


def test_scan_exclusions_do_not_emit_mount_boundaries(tmp_path, monkeypatch):
    if os.name != "posix":
        pytest.skip("descriptor mount ID observations require POSIX")
    physical = tmp_path / "root"
    (physical / "excluded").mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    root_inode = physical.stat().st_ino
    monkeypatch.setattr(
        provider,
        "_filesystem_mount_id",
        lambda descriptor: 1 if os.fstat(descriptor).st_ino == root_inode else 2,
    )
    try:
        result = scan(root, provider=provider, excluded_names={"excluded"})
        assert result.mount_boundaries == ()
        assert root.find("excluded") is None
    finally:
        provider.close()


def test_path_based_scan_observation_has_no_mount_identity(tmp_path, monkeypatch):
    physical = tmp_path / "root"
    (physical / "child").mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    monkeypatch.setattr(provider, "_descriptor_mode", False)
    try:
        observation = provider.scan_entries(root)
        assert observation.parent_mount_id is None
        assert len(observation.entries) == 1
        assert observation.entries[0].name == "child"
        assert observation.entries[0].mount_id is None
        result = scan(root, provider=provider)
        assert result.mount_boundaries == ()
    finally:
        provider.close()


def test_shallow_scan_reports_immediate_mount_boundary_without_descending(
    tmp_path, monkeypatch,
):
    if os.name != "posix":
        pytest.skip("descriptor mount ID observations require POSIX")
    physical = tmp_path / "root"
    (physical / "mount" / "nested").mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    root_inode = physical.stat().st_ino
    mount_inode = (physical / "mount").stat().st_ino

    def observed_mount_id(descriptor):
        inode = os.fstat(descriptor).st_ino
        return 10 if inode == root_inode else 20 if inode == mount_inode else 30

    monkeypatch.setattr(provider, "_filesystem_mount_id", observed_mount_id)
    try:
        result = scan(root, provider=provider, recursive=False)
        assert len(result.mount_boundaries) == 1
        assert result.mount_boundaries[0].directory is root.find("mount")
        assert result.mount_boundaries[0].parent_mount_id == 10
        assert result.mount_boundaries[0].child_mount_id == 20
        assert root.find("mount").children == ()
    finally:
        provider.close()


def test_scan_result_accounts_for_discovered_reused_and_stale_resources(tmp_path):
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
        assert first.discovered == (root.find("new"),)
        assert first.reused == (known,)
        assert stale not in first.discovered
        assert stale not in first.reused
        second = scan(root, provider=provider)
        assert second.discovered == ()
        assert len(second.reused) == 2
        assert known in second.reused
        assert root.find("new") in second.reused
        assert second.count == 0
        assert second.examined_count == 2
        assert second.completed is True
        assert second.errors == ()
        assert second.elapsed_seconds >= 0
    finally:
        provider.close()


def test_scan_examined_count_includes_policy_skips(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "excluded.txt").touch()
    (physical / "visible.txt").touch()
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        result = scan(root, provider=provider, excluded_names={"excluded.txt"})
        assert result.examined_count == 2
        assert result.count == 1
        assert result.skipped == ((str(physical / "excluded.txt"), "excluded by scan policy"),)
        assert result.errors == ()
        assert result.completed is True
    finally:
        provider.close()


def test_scan_records_entry_processing_errors_when_skipping(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "conflict").touch()
    root = Directory("root")
    Directory("conflict", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        result = scan(root, provider=provider, on_error="skip")
        assert result.examined_count == 1
        assert result.completed is False
        assert result.skipped == ((str(physical / "conflict"), "model/physical type conflict at " + repr(str(physical / "conflict"))),)
        assert len(result.errors) == 1
        error = result.errors[0]
        assert error.path == str(physical / "conflict")
        assert error.error_type == "TypeError"
        assert "type conflict" in error.message
    finally:
        provider.close()


def test_scan_records_directory_enumeration_errors_when_skipping(tmp_path, monkeypatch):
    physical = tmp_path / "root"
    physical.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)

    def fail_enumeration(resource):
        raise PermissionError("enumeration denied")

    monkeypatch.setattr(provider, "scan_entries", fail_enumeration)
    try:
        result = scan(root, provider=provider, on_error="skip")
        assert result.examined_count == 0
        assert result.completed is False
        logical_path = str(root.path())
        assert result.skipped == ((logical_path, "enumeration denied"),)
        assert result.errors == (
            ScanEntryError(
                logical_path, "PermissionError", "enumeration denied"
            ),
        )
    finally:
        provider.close()


def test_scan_raise_policy_preserves_original_processing_exception(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "conflict").touch()
    root = Directory("root")
    Directory("conflict", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        with pytest.raises(TypeError, match="model/physical type conflict"):
            scan(root, provider=provider, on_error="raise")
    finally:
        provider.close()

def _scan_with_reparse_entry(tmp_path, monkeypatch, info, *, target=None):
    physical = tmp_path / "root"
    physical.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    observation = DirectoryScanObservation(
        parent_mount_id=None,
        entries=(DirectoryEntryObservation(name="entry", info=info, symlink_target=target),),
    )
    monkeypatch.setattr(provider, "scan_entries", lambda directory: observation)
    return root, provider


@pytest.mark.parametrize("symlink_policy", ["skip", "accept", "raise"])
def test_windows_mount_point_reparse_tag_is_never_accepted_or_traversed(tmp_path, monkeypatch, symlink_policy):
    info = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x400, st_reparse_tag=0xA0000003)
    root, provider = _scan_with_reparse_entry(tmp_path, monkeypatch, info)
    try:
        result = scan(root, provider=provider, symlink_policy=symlink_policy)
        assert result.discovered == () and root.children == ()
        assert result.skipped == ((str(provider.root / "entry"), "Windows mount-point reparse point (tag=0xA0000003)"),)
    finally:
        provider.close()


@pytest.mark.parametrize("symlink_policy", ["skip", "accept", "raise"])
def test_windows_unknown_reparse_tag_is_preserved_and_skipped(tmp_path, monkeypatch, symlink_policy):
    info = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x400, st_reparse_tag=0x80000025)
    root, provider = _scan_with_reparse_entry(tmp_path, monkeypatch, info)
    try:
        result = scan(root, provider=provider, symlink_policy=symlink_policy)
        assert result.discovered == ()
        assert result.skipped == ((str(provider.root / "entry"), "Windows other reparse point (tag=0x80000025)"),)
    finally:
        provider.close()


def test_windows_reparse_point_without_tag_fails_closed(tmp_path, monkeypatch):
    info = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x400)
    root, provider = _scan_with_reparse_entry(tmp_path, monkeypatch, info)
    try:
        result = scan(root, provider=provider)
        assert result.discovered == ()
        assert result.skipped == ((str(provider.root / "entry"), "Windows reparse point tag unavailable"),)
    finally:
        provider.close()


@pytest.mark.parametrize("policy,expected", [("skip", "skip"), ("accept", "accept"), ("raise", "raise")])
def test_windows_symbolic_link_tag_retains_existing_policy(tmp_path, monkeypatch, policy, expected):
    info = SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_file_attributes=0x400, st_reparse_tag=0xA000000C)
    root, provider = _scan_with_reparse_entry(tmp_path, monkeypatch, info, target="target.txt")
    try:
        if expected == "raise":
            with pytest.raises(ValueError, match="symbolic link"):
                scan(root, provider=provider, symlink_policy=policy)
        else:
            result = scan(root, provider=provider, symlink_policy=policy)
            if expected == "skip":
                assert result.discovered == ()
                assert result.skipped == ((str(provider.root / "entry"), "symbolic link or reparse point"),)
            else:
                assert result.count == 1 and root.find("entry") is result.discovered[0]
                assert result.discovered[0].target == "target.txt"
    finally:
        provider.close()


def test_windows_symbolic_link_tag_with_non_symlink_mode_fails_closed(tmp_path, monkeypatch):
    info = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x400, st_reparse_tag=0xA000000C)
    root, provider = _scan_with_reparse_entry(tmp_path, monkeypatch, info)
    try:
        result = scan(root, provider=provider, symlink_policy="accept")
        assert result.discovered == ()
        assert result.skipped == ((str(provider.root / "entry"), "Windows reparse point tag unavailable"),)
    finally:
        provider.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows reparse-point integration test")
def test_windows_junction_is_reported_as_mount_point_and_not_traversed(tmp_path):
    physical=tmp_path/"root"; physical.mkdir()
    outside=tmp_path/"outside"; outside.mkdir()
    (outside/"must_not_be_discovered.txt").touch()
    junction=physical/"junction"
    completed=subprocess.run(["cmd","/c","mklink","/J",str(junction),str(outside)],capture_output=True,text=True,check=False)
    if completed.returncode != 0: pytest.skip(f"Windows junction creation is unavailable: {completed.stderr}")
    root=Directory("root"); provider=FilesystemProvider(physical,resource_root=root)
    try:
        info=junction.lstat()
        assert info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        assert info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
        result=scan(root,provider=provider,symlink_policy="accept")
        assert result.discovered == () and root.children == ()
        assert result.skipped == ((str(junction),"Windows mount-point reparse point (tag=0xA0000003)"),)
        monitor=root.enable_monitor(interval=0.05)
        assert monitor.enabled
        assert root.disable_monitor(timeout=2)
    finally:
        root.disable_monitor(timeout=2); provider.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows reparse-point integration test")
def test_windows_symbolic_link_uses_native_tag_and_accept_policy(tmp_path):
    physical=tmp_path/"root"; physical.mkdir()
    target=tmp_path/"outside.txt"; target.touch()
    link=physical/"linked.txt"
    try: os.symlink(str(target),str(link))
    except OSError as error: pytest.skip(f"Windows symbolic-link creation is unavailable: {error}")
    root=Directory("root"); provider=FilesystemProvider(physical,resource_root=root)
    try:
        info=link.lstat()
        assert info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        assert info.st_reparse_tag == stat.IO_REPARSE_TAG_SYMLINK
        result=scan(root,provider=provider,symlink_policy="accept")
        assert result.count == 1 and Path(result.discovered[0].target) == target
    finally: provider.close()

