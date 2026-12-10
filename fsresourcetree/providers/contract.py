"""Structural contract and capability description for filesystem providers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable

from ..exceptions import UnsupportedOperationError


class PathAnchoring(str, Enum):
    """Path-resolution mechanism used by a configured filesystem provider."""

    DESCRIPTOR_RELATIVE = "descriptor_relative"
    VALIDATED_PATH = "validated_path"


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    """Capabilities actually offered by one configured provider instance.

    platform identifies the Python runtime platform, not the filesystem
    format mounted at root. filesystem remains None unless a provider can
    identify that format reliably.
    """

    platform: str
    filesystem: str | None
    path_anchoring: PathAnchoring
    operations: frozenset[str]
    metadata_fields: frozenset[str]
    filesystem_fields: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not isinstance(self.platform, str) or not self.platform:
            raise ValueError("platform must be a non-empty string")
        if self.filesystem is not None and not isinstance(self.filesystem, str):
            raise TypeError("filesystem must be a string or None")
        if not isinstance(self.path_anchoring, PathAnchoring):
            raise TypeError("path_anchoring must be a PathAnchoring value")
        object.__setattr__(self, "operations", frozenset(self.operations))
        object.__setattr__(self, "metadata_fields", frozenset(self.metadata_fields))
        object.__setattr__(self, "filesystem_fields", frozenset(self.filesystem_fields))


@dataclass(frozen=True, slots=True)
class DirectoryEntryObservation:
    """One no-follow directory-entry observation captured by a provider."""

    name: str
    info: object
    symlink_target: str | None = None
    mount_id: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("directory entry name must be a non-empty string")
        if self.info is None or not hasattr(self.info, "st_mode"):
            raise TypeError("directory entry info must expose st_mode")
        if self.symlink_target is not None and not isinstance(self.symlink_target, str):
            raise TypeError("symlink_target must be a string or None")
        if self.mount_id is not None and (
            isinstance(self.mount_id, bool) or not isinstance(self.mount_id, int)
            or self.mount_id < 0
        ):
            raise ValueError("mount_id must be a non-negative integer or None")


@dataclass(frozen=True, slots=True)
class DirectoryScanObservation:
    """Immutable descriptor-scoped observation of one directory enumeration."""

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
        if any(not isinstance(entry, DirectoryEntryObservation) for entry in entries):
            raise TypeError("entries must contain DirectoryEntryObservation records")
        object.__setattr__(self, "entries", entries)


@runtime_checkable
class FilesystemProviderProtocol(Protocol):
    """Structural interface consumed by filesystem operation services."""

    @property
    def capabilities(self) -> ProviderCapabilities: ...


def require_provider_operation(provider: FilesystemProviderProtocol, operation: str):
    """Validate and return one operation declared by a provider's capabilities."""
    if not isinstance(provider, FilesystemProviderProtocol):
        raise TypeError("provider must implement FilesystemProviderProtocol")
    capabilities = provider.capabilities
    if not isinstance(capabilities, ProviderCapabilities):
        raise TypeError("provider.capabilities must be ProviderCapabilities")
    if operation not in capabilities.operations:
        raise UnsupportedOperationError(
            f"filesystem provider does not support operation: {operation}"
        )
    method = getattr(provider, operation, None)
    if not callable(method):
        raise TypeError(
            f"provider declares {operation!r} but does not implement it"
        )
    return method


__all__ = [
    "DirectoryEntryObservation",
    "DirectoryScanObservation",
    "FilesystemProviderProtocol",
    "PathAnchoring",
    "ProviderCapabilities",
    "require_provider_operation",
]
