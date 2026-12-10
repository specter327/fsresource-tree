import importlib
from pathlib import PurePosixPath

import pytest

from fsresourcetree import (
    Directory,
    File,
    FSResourceTree,
    FilesystemProvider,
    ReconciliationError,
    ReconciliationResult,
    SpecialEntry,
    SpecialEntryKind,
    reconcile,
)


def make_root(tmp_path):
    physical = tmp_path / "root"
    physical.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(physical, resource_root=root)
    return physical, root, provider


def test_reconcile_defaults_to_preview_without_model_or_physical_mutation(tmp_path):
    physical, root, provider = make_root(tmp_path)
    stale = File("stale", extension="txt", parent=root)
    (physical / "unmodeled.txt").touch()
    original_children = root.children
    try:
        result = root.reconcile()
        assert isinstance(result, ReconciliationResult)
        assert result.applied is False
        assert result.completed is True
        assert result.candidates == ()
        assert result.detached == ()
        assert result.remaining == ()
        assert root.children == original_children
        assert stale.parent is root
        assert (physical / "unmodeled.txt").is_file()
    finally:
        provider.close()


def test_reconcile_preview_selects_only_explicitly_enabled_categories(tmp_path):
    physical, root, provider = make_root(tmp_path)
    stale = File("stale", extension="txt", parent=root)
    conflict = File("conflict", parent=root)
    (physical / "conflict").mkdir()
    try:
        default = reconcile(root)
        assert default.candidates == ()

        unobserved = reconcile(root, detach_unobserved=True)
        assert unobserved.candidates == (stale,)

        conflicts = reconcile(root, detach_type_conflicts=True)
        assert conflicts.candidates == (conflict,)

        both = reconcile(
            root, detach_unobserved=True, detach_type_conflicts=True
        )
        assert both.candidates == (stale, conflict)
        assert root.children == (stale, conflict)
    finally:
        provider.close()


def test_reconcile_apply_detaches_only_selected_unobserved_resource(tmp_path):
    physical, root, provider = make_root(tmp_path)
    stale = File("stale", extension="txt", parent=root)
    kept = File("kept", extension="txt", parent=root)
    (physical / "kept.txt").touch()
    (physical / "unmodeled.txt").touch()
    try:
        result = root.reconcile(detach_unobserved=True, apply=True)
        assert result.applied is True
        assert result.completed is True
        assert result.candidates == (stale,)
        assert result.detached == (stale,)
        assert result.remaining == ()
        assert stale.parent is None
        assert kept.parent is root
        assert root.children == (kept,)
        assert (physical / "kept.txt").is_file()
        assert (physical / "unmodeled.txt").is_file()
    finally:
        provider.close()


def test_reconcile_type_conflict_detaches_model_side_without_materializing_replacement(tmp_path):
    physical, root, provider = make_root(tmp_path)
    conflict = File("changing", parent=root)
    (physical / "changing").mkdir()
    try:
        result = root.reconcile(detach_type_conflicts=True, apply=True)
        assert result.detached == (conflict,)
        assert conflict.parent is None
        assert root.children == ()
        assert (physical / "changing").is_dir()
    finally:
        provider.close()


def test_reconcile_apply_requires_an_explicit_policy(tmp_path):
    _, root, provider = make_root(tmp_path)
    try:
        with pytest.raises(ValueError, match="explicit detachment policy"):
            root.reconcile(apply=True)
    finally:
        provider.close()


def test_reconcile_rejects_non_boolean_policy_values(tmp_path):
    _, root, provider = make_root(tmp_path)
    try:
        with pytest.raises(TypeError, match="detach_unobserved"):
            root.reconcile(detach_unobserved=1)
        with pytest.raises(TypeError, match="apply"):
            root.reconcile(apply=1)
    finally:
        provider.close()


def test_reconcile_incomplete_comparison_fails_closed(tmp_path, monkeypatch):
    physical, root, provider = make_root(tmp_path)
    stale = File("stale", parent=root)

    def incomplete(directory, **kwargs):
        from fsresourcetree import ComparisonError, ComparisonResult
        return ComparisonResult(
            directory=directory,
            unmodeled=(),
            unobserved=(stale,),
            type_conflicts=(),
            errors=(ComparisonError(str(directory.path()), "PermissionError", "denied"),),
            examined_count=0,
            completed=False,
            elapsed_seconds=0.0,
        )

    reconcile_module = importlib.import_module("fsresourcetree.operations.reconcile")
    monkeypatch.setattr(reconcile_module, "compare", incomplete)
    try:
        result = root.reconcile(detach_unobserved=True, apply=True, on_error="skip")
        assert result.completed is False
        assert result.detached == ()
        assert result.remaining == (stale,)
        assert any(error.error_type == "IncompleteComparisonError" for error in result.errors)
        assert any(error.error_type == "PermissionError" for error in result.errors)
        assert stale.parent is root
    finally:
        provider.close()


def test_reconcile_ambiguous_model_names_fail_closed(tmp_path):
    physical, root, provider = make_root(tmp_path)
    first = File("duplicate", parent=root)
    second = File("duplicate", parent=root)
    try:
        result = root.reconcile(detach_unobserved=True, apply=True, on_error="skip")
        assert result.completed is False
        assert result.detached == ()
        assert result.remaining == ()
        assert any(
            error.error_type == "ModelAmbiguityError"
            for error in result.comparison.errors
        )
        assert first.parent is root
        assert second.parent is root
    finally:
        provider.close()



def test_reconcile_does_not_detach_same_name_replacement_after_observation(tmp_path, monkeypatch):
    import importlib

    physical, root, provider = make_root(tmp_path)
    stale = File("stale", parent=root)
    reconcile_module = importlib.import_module("fsresourcetree.operations.reconcile")
    original_compare = reconcile_module.compare
    replacement = None

    def change_model_after_observation(*args, **kwargs):
        nonlocal replacement
        result = original_compare(*args, **kwargs)
        assert root.remove_child(stale)
        replacement = File("stale", parent=root)
        return result

    monkeypatch.setattr(reconcile_module, "compare", change_model_after_observation)
    try:
        result = root.reconcile(detach_unobserved=True, apply=True)
        assert result.completed is False
        assert result.candidates == (stale,)
        assert result.detached == ()
        assert result.remaining == (stale,)
        assert result.errors[0].error_type == "ModelConflictError"
        assert stale.parent is None
        assert replacement.parent is root
        assert root.children == (replacement,)
    finally:
        provider.close()


def test_reconcile_preserves_mounted_tree_index_when_detaching_subtree(tmp_path):
    physical, root, provider = make_root(tmp_path)
    stale = Directory("stale", parent=root)
    nested = Directory("nested", parent=stale)
    item = File("item", parent=nested)
    tree = FSResourceTree(roots=[root])
    try:
        result = root.reconcile(detach_unobserved=True, apply=True)
        assert result.detached == (stale,)
        assert tree.get(stale.uid) is None
        assert tree.get(nested.uid) is None
        assert tree.get(item.uid) is None
        assert stale.tree is None
        assert nested.tree is None
        assert item.tree is None
        assert stale.parent is None
        assert nested.parent is stale
        assert item.parent is nested
    finally:
        provider.close()


def test_reconcile_refuses_candidate_with_active_descendant_monitor(tmp_path):
    physical, root, provider = make_root(tmp_path)
    stale_path = physical / "stale"
    stale_path.mkdir()
    stale = Directory("stale", parent=root)
    nested = Directory("nested", parent=stale)
    (stale_path / "nested").mkdir()
    monitor = nested.enable_monitor(interval=60)
    try:
        # The physical subtree disappears while its monitor worker remains active.
        (stale_path / "nested").rmdir()
        stale_path.rmdir()
        result = root.reconcile(detach_unobserved=True, apply=True, on_error="skip")
        assert result.completed is False
        assert result.detached == ()
        assert result.remaining == (stale,)
        assert result.errors[0].error_type == "ActiveMonitorError"
        assert monitor.running
        assert nested.monitor_enabled
        assert stale.parent is root
    finally:
        nested.disable_monitor()
        provider.close()


def test_reconcile_reports_partial_detachment_without_rollback(tmp_path, monkeypatch):
    physical, root, provider = make_root(tmp_path)
    first = File("first", parent=root)
    second = File("second", parent=root)
    original_remove = root.remove_child
    calls = 0

    def fail_second(candidate):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected detach failure")
        return original_remove(candidate)

    monkeypatch.setattr(root, "remove_child", fail_second)
    try:
        result = root.reconcile(detach_unobserved=True, apply=True)
        assert result.completed is False
        assert result.detached == (first,)
        assert result.remaining == (second,)
        assert result.errors == (
            ReconciliationError(
                str(PurePosixPath(root.path()) / "second"),
                "RuntimeError",
                "injected detach failure",
            ),
        )
        assert first.parent is None
        assert second.parent is root
    finally:
        provider.close()



def test_reconcile_reports_detach_that_completed_before_exception(tmp_path, monkeypatch):
    physical, root, provider = make_root(tmp_path)
    stale = File("stale", parent=root)
    original_remove = root.remove_child

    def remove_then_raise(candidate):
        assert original_remove(candidate)
        raise RuntimeError("failure after detach")

    monkeypatch.setattr(root, "remove_child", remove_then_raise)
    try:
        result = root.reconcile(detach_unobserved=True, apply=True)
        assert result.completed is False
        assert result.detached == (stale,)
        assert result.remaining == ()
        assert result.errors[0].error_type == "RuntimeError"
        assert stale.parent is None
    finally:
        provider.close()


def test_reconcile_uses_fresh_comparison_for_each_apply(tmp_path, monkeypatch):
    physical, root, provider = make_root(tmp_path)
    stale = File("stale", parent=root)
    reconcile_module = importlib.import_module("fsresourcetree.operations.reconcile")
    original_compare = reconcile_module.compare
    calls = []

    def observe(*args, **kwargs):
        calls.append(kwargs)
        return original_compare(*args, **kwargs)

    monkeypatch.setattr(reconcile_module, "compare", observe)
    try:
        preview = root.reconcile(detach_unobserved=True)
        assert preview.candidates == (stale,)
        assert root.reconcile(detach_unobserved=True, apply=True).detached == (stale,)
        assert len(calls) == 2
    finally:
        provider.close()


def test_directory_reconcile_requires_bound_provider():
    from fsresourcetree import ProviderNotConfiguredError

    with pytest.raises(ProviderNotConfiguredError):
        Directory("unbound").reconcile()


@pytest.mark.skipif(__import__("os").name != "posix", reason="POSIX special-entry classification")
def test_reconcile_can_detach_a_special_entry_kind_conflict(tmp_path):
    import os

    physical, root, provider = make_root(tmp_path)
    os.mkfifo(physical / "pipe")
    modeled = SpecialEntry("pipe", SpecialEntryKind.SOCKET, parent=root)
    try:
        result = root.reconcile(detach_type_conflicts=True, apply=True)
        assert result.completed is True
        assert result.candidates == (modeled,)
        assert result.detached == (modeled,)
        assert result.remaining == ()
        assert modeled.parent is None
        assert root.children == ()
        assert (physical / "pipe").exists()
    finally:
        provider.close()
