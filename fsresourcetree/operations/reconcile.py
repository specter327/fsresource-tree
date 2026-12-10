"""Explicit, preview-first reconciliation of a Directory's modeled children."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from ..core.directory import Directory
from ..core.file import File
from ..core.symbolic_link import SymbolicLink
from ..core.special_entry import SpecialEntry
from .compare import ComparisonResult, compare

FilesystemResource = Directory | File | SymbolicLink | SpecialEntry


@dataclass(frozen=True, slots=True)
class ReconciliationError:
    """Immutable diagnostic for a reconciliation precondition or detach failure."""

    path: str
    error_type: str
    message: str

    def __post_init__(self) -> None:
        for field in ("path", "error_type", "message"):
            if not isinstance(getattr(self, field), str):
                raise TypeError(f"{field} must be a string")
        if not self.path or not self.error_type:
            raise ValueError("path and error_type must not be empty")


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    """Immutable report of a preview or an explicitly applied reconciliation."""

    directory: Directory
    comparison: ComparisonResult
    candidates: tuple[FilesystemResource, ...]
    detached: tuple[FilesystemResource, ...]
    remaining: tuple[FilesystemResource, ...]
    applied: bool
    completed: bool
    errors: tuple[ReconciliationError, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.directory, Directory):
            raise TypeError("directory must be a Directory")
        if not isinstance(self.comparison, ComparisonResult):
            raise TypeError("comparison must be a ComparisonResult")
        for field in ("candidates", "detached", "remaining"):
            values = tuple(getattr(self, field))
            if any(not isinstance(item, (Directory, File, SymbolicLink, SpecialEntry)) for item in values):
                raise TypeError(f"{field} contains an invalid filesystem resource")
            object.__setattr__(self, field, values)
        errors = tuple(self.errors)
        if any(not isinstance(item, ReconciliationError) for item in errors):
            raise TypeError("errors must contain ReconciliationError values")
        object.__setattr__(self, "errors", errors)
        if not isinstance(self.applied, bool) or not isinstance(self.completed, bool):
            raise TypeError("applied and completed must be bool values")



def _comparison_errors(
    comparison: ComparisonResult,
) -> tuple[ReconciliationError, ...]:
    return tuple(
        ReconciliationError(error.path, error.error_type, error.message)
        for error in comparison.errors
    )


def _resource_name(resource: FilesystemResource) -> str:
    return resource.filename() if isinstance(resource, File) else resource.name


def _ordered_candidates(
    directory: Directory,
    comparison: ComparisonResult,
    *,
    detach_unobserved: bool,
    detach_type_conflicts: bool,
) -> tuple[FilesystemResource, ...]:
    selected: list[FilesystemResource] = []
    if detach_unobserved:
        selected.extend(comparison.unobserved)
    if detach_type_conflicts:
        selected.extend(item.resource for item in comparison.type_conflicts)

    selected_ids = {id(item) for item in selected}
    # Prefer current model order, but retain comparison-selected objects that
    # were detached concurrently so the identity preflight can fail closed.
    ordered: list[FilesystemResource] = []
    emitted: set[int] = set()
    for child in directory.children:
        identity = id(child)
        if identity in selected_ids and identity not in emitted:
            ordered.append(child)
            emitted.add(identity)
    for resource in selected:
        identity = id(resource)
        if identity not in emitted:
            ordered.append(resource)
            emitted.add(identity)
    return tuple(ordered)


def _subtree_directories(resource: FilesystemResource) -> tuple[Directory, ...]:
    if not isinstance(resource, Directory):
        return ()
    directories: list[Directory] = []
    visited: set[int] = set()
    stack = [resource]
    while stack:
        current = stack.pop()
        identity = id(current)
        if identity in visited:
            raise ValueError("cycle or duplicate reference detected in candidate subtree")
        visited.add(identity)
        directories.append(current)
        stack.extend(
            child for child in reversed(current.children)
            if isinstance(child, Directory)
        )
    return tuple(directories)


def _monitor_error(resource: FilesystemResource) -> ReconciliationError | None:
    for directory in _subtree_directories(resource):
        monitor = getattr(directory, "_filesystem_monitor", None)
        if monitor is not None and monitor.running:
            return ReconciliationError(
                str(directory.path()),
                "ActiveMonitorError",
                "cannot detach a subtree while a filesystem monitor worker is running",
            )
    return None


def reconcile(
    directory: Directory,
    *,
    detach_unobserved: bool = False,
    detach_type_conflicts: bool = False,
    apply: bool = False,
    on_error: Literal["raise", "skip"] = "raise",
) -> ReconciliationResult:
    """Preview or explicitly detach stale modeled children after a fresh comparison.

    Reconciliation mutates only the in-memory resource model. It never deletes,
    creates, calls the discovery scan, or otherwise mutates physical filesystem entries.
    """
    if not isinstance(directory, Directory):
        raise TypeError("directory must be a Directory")
    for name, value in (
        ("detach_unobserved", detach_unobserved),
        ("detach_type_conflicts", detach_type_conflicts),
        ("apply", apply),
    ):
        if not isinstance(value, bool):
            raise TypeError(f"{name} must be a bool")
    if on_error not in {"raise", "skip"}:
        raise ValueError("on_error must be 'raise' or 'skip'")
    if apply and not (detach_unobserved or detach_type_conflicts):
        raise ValueError("apply requires at least one explicit detachment policy")
    provider = directory._require_provider()
    observation = compare(directory, provider=provider, on_error=on_error)
    candidates = _ordered_candidates(
        directory,
        observation,
        detach_unobserved=detach_unobserved,
        detach_type_conflicts=detach_type_conflicts,
    )

    if not apply:
        return ReconciliationResult(
            directory=directory,
            comparison=observation,
            candidates=candidates,
            detached=(),
            remaining=(),
            applied=False,
            completed=observation.completed,
            errors=_comparison_errors(observation),
        )

    if not observation.completed:
        error = ReconciliationError(
            str(directory.path()),
            "IncompleteComparisonError",
            "comparison was incomplete; no resources were detached",
        )
        return ReconciliationResult(
            directory, observation, candidates, (), candidates, True, False,
            (*_comparison_errors(observation), error),
        )

    # Validate the complete candidate set before the first detach. This keeps
    # monitor and model-integrity refusals from causing avoidable partial work.
    preflight_errors: list[ReconciliationError] = []
    current_children = directory.children
    for candidate in candidates:
        if candidate.parent is not directory or not any(
            child is candidate for child in current_children
        ):
            preflight_errors.append(ReconciliationError(
                str(PurePosixPath(directory.path()) / _resource_name(candidate)),
                "ModelConflictError",
                "candidate is no longer an immediate child of the selected Directory",
            ))
            continue
        try:
            monitor_error = _monitor_error(candidate)
        except (TypeError, ValueError) as error:
            preflight_errors.append(ReconciliationError(
                str(PurePosixPath(directory.path()) / _resource_name(candidate)),
                type(error).__name__,
                str(error) or "candidate subtree is malformed",
            ))
            continue
        if monitor_error is not None:
            preflight_errors.append(monitor_error)

    if preflight_errors:
        return ReconciliationResult(
            directory, observation, candidates, (), candidates, True, False,
            tuple(preflight_errors),
        )

    detached: list[FilesystemResource] = []
    for index, candidate in enumerate(candidates):
        # Identity and immediate-parent membership are rechecked directly
        # before each public detach operation.
        if candidate.parent is not directory or not any(
            child is candidate for child in directory.children
        ):
            error = ReconciliationError(
                str(PurePosixPath(directory.path()) / _resource_name(candidate)),
                "ModelConflictError",
                "candidate membership changed before detachment",
            )
            return ReconciliationResult(
                directory, observation, candidates, tuple(detached),
                candidates[index:], True, False, (error,),
            )
        try:
            removed = directory.remove_child(candidate)
            if not removed:
                raise RuntimeError("Directory.remove_child() did not detach the candidate")
        except Exception as error:
            # Reflect the model's observed state if a detach implementation
            # raised after completing its structural side effect.
            detached_by_effect = (
                candidate.parent is not directory
                and not any(child is candidate for child in directory.children)
            )
            if detached_by_effect:
                detached.append(candidate)
            diagnostic = ReconciliationError(
                str(PurePosixPath(directory.path()) / _resource_name(candidate)),
                type(error).__name__,
                str(error) or "candidate detachment failed",
            )
            next_index = index + 1 if detached_by_effect else index
            return ReconciliationResult(
                directory, observation, candidates, tuple(detached),
                candidates[next_index:], True, False, (diagnostic,),
            )
        detached.append(candidate)

    return ReconciliationResult(
        directory, observation, candidates, tuple(detached), (), True, True, ()
    )


__all__ = ["ReconciliationError", "ReconciliationResult", "reconcile"]
