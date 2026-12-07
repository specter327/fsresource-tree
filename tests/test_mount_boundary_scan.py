import os
import shutil
import subprocess
import sys
from dataclasses import FrozenInstanceError

import pytest

from fsresourcetree import Directory, FilesystemProvider, MountBoundary
from fsresourcetree.providers.scan import (
    DirectoryEntryObservation,
    DirectoryScanObservation,
)
from fsresourcetree.operations import scan


@pytest.mark.skipif(os.name != "posix", reason="descriptor mount IDs require POSIX")
def test_scan_reports_mount_boundary_from_parent_and_child_descriptors(
    tmp_path, monkeypatch
):
    root_path = tmp_path / "root"
    child_path = root_path / "mounted"
    child_path.mkdir(parents=True)
    (child_path / "inside.txt").touch()
    root = Directory("root")
    child = Directory("mounted", parent=root)
    provider = FilesystemProvider(root_path, resource_root=root)

    root_inode = os.fstat(provider._root_fd).st_ino
    child_inode = child_path.stat().st_ino
    assert root_path.stat().st_dev == child_path.stat().st_dev

    def mount_id_for_descriptor(descriptor):
        inode = os.fstat(descriptor).st_ino
        if inode == root_inode:
            return 101
        if inode == child_inode:
            return 202
        return None

    monkeypatch.setattr(provider, "_filesystem_mount_id", mount_id_for_descriptor)
    try:
        result = scan(root, provider=provider, recursive=True)
        assert result.mount_boundaries == (
            MountBoundary(child, parent_mount_id=101, child_mount_id=202),
        )
        assert result.mount_boundaries[0].directory is child
        assert root.find("mounted") is child
        assert child.find("inside") is not None
    finally:
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="descriptor mount IDs require POSIX")
@pytest.mark.parametrize(
    "parent_id,child_id",
    [(101, 101), (None, 202), (101, None), (None, None)],
)
def test_scan_omits_boundary_when_mount_ids_are_equal_or_unavailable(
    tmp_path, monkeypatch, parent_id, child_id
):
    root_path = tmp_path / "root"
    child_path = root_path / "child"
    child_path.mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    root_inode = os.fstat(provider._root_fd).st_ino
    child_inode = child_path.stat().st_ino

    def mount_id_for_descriptor(descriptor):
        inode = os.fstat(descriptor).st_ino
        return parent_id if inode == root_inode else child_id if inode == child_inode else None

    monkeypatch.setattr(provider, "_filesystem_mount_id", mount_id_for_descriptor)
    try:
        result = scan(root, provider=provider, recursive=False)
        assert result.mount_boundaries == ()
        assert root.find("child") is not None
    finally:
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="descriptor mount IDs require POSIX")
def test_excluded_directory_does_not_produce_mount_boundary(tmp_path, monkeypatch):
    root_path = tmp_path / "root"
    (root_path / "excluded").mkdir(parents=True)
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    monkeypatch.setattr(provider, "_filesystem_mount_id", lambda descriptor: 10)
    try:
        result = scan(root, provider=provider, excluded_names={"excluded"})
        assert result.mount_boundaries == ()
        assert root.find("excluded") is None
    finally:
        provider.close()


def test_scan_observation_records_are_immutable_and_validate_mount_ids(tmp_path):
    info = (tmp_path / "entry").stat() if (tmp_path / "entry").exists() else None
    if info is None:
        entry_path = tmp_path / "entry"
        entry_path.touch()
        info = entry_path.stat()
    entry = DirectoryEntryObservation("entry", info, child_mount_id=7)
    observation = DirectoryScanObservation( parent_mount_id=6, entries=[entry])

    assert observation.entries == (entry,)
    with pytest.raises(FrozenInstanceError):
        entry.child_mount_id = 8
    with pytest.raises(ValueError, match="non-negative"):
        DirectoryScanObservation(parent_mount_id=-1, entries=())
    with pytest.raises(ValueError, match="non-negative"):
        DirectoryEntryObservation("entry", info, child_mount_id=True)


def test_mount_boundary_rejects_equal_mount_ids():
    directory = Directory("mounted")
    with pytest.raises(ValueError, match="different mount IDs"):
        MountBoundary(directory, parent_mount_id=4, child_mount_id=4)



@pytest.mark.skipif(sys.platform != "linux", reason="Linux bind-mount integration test")
def test_linux_bind_mount_is_reported_even_when_device_id_is_unchanged(tmp_path):
    mount = shutil.which("mount")
    umount = shutil.which("umount")
    if mount is None or umount is None:
        pytest.skip("mount and umount utilities are unavailable")

    root_path = tmp_path / "root"
    source = root_path / "source"
    target = root_path / "mounted"
    source.mkdir(parents=True)
    target.mkdir()
    (source / "payload.txt").touch()

    mounted = subprocess.run(
        [mount, "--bind", str(source), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if mounted.returncode != 0:
        pytest.skip(f"bind mounts are unavailable: {mounted.stderr.strip()}")

    root = Directory("root")
    provider = None
    try:
        provider = FilesystemProvider(root_path, resource_root=root)
        result = scan(root, provider=provider, recursive=False)
        assert source.stat().st_dev == target.stat().st_dev
        assert len(result.mount_boundaries) == 1
        boundary = result.mount_boundaries[0]
        assert boundary.directory is root.find("mounted")
        assert boundary.parent_mount_id != boundary.child_mount_id
    finally:
        if provider is not None:
            provider.close()
        subprocess.run([umount, str(target)], check=True, capture_output=True)
