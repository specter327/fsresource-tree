"""Immutable provider-owned observations returned by physical directory scans."""

from __future__ import annotations

from dataclasses import dataclass
import os


@dataclass(frozen=True, slots=True)
class DirectoryEntryObservation:
    """One no-follow directory entry and optional descriptor-anchored mount ID."""

    name: str
    info: os.stat_result
    target: str | None = None
    mount_id: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("entry name must be a non-empty string")
        if not isinstance(self.info, os.stat_result):
            raise TypeError("entry info must be an os.stat_result")
        if self.target is not None and not isinstance(self.target, str):
            raise TypeError("entry target must be a string or None")
        if self.mount_id is not None and (
            isinstance(self.mount_id, bool) or not isinstance(self.mount_id, int)
            or self.mount_id < 0
        ):
            raise ValueError("mount_id must be a non-negative integer or None")


@dataclass(frozen=True, slots=True)
class DirectoryScanObservation:
    """One directory enumeration with its descriptor-observed mount identity."""

    parent_mount_id: int | None
    entries: tuple[DirectoryEntryObservation, ...]

    def __post_init__(self) -> None:
        if self.parent_mount_id is not None and (
            isinstance(self.parent_mount_id, bool)
            or not isinstance(self.parent_mount_id, int)
            or self.parent_mount_id < 0
        ):
            raise ValueError("parent_mount_id must be a non-negative integer or None")
        entries = tuple(self.entries)
        if any(not isinstance(item, DirectoryEntryObservation) for item in entries):
            raise TypeError("entries must contain DirectoryEntryObservation values")
        object.__setattr__(self, "entries", entries)


__all__ = ["DirectoryEntryObservation", "DirectoryScanObservation"]
