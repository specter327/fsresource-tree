"""Structural contract and capability description for filesystem providers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Protocol, runtime_checkable

from ..exceptions import UnsupportedOperationError


class PathAnchoring(str, Enum):
    """Path-resolution mechanism used by a configured filesystem provider."""

    DESCRIPTOR_RELATIVE = "descriptor_relative"
    VALIDATED_PATH = "validated_path"


class FinalEntryHandling(str, Enum):
    """Whether an operation follows its final filesystem entry."""

    NO_FOLLOW = "no_follow"
    FOLLOW = "follow"
    NOT_APPLICABLE = "not_applicable"


class ObjectIdentity(str, Enum):
    """Identity binding established by one provider operation."""

    PINNED_FOR_MUTATION = "pinned_for_mutation"
    CREATION_TOKEN_FOR_ROLLBACK = "creation_token_for_rollback"
    PATH_LOOKUP_ONLY = "path_lookup_only"
    NOT_APPLICABLE = "not_applicable"


class NamespaceAtomicity(str, Enum):
    """Atomicity of the provider operation's native namespace work."""

    SINGLE_NAMESPACE_TRANSITION = "single_namespace_transition"
    MULTI_STEP_NON_ATOMIC = "multi_step_non_atomic"
    NOT_GUARANTEED = "not_guaranteed"
    NOT_APPLICABLE = "not_applicable"


class PartialEffects(str, Enum):
    """Physical effects that may remain when an operation fails."""

    NO_PHYSICAL_EFFECT_ON_REPORTED_FAILURE = "no_physical_effect_on_reported_failure"
    PARTIAL_EFFECTS_POSSIBLE = "partial_effects_possible"
    PARTIAL_EFFECTS_REPORTED_AND_PRESERVED = "partial_effects_reported_and_preserved"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True, slots=True)
class OperationGuarantees:
    """Immutable guarantees for one exact provider operation.

    Path anchoring is always explicit. Other dimensions may be None
    when they do not apply or the provider makes no claim about them.
    """

    path_anchoring: PathAnchoring
    final_entry: FinalEntryHandling | None = None
    object_identity: ObjectIdentity | None = None
    atomicity: NamespaceAtomicity | None = None
    partial_effects: PartialEffects | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.path_anchoring, PathAnchoring):
            raise TypeError("path_anchoring must be a PathAnchoring value")
        for name, expected in (
            ("final_entry", FinalEntryHandling),
            ("object_identity", ObjectIdentity),
            ("atomicity", NamespaceAtomicity),
            ("partial_effects", PartialEffects),
        ):
            value = getattr(self, name)
            if value is not None and not isinstance(value, expected):
                raise TypeError(f"{name} must be a {expected.__name__} value or None")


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
    operation_guarantees: Mapping[str, OperationGuarantees] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.platform, str) or not self.platform:
            raise ValueError("platform must be a non-empty string")
        if self.filesystem is not None and not isinstance(self.filesystem, str):
            raise TypeError("filesystem must be a string or None")
        if not isinstance(self.path_anchoring, PathAnchoring):
            raise TypeError("path_anchoring must be a PathAnchoring value")
        operations = frozenset(self.operations)
        object.__setattr__(self, "operations", operations)
        object.__setattr__(self, "metadata_fields", frozenset(self.metadata_fields))
        object.__setattr__(self, "filesystem_fields", frozenset(self.filesystem_fields))
        guarantees = dict(self.operation_guarantees)
        for operation, guarantee in guarantees.items():
            if not isinstance(operation, str) or not operation:
                raise ValueError("operation guarantee keys must be non-empty strings")
            if operation not in operations:
                raise ValueError(
                    f"operation guarantee {operation!r} is not a supported operation"
                )
            if not isinstance(guarantee, OperationGuarantees):
                raise TypeError(
                    f"operation guarantee for {operation!r} must be OperationGuarantees"
                )
        missing = operations.difference(guarantees)
        if missing:
            names = ", ".join(sorted(missing))
            raise ValueError(
                f"every supported operation requires an OperationGuarantees record; missing: {names}"
            )
        object.__setattr__(
            self, "operation_guarantees", MappingProxyType(guarantees)
        )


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
    "FinalEntryHandling",
    "NamespaceAtomicity",
    "ObjectIdentity",
    "OperationGuarantees",
    "PartialEffects",
    "PathAnchoring",
    "ProviderCapabilities",
    "require_provider_operation",
]
