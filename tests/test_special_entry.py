import json
import os
import socket
import stat
from types import SimpleNamespace

import pytest

from fsresourcetree import (
    Directory,
    FSResourceTree,
    FieldPredicate,
    SCHEMA_VERSION,
    SPECIAL_ENTRY_SCHEMA_VERSION,
    SpecialEntry,
    SpecialEntryKind,
    filesystem_to_dict,
    filesystem_to_json,
    query_resources,
    scan,
)
from fsresourcetree.renderers import mermaid, text_tree
from fsresourcetree.providers import (
    DirectoryEntryObservation,
    DirectoryScanObservation,
    FilesystemProvider,
)


def _special_filesystem(tmp_path):
    root_path = tmp_path / "root"
    root_path.mkdir()
    fifo_path = root_path / "pipe"
    os.mkfifo(fifo_path)
    # AF_UNIX pathname limits are commonly ~108 bytes. Termux pytest paths
    # can exceed that limit, so bind a short relative name from inside root.
    socket_path = root_path / "s"
    endpoint = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous_directory = os.getcwd()
    try:
        os.chdir(root_path)
        endpoint.bind("s")
    finally:
        os.chdir(previous_directory)
    return root_path, fifo_path, socket_path, endpoint


def test_special_entry_constructor_validates_kind_and_device_numbers():
    fifo = SpecialEntry("pipe", SpecialEntryKind.FIFO)
    socket_entry = SpecialEntry("socket", SpecialEntryKind.SOCKET)
    character = SpecialEntry(
        "tty", SpecialEntryKind.CHARACTER_DEVICE, device_major=4, device_minor=1
    )

    assert fifo.kind is SpecialEntryKind.FIFO
    assert socket_entry.device_major is None
    assert (character.device_major, character.device_minor) == (4, 1)

    with pytest.raises(TypeError, match="SpecialEntryKind"):
        SpecialEntry("pipe", "fifo")
    with pytest.raises(ValueError, match="device_major"):
        SpecialEntry("device", SpecialEntryKind.BLOCK_DEVICE, device_major=True, device_minor=0)
    with pytest.raises(ValueError, match="only valid"):
        SpecialEntry("pipe", SpecialEntryKind.FIFO, device_major=0, device_minor=0)
    with pytest.raises(ValueError, match="device_minor"):
        SpecialEntry("device", SpecialEntryKind.CHARACTER_DEVICE, device_major=1)


@pytest.mark.skipif(os.name != "posix", reason="POSIX special-entry classification")
def test_scan_skips_special_entries_by_default(tmp_path):
    root_path, _, _, endpoint = _special_filesystem(tmp_path)
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    try:
        result = scan(root, provider=provider)
        assert result.discovered == ()
        assert result.count == 0
        assert set(result.skipped) == {
            (str(root_path / "pipe"), "unsupported filesystem entry type"),
            (str(root_path / "s"), "unsupported filesystem entry type"),
        }
        assert root.children == ()
    finally:
        endpoint.close()
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX special-entry classification")
def test_scan_accepts_and_reuses_fifo_and_socket_without_traversing_them(tmp_path):
    root_path, fifo_path, socket_path, endpoint = _special_filesystem(tmp_path)
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    try:
        first = scan(root, provider=provider, special_entry_policy="accept")
        assert len(first.discovered) == 2
        by_name = {item.name: item for item in first.discovered}
        assert by_name["pipe"].kind is SpecialEntryKind.FIFO
        assert by_name["s"].kind is SpecialEntryKind.SOCKET
        assert all(item.parent is root for item in first.discovered)
        assert len({item.uid for item in first.discovered}) == 2

        second = scan(root, provider=provider, special_entry_policy="accept")
        assert second.discovered == ()
        assert set(second.reused) == set(first.discovered)
        assert root.find("pipe") is by_name["pipe"]
    finally:
        endpoint.close()
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX special-entry classification")
def test_scan_special_entry_policy_raise_and_exclusions(tmp_path):
    root_path, _, _, endpoint = _special_filesystem(tmp_path)
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    try:
        with pytest.raises(ValueError, match="POSIX special entry"):
            scan(root, provider=provider, special_entry_policy="raise")

        observed = []
        result = scan(
            root,
            provider=provider,
            special_entry_policy="accept",
            excluded_names={"pipe"},
            exclude=lambda name, is_directory: observed.append((name, is_directory)) or False,
        )
        assert [item.name for item in result.discovered] == ["s"]
        assert observed == [("s", False)]
        assert result.skipped == ((str(root_path / "pipe"), "excluded by scan policy"),)

        callback_result = scan(
            root,
            provider=provider,
            special_entry_policy="accept",
            exclude=lambda name, is_directory: name == "s",
        )
        assert [item.name for item in callback_result.discovered] == ["pipe"]
        assert callback_result.skipped == (
            (str(root_path / "s"), "excluded by scan policy"),
        )
    finally:
        endpoint.close()
        provider.close()



@pytest.mark.skipif(os.name != "posix", reason="POSIX device-number semantics")
@pytest.mark.parametrize(
    ("mode", "kind", "major", "minor"),
    [
        (stat.S_IFCHR, SpecialEntryKind.CHARACTER_DEVICE, 4, 7),
        (stat.S_IFBLK, SpecialEntryKind.BLOCK_DEVICE, 8, 2),
    ],
)
def test_scan_extracts_device_numbers_from_the_same_no_follow_observation(
    tmp_path, monkeypatch, mode, kind, major, minor
):
    root_path = tmp_path / "root"
    root_path.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    info = SimpleNamespace(st_mode=mode | 0o600, st_rdev=os.makedev(major, minor))
    observation = DirectoryScanObservation(
        parent_mount_id=None,
        entries=(DirectoryEntryObservation(name="device", info=info),),
    )
    monkeypatch.setattr(provider, "scan_entries", lambda directory: observation)
    try:
        result = scan(root, provider=provider, special_entry_policy="accept")
        assert len(result.discovered) == 1
        entry = result.discovered[0]
        assert entry.kind is kind
        assert (entry.device_major, entry.device_minor) == (major, minor)
    finally:
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX unknown-mode policy")
@pytest.mark.parametrize("policy", ["skip", "raise"])
def test_scan_does_not_coerce_unknown_posix_modes(tmp_path, monkeypatch, policy):
    root_path = tmp_path / "root"
    root_path.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    info = SimpleNamespace(st_mode=0)
    observation = DirectoryScanObservation(
        parent_mount_id=None,
        entries=(DirectoryEntryObservation(name="unknown", info=info),),
    )
    monkeypatch.setattr(provider, "scan_entries", lambda directory: observation)
    try:
        if policy == "raise":
            with pytest.raises(ValueError, match="unsupported POSIX special entry type"):
                scan(root, provider=provider, special_entry_policy=policy)
        else:
            result = scan(root, provider=provider, special_entry_policy=policy)
            assert result.discovered == ()
            assert result.skipped == (
                (str(root_path / "unknown"), "unsupported filesystem entry type"),
            )
        assert root.children == ()
    finally:
        provider.close()


def test_scan_does_not_map_posix_modes_to_special_kinds_off_posix(
    tmp_path, monkeypatch
):
    from importlib import import_module

    scan_module = import_module("fsresourcetree.operations.scan")
    root_path = tmp_path / "root"
    root_path.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    info = SimpleNamespace(st_mode=stat.S_IFIFO | 0o600)
    observation = DirectoryScanObservation(
        parent_mount_id=None,
        entries=(DirectoryEntryObservation(name="native-entry", info=info),),
    )
    monkeypatch.setattr(provider, "scan_entries", lambda directory: observation)
    monkeypatch.setattr(scan_module, "_is_posix_platform", lambda: False)
    try:
        result = scan(root, provider=provider, special_entry_policy="accept")
        assert result.discovered == ()
        assert result.skipped == (
            (
                str(root_path / "native-entry"),
                "unsupported filesystem entry type",
            ),
        )
        assert root.children == ()
    finally:
        provider.close()


@pytest.mark.parametrize("policy", ["invalid", "", None])
def test_scan_rejects_invalid_special_entry_policy(tmp_path, policy):
    root_path = tmp_path / "root"
    root_path.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    try:
        with pytest.raises(ValueError, match="special_entry_policy"):
            scan(root, provider=provider, special_entry_policy=policy)
    finally:
        provider.close()


def test_special_entry_filesystem_json_uses_v2_and_preserves_v1_for_existing_trees():
    root = Directory("root")
    legacy = filesystem_to_dict(root)
    assert legacy["schema_version"] == SCHEMA_VERSION == 1

    SpecialEntry("pipe", SpecialEntryKind.FIFO, parent=root, uid="pipe")
    document = filesystem_to_dict(root)
    assert document["schema_version"] == SPECIAL_ENTRY_SCHEMA_VERSION == 2
    assert document["root"]["children"][0] == {
        "type": "special_entry",
        "uid": "pipe",
        "name": "pipe",
        "kind": "fifo",
    }
    assert json.loads(filesystem_to_json(root)) == document


@pytest.mark.parametrize(
    ("kind", "major", "minor"),
    [
        (SpecialEntryKind.CHARACTER_DEVICE, 1, 3),
        (SpecialEntryKind.BLOCK_DEVICE, 8, 0),
    ],
)
def test_special_entry_device_numbers_are_exported(kind, major, minor):
    entry = SpecialEntry(
        "device", kind, device_major=major, device_minor=minor
    )
    record = filesystem_to_dict(entry)["root"]
    assert record["kind"] == kind.value
    assert record["device_major"] == major
    assert record["device_minor"] == minor



@pytest.mark.parametrize(
    ("kind", "major", "minor"),
    [
        (SpecialEntryKind.FIFO, None, None),
        (SpecialEntryKind.SOCKET, None, None),
        (SpecialEntryKind.CHARACTER_DEVICE, 4, 1),
        (SpecialEntryKind.BLOCK_DEVICE, 8, 0),
    ],
)
def test_special_entry_model_dictionary_roundtrip_preserves_kind_and_device_numbers(
    kind, major, minor
):
    root = Directory("root", uid="root")
    SpecialEntry(
        "entry",
        kind,
        device_major=major,
        device_minor=minor,
        parent=root,
        uid="entry",
    )

    restored = Directory.from_dict(root.to_dict())
    entry = restored.children[0]
    assert isinstance(entry, SpecialEntry)
    assert entry.kind is kind
    assert (entry.device_major, entry.device_minor) == (major, minor)


def test_special_entry_is_supported_by_model_roundtrip_tree_rendering_and_queries():
    root = Directory("root", uid="root")
    entry = SpecialEntry("pipe", SpecialEntryKind.FIFO, parent=root, uid="pipe")
    tree = FSResourceTree(roots=[root], name="tree", uid="tree")

    restored = Directory.from_dict(root.to_dict())
    assert isinstance(restored.children[0], SpecialEntry)
    assert restored.children[0].kind is SpecialEntryKind.FIFO

    restored_tree = FSResourceTree.from_dict(tree.to_dict())
    assert isinstance(restored_tree.roots[0].children[0], SpecialEntry)

    assert "[SPECIAL:FIFO] pipe" in text_tree(root, show_type=True)
    assert "special_entry" in mermaid(root)
    result = query_resources(
        root, FieldPredicate("resource_type", "eq", "special_entry")
    )
    assert result.matched == (entry,)
