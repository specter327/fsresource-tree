import os
import stat
from types import SimpleNamespace

import pytest

from fsresourcetree import (
    ComparisonError,
    ComparisonResult,
    ComparisonTypeConflict,
    Directory,
    File,
    FilesystemProvider,
    ProviderNotConfiguredError,
    SymbolicLink,
    SpecialEntry,
    SpecialEntryKind,
    compare,
)
from fsresourcetree.providers import DirectoryEntryObservation, DirectoryScanObservation


def _provider(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    return physical, root, provider


def test_compare_empty_directory_returns_empty_complete_result(tmp_path):
    physical, root, provider = _provider(tmp_path)
    try:
        result = compare(root)
        assert isinstance(result, ComparisonResult)
        assert result.directory is root
        assert result.unmodeled == ()
        assert result.unobserved == ()
        assert result.type_conflicts == ()
        assert result.errors == ()
        assert result.examined_count == 0
        assert result.completed is True
        assert result.elapsed_seconds >= 0
    finally:
        provider.close()


def test_compare_reports_unmodeled_and_unobserved_without_mutation(tmp_path):
    physical, root, provider = _provider(tmp_path)
    (physical / "physical.txt").touch()
    modeled = File("stale", extension="txt", parent=root)
    original_children = root.children
    try:
        result = root.compare()
        assert len(result.unmodeled) == 1
        assert result.unmodeled[0].name == "physical.txt"
        assert result.unmodeled[0].entry_type == "file"
        assert result.unobserved == (modeled,)
        assert result.type_conflicts == ()
        assert root.children == original_children
        assert root.find("physical") is None
        assert modeled.parent is root
    finally:
        provider.close()


def test_compare_matches_same_name_and_compatible_resource_types(tmp_path):
    physical, root, provider = _provider(tmp_path)
    (physical / "known.txt").touch()
    (physical / "nested").mkdir()
    File("known", extension="txt", parent=root)
    Directory("nested", parent=root)
    try:
        result = compare(root, provider=provider)
        assert result.unmodeled == ()
        assert result.unobserved == ()
        assert result.type_conflicts == ()
        assert result.errors == ()
        assert result.examined_count == 2
        assert result.completed is True
    finally:
        provider.close()


def test_compare_reports_same_name_type_conflict_once(tmp_path):
    physical, root, provider = _provider(tmp_path)
    (physical / "conflict").mkdir()
    modeled = File("conflict", parent=root)
    try:
        result = compare(root, provider=provider)
        assert result.unmodeled == ()
        assert result.unobserved == ()
        assert len(result.type_conflicts) == 1
        conflict = result.type_conflicts[0]
        assert isinstance(conflict, ComparisonTypeConflict)
        assert conflict.physical.name == "conflict"
        assert conflict.physical.entry_type == "directory"
        assert conflict.resource is modeled
    finally:
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX symbolic-link semantics")
def test_compare_classifies_symbolic_links_without_following_targets(tmp_path):
    physical, root, provider = _provider(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").touch()
    (physical / "linked").symlink_to(outside, target_is_directory=True)
    modeled = SymbolicLink("linked", str(outside), parent=root)
    try:
        result = compare(root, provider=provider)
        assert result.unmodeled == ()
        assert result.unobserved == ()
        assert result.type_conflicts == ()
        assert result.examined_count == 1
        assert modeled.parent is root
        assert (physical / "linked").is_symlink()
    finally:
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="mkfifo is POSIX-specific")
def test_compare_reports_fifo_without_opening_it(tmp_path):
    physical, root, provider = _provider(tmp_path)
    os.mkfifo(physical / "pipe")
    try:
        result = compare(root, provider=provider)
        assert len(result.unmodeled) == 1
        assert result.unmodeled[0].entry_type == "fifo"
        assert result.unmodeled[0].name == "pipe"
        assert result.completed is True
    finally:
        provider.close()


def test_compare_uses_exact_name_matching_without_case_folding(tmp_path, monkeypatch):
    physical, root, provider = _provider(tmp_path)
    modeled = File("Case", parent=root)
    info = SimpleNamespace(st_mode=stat.S_IFREG | 0o644)

    monkeypatch.setattr(
        provider,
        "scan_entries",
        lambda directory: DirectoryScanObservation(
            parent_mount_id=None,
            entries=(DirectoryEntryObservation("case", info),),
        ),
    )
    try:
        result = compare(root, provider=provider)
        assert [item.name for item in result.unmodeled] == ["case"]
        assert result.unobserved == (modeled,)
    finally:
        provider.close()


def test_compare_skip_enumeration_error_suppresses_absence_conclusions(
    tmp_path, monkeypatch
):
    physical, root, provider = _provider(tmp_path)
    modeled = File("stale", parent=root)

    def fail(directory):
        raise PermissionError("enumeration denied")

    monkeypatch.setattr(provider, "scan_entries", fail)
    try:
        result = compare(root, provider=provider, on_error="skip")
        assert result.completed is False
        assert result.unmodeled == ()
        assert result.unobserved == ()
        assert result.type_conflicts == ()
        assert result.errors == (
            ComparisonError(str(root.path()), "PermissionError", "enumeration denied"),
        )
        assert modeled.parent is root
    finally:
        provider.close()


def test_compare_raise_policy_propagates_original_enumeration_error(
    tmp_path, monkeypatch
):
    physical, root, provider = _provider(tmp_path)

    def fail(directory):
        raise PermissionError("enumeration denied")

    monkeypatch.setattr(provider, "scan_entries", fail)
    try:
        with pytest.raises(PermissionError, match="enumeration denied"):
            compare(root, provider=provider)
    finally:
        provider.close()


def test_compare_unknown_reparse_entry_is_indeterminate_not_a_type_conflict(
    tmp_path, monkeypatch
):
    physical, root, provider = _provider(tmp_path)
    modeled = Directory("junction", parent=root)
    info = SimpleNamespace(
        st_mode=stat.S_IFDIR | 0o755,
        st_file_attributes=0x400,
    )
    monkeypatch.setattr(
        provider,
        "scan_entries",
        lambda directory: DirectoryScanObservation(
            parent_mount_id=12,
            entries=(
                DirectoryEntryObservation("junction", info, mount_id=13),
            ),
        ),
    )
    try:
        result = compare(root, provider=provider, on_error="skip")
        assert result.completed is False
        assert result.unmodeled == ()
        assert result.unobserved == ()
        assert result.type_conflicts == ()
        assert result.errors[0].error_type == "UnknownEntryTypeError"
    finally:
        provider.close()


def test_compare_preserves_mount_ids_from_the_same_provider_observation(
    tmp_path, monkeypatch
):
    physical, root, provider = _provider(tmp_path)
    info = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755)
    monkeypatch.setattr(
        provider,
        "scan_entries",
        lambda directory: DirectoryScanObservation(
            parent_mount_id=101,
            entries=(
                DirectoryEntryObservation("mount", info, mount_id=202),
            ),
        ),
    )
    try:
        result = compare(root, provider=provider)
        entry = result.unmodeled[0]
        assert entry.parent_mount_id == 101
        assert entry.child_mount_id == 202
    finally:
        provider.close()


def test_directory_compare_requires_bound_provider():
    with pytest.raises(ProviderNotConfiguredError, match="not associated with a physical filesystem root"):
        Directory("unbound").compare()


@pytest.mark.skipif(os.name != "posix", reason="POSIX special-entry classification")
def test_compare_matches_an_accepted_special_entry(tmp_path):
    physical, root, provider = _provider(tmp_path)
    os.mkfifo(physical / "pipe")
    try:
        scan_result = root.scan(special_entry_policy="accept")
        assert len(scan_result.discovered) == 1
        modeled = scan_result.discovered[0]
        assert isinstance(modeled, SpecialEntry)
        assert modeled.kind is SpecialEntryKind.FIFO

        result = compare(root)
        assert result.unmodeled == ()
        assert result.unobserved == ()
        assert result.type_conflicts == ()
        assert result.errors == ()
        assert result.completed is True
    finally:
        provider.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX special-entry classification")
def test_compare_reports_special_entry_kind_conflict(tmp_path):
    physical, root, provider = _provider(tmp_path)
    os.mkfifo(physical / "pipe")
    modeled = SpecialEntry("pipe", SpecialEntryKind.SOCKET, parent=root)
    try:
        result = compare(root)
        assert result.unmodeled == ()
        assert result.unobserved == ()
        assert len(result.type_conflicts) == 1
        conflict = result.type_conflicts[0]
        assert conflict.physical.entry_type == "fifo"
        assert conflict.resource is modeled
    finally:
        provider.close()
