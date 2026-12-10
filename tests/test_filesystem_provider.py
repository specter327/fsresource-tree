import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from fsresourcetree import Directory, File, PathAnchoring, resource_from_path
from fsresourcetree.providers import FilesystemProvider
from fsresourcetree.operations import create, delete, exists, path, walk


def test_provider_maps_logical_root_to_existing_directory(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("logical-root")
    folder = Directory("docs", parent=model)
    item = File("report", extension="txt", parent=folder)
    provider = FilesystemProvider(root, resource_root=model)

    assert path(model) == Path(".")
    assert provider.resolve(item) == root / "docs" / "report.txt"
    create(model, provider=provider, recursive_children=True)
    assert exists(folder, provider=provider)
    assert exists(item, provider=provider)


def test_provider_rejects_traversal_components(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    outside = Directory("..", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    with pytest.raises(ValueError):
        provider.resolve(outside)


def test_provider_rejects_symlink_ancestor(tmp_path):
    root = tmp_path / "sandbox"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    model = Directory("root")
    linked = Directory("escape", parent=model)
    child = File("secret", parent=linked)
    provider = FilesystemProvider(root, resource_root=model)

    with pytest.raises(ValueError, match="symbolic links"):
        provider.resolve(child)


def test_provider_never_deletes_its_root(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    provider = FilesystemProvider(root, resource_root=model)

    with pytest.raises(PermissionError):
        provider.delete(model)
    with pytest.raises(PermissionError):
        provider.purge(model)
    assert root.is_dir()


def test_recursive_delete_only_removes_modeled_children(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    folder = Directory("docs", parent=model)
    item = File("report", extension="txt", parent=folder)
    provider = FilesystemProvider(root, resource_root=model)
    create(model, provider=provider, recursive_children=True)

    (root / "docs" / "untracked").write_text("keep")
    with pytest.raises(OSError):
        delete(folder, provider=provider, recursive_children=True)
    assert (root / "docs" / "untracked").exists()
    assert (root / "docs" / "report.txt").exists()


def test_purge_refuses_symlinks_and_does_not_follow_them(tmp_path):
    root = tmp_path / "sandbox"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    protected = outside / "keep.txt"
    protected.write_text("protected")
    model = Directory("root")
    folder = Directory("docs", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    create(folder, provider=provider)
    (root / "docs" / "escape").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="symbolic links"):
        provider.purge(folder)
    assert protected.read_text() == "protected"


def test_walk_is_iterative_for_deep_hierarchies():
    root = Directory("root")
    current = root
    for index in range(1500):
        current = Directory(f"d{index}", parent=current)
    assert sum(1 for _ in walk(root)) == 1501
    assert sum(1 for _ in walk(root, inverse=True)) == 1501

def test_provider_rejects_resources_from_another_logical_root(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    bound = Directory("bound")
    foreign = Directory("foreign")
    provider = FilesystemProvider(root, resource_root=bound)

    with pytest.raises(ValueError, match="logical root"):
        provider.resolve(foreign)

@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows-specific path restrictions")
@pytest.mark.parametrize("name", ["C:", "CON", "NUL.txt", "trailing.", "trailing ", "back\\slash"])
def test_provider_rejects_invalid_windows_path_components(tmp_path, name):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    invalid = Directory(name, parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    with pytest.raises(ValueError):
        provider.resolve(invalid)


@pytest.mark.skipif(__import__("os").name != "posix", reason="POSIX-specific path semantics")
@pytest.mark.parametrize("name", ["C:", "CON", "NUL.txt", "trailing.", "trailing ", "back\\slash"])
def test_provider_accepts_valid_posix_path_components(tmp_path, name):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    resource = File(name, parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    target = provider.create(resource)

    assert target.name == name
    assert target.is_file()
    assert provider.exists(resource)
    assert provider.delete(resource)


@pytest.mark.skipif(__import__("os").name != "posix", reason="descriptor-relative provider is POSIX-specific")
def test_posix_move_does_not_replace_destination_created_after_preflight(
    tmp_path, monkeypatch
):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    source = File("source", parent=model)
    destination = Directory("destination", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    if provider.path_anchoring is not PathAnchoring.DESCRIPTOR_RELATIVE or sys.platform != "linux":
        pytest.skip("requires the Linux descriptor-relative provider")

    (root / "source").write_text("source-data")
    (root / "destination").mkdir()
    original = provider._rename_noreplace

    def create_destination_then_rename(
        source_name, target_name, *, source_parent_fd, destination_parent_fd
    ):
        (root / "destination" / target_name).write_text("concurrent-data")
        return original(
            source_name,
            target_name,
            source_parent_fd=source_parent_fd,
            destination_parent_fd=destination_parent_fd,
        )

    monkeypatch.setattr(
        provider, "_rename_noreplace", create_destination_then_rename
    )
    with pytest.raises(FileExistsError):
        provider.move(source, destination, "source")

    assert (root / "source").read_text() == "source-data"
    assert (root / "destination" / "source").read_text() == "concurrent-data"


@pytest.mark.skipif(__import__("os").name != "posix", reason="descriptor-relative provider is POSIX-specific")
def test_posix_provider_uses_a_pinned_directory_descriptor(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    provider = FilesystemProvider(root, resource_root=model)
    try:
        assert provider.path_anchoring is PathAnchoring.DESCRIPTOR_RELATIVE
        item = File("payload", extension="bin", parent=model)
        provider.create(item)
        assert provider.exists(item)
        assert provider.delete(item)
    finally:
        provider.close()


@pytest.mark.skipif(__import__("os").name != "posix", reason="descriptor-relative provider is POSIX-specific")
def test_posix_create_refuses_a_symlink_at_the_final_component(tmp_path):
    root = tmp_path / "sandbox"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.write_text("protected")
    model = Directory("root")
    item = File("payload", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    try:
        (root / "payload").symlink_to(outside)
        with pytest.raises((FileExistsError, ValueError)):
            provider.create(item)
        assert outside.read_text() == "protected"
    finally:
        provider.close()


@pytest.mark.skipif(__import__("os").name != "posix", reason="descriptor-relative provider is POSIX-specific")
def test_posix_delete_refuses_a_symlink_at_the_final_component(tmp_path):
    root = tmp_path / "sandbox"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.write_text("protected")
    model = Directory("root")
    item = File("payload", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    try:
        (root / "payload").symlink_to(outside)
        with pytest.raises(ValueError, match="symbolic link"):
            provider.delete(item)
        assert outside.read_text() == "protected"
    finally:
        provider.close()


def test_provider_context_manager_releases_its_root_descriptor(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    provider = FilesystemProvider(root, resource_root=model)
    if provider.path_anchoring is PathAnchoring.DESCRIPTOR_RELATIVE:
        descriptor = provider._root_fd
        with provider:
            assert provider._root_fd == descriptor
        assert provider._root_fd is None


@pytest.mark.skipif(__import__("os").name != "posix", reason="descriptor-relative provider is POSIX-specific")
def test_closed_descriptor_provider_fails_closed(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    item = File("payload", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    provider.close()

    with pytest.raises(RuntimeError, match="closed"):
        provider.exists(item)


@pytest.mark.skipif(__import__("os").name != "posix", reason="descriptor-relative provider is POSIX-specific")
def test_posix_create_refuses_symlinked_parent_directory(tmp_path):
    root = tmp_path / "sandbox"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    model = Directory("root")
    linked = Directory("linked", parent=model)
    item = File("payload", parent=linked)
    provider = FilesystemProvider(root, resource_root=model)
    try:
        (root / "linked").symlink_to(outside, target_is_directory=True)
        with pytest.raises(OSError):
            provider.create(item)
        assert not (outside / "payload").exists()
    finally:
        provider.close()


def test_purge_removes_nested_unmodeled_contents_without_touching_siblings(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    folder = Directory("docs", parent=model)
    nested = Directory("nested", parent=folder)
    item = File("report", extension="txt", parent=nested)
    sibling = File("keep", extension="txt", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    try:
        create(model, provider=provider, recursive_children=True)
        (root / "docs" / "nested" / "untracked.bin").write_bytes(b"untracked")
        assert provider.purge(folder)
        assert not (root / "docs").exists()
        assert (root / "keep.txt").is_file()
        assert provider.exists(sibling)
    finally:
        provider.close()


@pytest.mark.skipif(__import__("os").name != "posix", reason="descriptor-relative provider is POSIX-specific")
def test_posix_create_blocks_symlink_inserted_after_parent_resolution(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.write_text("protected")
    model = Directory("root")
    item = File("payload", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    original_open_parent = provider._open_parent_fd

    def insert_symlink(relative):
        parent_fd, name = original_open_parent(relative)
        (root / name).symlink_to(outside)
        return parent_fd, name

    monkeypatch.setattr(provider, "_open_parent_fd", insert_symlink)
    try:
        with pytest.raises((FileExistsError, ValueError)):
            provider.create(item)
        assert outside.read_text() == "protected"
    finally:
        provider.close()

@pytest.mark.skipif(__import__("os").name != "posix", reason="POSIX supports trailing-dot filenames")
def test_provider_operates_on_materialized_trailing_dot_file(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    physical_file = root / "report."
    physical_file.touch()
    model = Directory("root")
    resource = resource_from_path(physical_file, parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    assert isinstance(resource, File)
    assert resource.filename() == "report."
    assert provider.exists(resource)
    assert provider.delete(resource)
    assert provider.create(resource) == physical_file
    assert provider.exists(resource)
    assert provider.delete(resource)


@pytest.mark.parametrize("operation", ["create", "delete", "purge"])
def test_path_based_operations_reject_symlinked_ancestors(tmp_path, monkeypatch, operation):
    root = tmp_path / "sandbox"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    protected = outside / "secret"
    protected.write_text("protected")
    model = Directory("root")
    linked = Directory("linked", parent=model)
    provider = FilesystemProvider(root, resource_root=model)

    # Exercise the Windows-style path-based fallback on every CI platform.
    monkeypatch.setattr(provider, "_descriptor_mode", False)
    (root / "linked").symlink_to(outside, target_is_directory=True)

    try:
        if operation == "create":
            resource = File("created", parent=linked)
            with pytest.raises(ValueError, match="symbolic links and reparse points"):
                provider.create(resource)
            assert not (outside / "created").exists()
        elif operation == "delete":
            resource = File("secret", parent=linked)
            with pytest.raises(ValueError, match="symbolic links and reparse points"):
                provider.delete(resource)
            assert protected.read_text() == "protected"
        else:
            with pytest.raises(ValueError, match="symbolic links and reparse points"):
                provider.purge(linked)
            assert protected.read_text() == "protected"
    finally:
        provider.close()


@pytest.mark.parametrize("operation", ["create", "delete", "purge"])
def test_path_based_operations_reject_reparse_point_ancestors(
    tmp_path, monkeypatch, operation
):
    root = tmp_path / "sandbox"
    root.mkdir()
    physical_parent = root / "parent"
    physical_parent.mkdir()
    model = Directory("root")
    parent = Directory("parent", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    # Force the path-based implementation so this regression also exercises
    # the Windows fallback on POSIX CI hosts.
    provider.close()
    provider._descriptor_mode = False

    if operation == "purge":
        target = Directory("target", parent=parent)
        (physical_parent / "target").mkdir()
    else:
        target = File("payload", parent=parent)
        if operation == "delete":
            (physical_parent / "payload").write_text("protected", encoding="utf-8")

    original_lstat = Path.lstat
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

    def fake_lstat(path):
        if path == physical_parent:
            return SimpleNamespace(
                st_mode=stat.S_IFDIR | 0o755,
                st_file_attributes=reparse_flag,
            )
        return original_lstat(path)

    monkeypatch.setattr(Path, "lstat", fake_lstat)

    with pytest.raises(ValueError, match="reparse points"):
        if operation == "create":
            provider.create(target)
        elif operation == "delete":
            provider.delete(target)
        else:
            provider.purge(target)

    if operation == "create":
        assert not (physical_parent / "payload").exists()
    elif operation == "delete":
        assert (physical_parent / "payload").read_text(encoding="utf-8") == "protected"
    else:
        assert (physical_parent / "target").is_dir()


@pytest.mark.parametrize("operation", ["create", "delete", "purge"])
@pytest.mark.parametrize("root_attack", ["reparse", "replacement"])
def test_path_based_operations_reject_replaced_configured_root(
    tmp_path, monkeypatch, operation, root_attack
):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    folder = Directory("folder", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    provider.close()
    provider._descriptor_mode = False

    if operation == "create":
        resource = File("payload", parent=folder)
    elif operation == "delete":
        (root / "folder").mkdir()
        (root / "folder" / "payload").write_text("protected", encoding="utf-8")
        resource = File("payload", parent=folder)
    else:
        (root / "folder").mkdir()
        (root / "folder" / "keep").write_text("protected", encoding="utf-8")
        resource = folder

    original_lstat = Path.lstat
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    original_root_info = root.lstat()

    def fake_lstat(path):
        if path == root:
            if root_attack == "reparse":
                return SimpleNamespace(
                    st_mode=original_root_info.st_mode,
                    st_dev=original_root_info.st_dev,
                    st_ino=original_root_info.st_ino,
                    st_file_attributes=reparse_flag,
                )
            return SimpleNamespace(
                st_mode=original_root_info.st_mode,
                st_dev=original_root_info.st_dev,
                st_ino=original_root_info.st_ino + 1,
                st_file_attributes=0,
            )
        return original_lstat(path)

    monkeypatch.setattr(Path, "lstat", fake_lstat)

    with pytest.raises(ValueError, match="reparse point|was replaced"):
        if operation == "create":
            provider.create(resource)
        elif operation == "delete":
            provider.delete(resource)
        else:
            provider.purge(resource)

    if operation == "create":
        assert not (root / "folder" / "payload").exists()
    elif operation == "delete":
        assert (root / "folder" / "payload").read_text(encoding="utf-8") == "protected"
    else:
        assert (root / "folder" / "keep").read_text(encoding="utf-8") == "protected"


def test_path_based_profile_fails_closed_without_stable_root_identity(
    tmp_path, monkeypatch
):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    provider = FilesystemProvider(root, resource_root=model)
    provider.close()
    provider._descriptor_mode = False

    original_root_info = root.lstat()
    provider._root_identity = (original_root_info.st_dev, 0)
    original_lstat = Path.lstat

    def fake_lstat(path):
        if path == root:
            return SimpleNamespace(
                st_mode=original_root_info.st_mode,
                st_dev=original_root_info.st_dev,
                st_ino=0,
                st_file_attributes=0,
            )
        return original_lstat(path)

    monkeypatch.setattr(Path, "lstat", fake_lstat)

    with pytest.raises(ValueError, match="no stable file identity"):
        provider.profile(model)


def test_provider_rejects_root_replacement_during_initialization(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    replacement = tmp_path / "replacement"
    root.mkdir()
    replacement.mkdir()
    model = Directory("root")
    original_resolve = Path.resolve

    def replace_during_resolution(path, *args, **kwargs):
        if path == root:
            return replacement
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", replace_during_resolution)

    with pytest.raises(ValueError, match="changed during provider initialization"):
        FilesystemProvider(root, resource_root=model)


@pytest.mark.skipif(__import__("os").name != "posix", reason="POSIX quarantine semantics")
def test_delete_tree_preserves_same_type_replacement_during_removal(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    folder = Directory("docs", parent=model)
    item = File("report", extension="txt", parent=folder)
    provider = FilesystemProvider(root, resource_root=model)
    if provider.path_anchoring is not PathAnchoring.DESCRIPTOR_RELATIVE or sys.platform != "linux":
        pytest.skip("requires Linux renameat2 quarantine support")
    try:
        create(folder, provider=provider, recursive_children=True)
        target = root / "docs" / "report.txt"
        original = provider._rename_noreplace
        replaced = False

        def replace_before_quarantine(source_name, target_name, *, source_parent_fd, destination_parent_fd):
            nonlocal replaced
            if source_name == "report.txt" and not replaced:
                target.unlink()
                target.write_text("replacement", encoding="utf-8")
                replaced = True
            return original(
                source_name, target_name,
                source_parent_fd=source_parent_fd,
                destination_parent_fd=destination_parent_fd,
            )

        monkeypatch.setattr(provider, "_rename_noreplace", replace_before_quarantine)
        with pytest.raises(OSError, match="identity changed"):
            provider.delete_tree(folder)
        assert target.read_text(encoding="utf-8") == "replacement"
    finally:
        provider.close()


@pytest.mark.skipif(__import__("os").name != "posix", reason="POSIX quarantine semantics")
def test_purge_preserves_same_type_replacement_during_removal(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    folder = Directory("docs", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    if provider.path_anchoring is not PathAnchoring.DESCRIPTOR_RELATIVE or sys.platform != "linux":
        pytest.skip("requires Linux renameat2 quarantine support")
    try:
        create(folder, provider=provider)
        target = root / "docs" / "payload"
        target.write_text("original", encoding="utf-8")
        original = provider._rename_noreplace
        replaced = False

        def replace_before_quarantine(source_name, target_name, *, source_parent_fd, destination_parent_fd):
            nonlocal replaced
            if source_name == "payload" and not replaced:
                target.unlink()
                target.write_text("replacement", encoding="utf-8")
                replaced = True
            return original(
                source_name, target_name,
                source_parent_fd=source_parent_fd,
                destination_parent_fd=destination_parent_fd,
            )

        monkeypatch.setattr(provider, "_rename_noreplace", replace_before_quarantine)
        with pytest.raises(OSError, match="identity changed"):
            provider.purge(folder)
        assert target.read_text(encoding="utf-8") == "replacement"
    finally:
        provider.close()


@pytest.mark.skipif(__import__("os").name != "posix", reason="Linux quarantine semantics")
def test_delete_preserves_same_type_replacement(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    item = File("payload", parent=model)
    provider = FilesystemProvider(root, resource_root=model)
    if provider.path_anchoring is not PathAnchoring.DESCRIPTOR_RELATIVE or sys.platform != "linux":
        pytest.skip("requires Linux renameat2 quarantine support")
    try:
        (root / "payload").write_text("original", encoding="utf-8")
        original = provider._rename_noreplace

        def replace_before_quarantine(source_name, target_name, *, source_parent_fd, destination_parent_fd):
            if source_name == "payload":
                (root / "payload").unlink()
                (root / "payload").write_text("replacement", encoding="utf-8")
            return original(
                source_name, target_name,
                source_parent_fd=source_parent_fd,
                destination_parent_fd=destination_parent_fd,
            )

        monkeypatch.setattr(provider, "_rename_noreplace", replace_before_quarantine)
        with pytest.raises(OSError, match="identity changed"):
            provider.delete(item)
        assert (root / "payload").read_text(encoding="utf-8") == "replacement"
    finally:
        provider.close()


@pytest.mark.skipif(__import__("os").name != "posix", reason="Linux quarantine semantics")
def test_delete_tree_preserves_replacement_directory_and_descendants(tmp_path, monkeypatch):
    root = tmp_path / "sandbox"
    root.mkdir()
    model = Directory("root")
    folder = Directory("docs", parent=model)
    item = File("old", parent=folder)
    provider = FilesystemProvider(root, resource_root=model)
    if provider.path_anchoring is not PathAnchoring.DESCRIPTOR_RELATIVE or sys.platform != "linux":
        pytest.skip("requires Linux renameat2 quarantine support")
    try:
        create(folder, provider=provider, recursive_children=True)
        target = root / "docs"
        original = provider._rename_noreplace
        replaced = False

        def replace_before_quarantine(source_name, target_name, *, source_parent_fd, destination_parent_fd):
            nonlocal replaced
            if source_name == "docs" and not replaced:
                target.rmdir()
                target.mkdir()
                (target / "new").write_text("replacement-child", encoding="utf-8")
                replaced = True
            return original(
                source_name, target_name,
                source_parent_fd=source_parent_fd,
                destination_parent_fd=destination_parent_fd,
            )

        monkeypatch.setattr(provider, "_rename_noreplace", replace_before_quarantine)
        with pytest.raises(OSError, match="identity changed"):
            provider.delete_tree(folder)
        assert (target / "new").read_text(encoding="utf-8") == "replacement-child"
    finally:
        provider.close()
