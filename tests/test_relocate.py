import os

import pytest

from fsresourcetree import Directory, FSResourceTree, File, FilesystemProvider, PathAnchoring
from fsresourcetree.operations import copy, move, rename


def test_rename_preserves_identity_and_updates_physical_name(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "before.txt").write_text("opaque payload")
    root = Directory("root")
    item = File("before", extension="txt", parent=root)
    tree = FSResourceTree(roots=[root])
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        uid = item.uid
        rename(item, "after", provider=provider)
        assert item.uid == uid
        assert item.name == "after"
        assert not (physical / "before.txt").exists()
        assert (physical / "after.txt").read_text() == "opaque payload"
        assert tree.get(uid) is item
    finally:
        provider.close()


def test_move_preserves_identity_and_updates_parent_and_index(tmp_path):
    physical = tmp_path / "root"
    (physical / "left").mkdir(parents=True)
    (physical / "right").mkdir()
    (physical / "left" / "item.txt").touch()
    root = Directory("root")
    left = Directory("left", parent=root)
    right = Directory("right", parent=root)
    item = File("item", extension="txt", parent=left)
    tree = FSResourceTree(roots=[root])
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        uid = item.uid
        move(item, right, provider=provider)
        assert item.uid == uid
        assert item.parent is right
        assert left.find("item") is None
        assert right.find("item") is item
        assert tree.get(uid) is item
        assert (physical / "right" / "item.txt").exists()
        assert not (physical / "left" / "item.txt").exists()
    finally:
        provider.close()


def test_copy_file_creates_new_identity_and_preserves_source(tmp_path):
    physical = tmp_path / "root"
    (physical / "source").mkdir(parents=True)
    (physical / "destination").mkdir()
    (physical / "source" / "data.bin").write_bytes(b"payload")
    root = Directory("root")
    source_dir = Directory("source", parent=root)
    destination = Directory("destination", parent=root)
    source = File("data", extension="bin", parent=source_dir, data={"model": "payload"})
    tree = FSResourceTree(roots=[root])
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        duplicate = copy(source, destination, provider=provider, new_name="copy")
        assert isinstance(duplicate, File)
        assert duplicate.uid != source.uid
        assert duplicate.data == source.data
        assert duplicate.data is source.data
        assert duplicate.parent is destination
        assert (physical / "source" / "data.bin").read_bytes() == b"payload"
        assert (physical / "destination" / "copy.bin").read_bytes() == b"payload"
        assert tree.get(duplicate.uid) is duplicate
    finally:
        provider.close()


def test_copy_directory_copies_only_modeled_subtree(tmp_path):
    physical = tmp_path / "root"
    (physical / "source" / "nested").mkdir(parents=True)
    (physical / "source" / "nested" / "data.txt").write_text("hello")
    (physical / "destination").mkdir()
    root = Directory("root")
    source = Directory("source", parent=root)
    nested = Directory("nested", parent=source)
    File("data", extension="txt", parent=nested)
    destination = Directory("destination", parent=root)
    tree = FSResourceTree(roots=[root])
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        duplicate = copy(source, destination, provider=provider)
        assert isinstance(duplicate, Directory)
        assert duplicate.uid != source.uid
        assert isinstance(duplicate.find("nested"), Directory)
        assert (physical / "destination" / "source" / "nested" / "data.txt").read_text() == "hello"
        assert tree.get(duplicate.uid) is duplicate
    finally:
        provider.close()


def test_copy_refuses_existing_destination_without_overwrite(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    (physical / "source.txt").touch()
    (physical / "target.txt").touch()
    root = Directory("root")
    source = File("source", extension="txt", parent=root)
    File("target", extension="txt", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        with pytest.raises(FileExistsError):
            copy(source, root, provider=provider, new_name="target")
    finally:
        provider.close()


def test_move_refuses_descendant_and_root(tmp_path):
    physical = tmp_path / "root"
    (physical / "parent" / "child").mkdir(parents=True)
    root = Directory("root")
    parent = Directory("parent", parent=root)
    child = Directory("child", parent=parent)
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        with pytest.raises(ValueError, match="descendants"):
            move(parent, child, provider=provider)
        with pytest.raises(PermissionError):
            rename(root, "other", provider=provider)
    finally:
        provider.close()


def test_copy_does_not_remove_preexisting_physical_directory_on_conflict(tmp_path):
    physical = tmp_path / "root"
    (physical / "source").mkdir(parents=True)
    (physical / "destination" / "source").mkdir(parents=True)
    (physical / "destination" / "source" / "keep.txt").write_text("keep")
    root = Directory("root")
    source = Directory("source", parent=root)
    destination = Directory("destination", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        with pytest.raises(FileExistsError):
            copy(source, destination, provider=provider)
        assert (physical / "destination" / "source" / "keep.txt").read_text() == "keep"
        assert destination.find("source") is None
    finally:
        provider.close()


def test_copy_rejects_directory_into_its_descendant(tmp_path):
    physical = tmp_path / "root"
    (physical / "source" / "nested").mkdir(parents=True)
    root = Directory("root")
    source = Directory("source", parent=root)
    nested = Directory("nested", parent=source)
    provider = FilesystemProvider(physical, resource_root=root)
    try:
        with pytest.raises(ValueError, match="descendants"):
            copy(source, nested, provider=provider)
    finally:
        provider.close()



@pytest.mark.skipif(os.name != "posix", reason="FIFO entries are POSIX-specific")
def test_copy_file_rejects_fifo_without_blocking(tmp_path, monkeypatch):
    physical = tmp_path / "root"
    (physical / "source").mkdir(parents=True)
    (physical / "destination").mkdir()
    os.mkfifo(physical / "source" / "pipe")

    root = Directory("root")
    source_dir = Directory("source", parent=root)
    destination = Directory("destination", parent=root)
    source = File("pipe", parent=source_dir)
    provider = FilesystemProvider(physical, resource_root=root)
    original_open = os.open
    source_open_flags = []

    def guarded_open(path, flags, *args, **kwargs):
        if path == "pipe" and kwargs.get("dir_fd") is not None:
            source_open_flags.append(flags)
            assert flags & os.O_NONBLOCK, "FIFO source must be opened non-blocking"
        return original_open(path, flags, *args, **kwargs)

    try:
        monkeypatch.setattr(os, "open", guarded_open)
        with pytest.raises(ValueError, match="only regular files"):
            provider.copy_file(source, destination, "copy")
        assert source_open_flags
        assert not (physical / "destination" / "copy").exists()
    finally:
        provider.close()



@pytest.mark.skipif(os.name != "posix", reason="descriptor-relative copy race is POSIX-specific")
def test_copy_failure_does_not_unlink_replacement_destination(tmp_path, monkeypatch):
    physical = tmp_path / "root"
    (physical / "source").mkdir(parents=True)
    (physical / "destination").mkdir()
    (physical / "source" / "data.bin").write_bytes(b"source-data")

    root = Directory("root")
    source_dir = Directory("source", parent=root)
    destination = Directory("destination", parent=root)
    source = File("data", extension="bin", parent=source_dir)
    provider = FilesystemProvider(physical, resource_root=root)
    original_read = os.read
    replacement = physical / "destination" / "copy.bin"

    def replace_destination_then_fail(fd, size):
        replacement.unlink()
        replacement.write_bytes(b"concurrent-replacement")
        raise OSError("injected copy failure")

    try:
        monkeypatch.setattr(os, "read", replace_destination_then_fail)
        with pytest.raises(OSError, match="injected copy failure"):
            provider.copy_file(source, destination, "copy")
        assert replacement.read_bytes() == b"concurrent-replacement"
    finally:
        monkeypatch.setattr(os, "read", original_read)
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="Linux identity-bound rollback")
def test_copy_rollback_preserves_replacement_destination(tmp_path, monkeypatch):
    physical = tmp_path / "root"
    (physical / "source").mkdir(parents=True)
    (physical / "destination").mkdir()
    (physical / "source" / "data.bin").write_bytes(b"original")
    root = Directory("root")
    source = Directory("source", parent=root)
    File("data", extension="bin", parent=source)
    destination = Directory("destination", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    if provider.path_anchoring is not PathAnchoring.DESCRIPTOR_RELATIVE:
        pytest.skip("requires descriptor-relative provider")
    target = physical / "destination" / "source" / "data.bin"
    original_copy_file = provider.copy_file

    def replace_after_copy(source_file, destination_dir, new_name):
        result = original_copy_file(source_file, destination_dir, new_name)
        target.unlink()
        target.write_bytes(b"concurrent-replacement")
        raise OSError("injected failure after destination replacement")

    try:
        monkeypatch.setattr(provider, "copy_file", replace_after_copy)
        with pytest.raises(OSError, match="rollback was incomplete"):
            copy(source, destination, provider=provider)
        assert target.read_bytes() == b"concurrent-replacement"
        assert destination.find("source") is None
    finally:
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="Linux identity-bound rollback")
def test_copy_rollback_removes_its_own_partial_destination(tmp_path, monkeypatch):
    physical = tmp_path / "root"
    (physical / "source").mkdir(parents=True)
    (physical / "destination").mkdir()
    (physical / "source" / "data.bin").write_bytes(b"original")
    root = Directory("root")
    source = Directory("source", parent=root)
    File("data", extension="bin", parent=source)
    destination = Directory("destination", parent=root)
    provider = FilesystemProvider(physical, resource_root=root)
    if provider.path_anchoring is not PathAnchoring.DESCRIPTOR_RELATIVE:
        pytest.skip("requires descriptor-relative provider")
    original_read = os.read
    target = physical / "destination" / "source" / "data.bin"

    def fail_during_copy(fd, size):
        raise OSError("injected read failure")

    try:
        monkeypatch.setattr(os, "read", fail_during_copy)
        with pytest.raises(OSError, match="injected read failure"):
            copy(source, destination, provider=provider)
        assert not target.exists()
        assert destination.find("source") is None
    finally:
        monkeypatch.setattr(os, "read", original_read)
        provider.close()
