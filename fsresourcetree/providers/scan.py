"""Immutable provider-owned observations used by physical directory scans."""

from __future__ import annotations

from dataclasses import dataclass
import os


def _validate_mount_id(value: int | None, field: str) -> None:
    if value is not None and (
        isinstance(value, bool) or not isinstance(value, int) or value < 0
    ):
        raise ValueError(f"{field} must be a non-negative integer or None")


@dataclass(frozen=True, slots=True)
class DirectoryEntryObservation:
    """One no-follow directory entry and optional descriptor-anchored mount ID."""

    name: str
    info: os.stat_result
    symlink_target: str | None = None
    child_mount_id: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("entry name must be a non-empty string")
        if not isinstance(self.info, os.stat_result):
            raise TypeError("entry info must be os.stat_result")
        if self.symlink_target is not None and not isinstance(self.symlink_target, str):
            raise TypeError("symlink_target must be a string or None")
        _validate_mount_id(self.child_mount_id, "child_mount_id")


@dataclass(frozen=True, slots=True)
class DirectoryScanObservation:
    """One directory enumeration and its descriptor-anchored mount identity."""

    parent_mount_id: int | None
    entries: tuple[DirectoryEntryObservation, ...]

    def __post_init__(self) -> None:
        _validate_mount_id(self.parent_mount_id, "parent_mount_id")
        entries = tuple(self.entries)
        if any(not isinstance(entry, DirectoryEntryObservation) for entry in entries):
            raise TypeError("entries must contain DirectoryEntryObservation values")
        object.__setattr__(self, "entries", entries)


__all__ = ["DirectoryEntryObservation", "DirectoryScanObservation"]
