"""Read-only comparison of physical directory entries and modeled children."""
from __future__ import annotations

import math
import os
import stat
import time
from dataclasses import dataclass
from pathlib import PurePath

from ..core.directory import Directory
from ..core.file import File
from ..core.symbolic_link import SymbolicLink
from ..core.special_entry import SpecialEntry
from ..providers import (
    DirectoryScanObservation,
    FilesystemProviderProtocol,
    require_provider_operation,
)


@dataclass(frozen=True, slots=True)
class PhysicalEntryObservation:
    """Immutable, diagnostic-only description of one physical directory entry."""

    path: str
    name: str
    entry_type: str
    reparse_tag: int | None = None
    parent_mount_id: int | None = None
    child_mount_id: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path:
            raise ValueError("path must be a non-empty string")
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("name must be a non-empty string")
        if self.entry_type not in {
            "directory", "file", "symbolic_link", "reparse_point", "fifo", "socket", "character_device", "block_device", "special", "unknown"
        }:
            raise ValueError("unsupported physical entry category")
        if self.reparse_tag is not None and (
            isinstance(self.reparse_tag, bool)
            or not isinstance(self.reparse_tag, int)
            or not 0 <= self.reparse_tag <= 0xFFFFFFFF
        ):
            raise ValueError("reparse_tag must be an unsigned 32-bit integer or None")
        for field in ("parent_mount_id", "child_mount_id"):
            value = getattr(self, field)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ValueError(f"{field} must be a non-negative integer or None")


@dataclass(frozen=True, slots=True)
class ComparisonTypeConflict:
    """A physical entry and same-name model child with incompatible types."""

    physical: PhysicalEntryObservation
    resource: Directory | File | SymbolicLink | SpecialEntry

    def __post_init__(self) -> None:
        if not isinstance(self.physical, PhysicalEntryObservation):
            raise TypeError("physical must be a PhysicalEntryObservation")
        if not isinstance(self.resource, (Directory, File, SymbolicLink, SpecialEntry)):
            raise TypeError("resource must be a filesystem resource")


@dataclass(frozen=True, slots=True)
class ComparisonError:
    """Immutable diagnostic for an incomplete comparison observation."""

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
class ComparisonResult:
    """Immutable shallow comparison report; it never mutates either tree."""

    directory: Directory
    unmodeled: tuple[PhysicalEntryObservation, ...]
    unobserved: tuple[Directory | File | SymbolicLink | SpecialEntry, ...]
    type_conflicts: tuple[ComparisonTypeConflict, ...]
    errors: tuple[ComparisonError, ...]
    examined_count: int
    completed: bool
    elapsed_seconds: float

    def __post_init__(self) -> None:
        if not isinstance(self.directory, Directory):
            raise TypeError("directory must be a Directory")
        for field, expected in (
            ("unmodeled", PhysicalEntryObservation),
            ("unobserved", (Directory, File, SymbolicLink, SpecialEntry)),
            ("type_conflicts", ComparisonTypeConflict),
            ("errors", ComparisonError),
        ):
            values = tuple(getattr(self, field))
            if any(not isinstance(item, expected) for item in values):
                raise TypeError(f"{field} contains an invalid item")
            object.__setattr__(self, field, values)
        if isinstance(self.examined_count, bool) or not isinstance(self.examined_count, int) or self.examined_count < 0:
            raise ValueError("examined_count must be a non-negative integer")
        if not isinstance(self.completed, bool):
            raise TypeError("completed must be a bool")
        if isinstance(self.elapsed_seconds, bool) or not isinstance(self.elapsed_seconds, (int, float)):
            raise TypeError("elapsed_seconds must be a number")
        if not math.isfinite(self.elapsed_seconds) or self.elapsed_seconds < 0:
            raise ValueError("elapsed_seconds must be finite and non-negative")


def _model_name(resource: Directory | File | SymbolicLink | SpecialEntry) -> str:
    return resource.filename() if isinstance(resource, File) else resource.name


def _physical_type(info, *, reparse: bool, tag: int | None) -> str:
    """Classify from the provider's no-follow stat result without opening entries."""
    mode = info.st_mode
    if stat.S_ISLNK(mode):
        if os.name == "nt" and reparse and tag != 0xA000000C:
            return "unknown"
        return "symbolic_link"
    if reparse:
        if tag is None or isinstance(tag, bool) or not isinstance(tag, int) or not 0 <= tag <= 0xFFFFFFFF:
            return "unknown"
        return "reparse_point"
    if stat.S_ISDIR(mode):
        return "directory"
    if stat.S_ISREG(mode):
        return "file"
    if os.name == "posix":
        if stat.S_ISFIFO(mode):
            return "fifo"
        if stat.S_ISSOCK(mode):
            return "socket"
        if stat.S_ISCHR(mode):
            return "character_device"
        if stat.S_ISBLK(mode):
            return "block_device"
        return "unknown"
    return "special"


def compare(
    directory: Directory,
    *,
    provider: FilesystemProviderProtocol | None = None,
    on_error: str = "raise",
) -> ComparisonResult:
    """Compare one Directory's immediate physical entries with its model children.

    Matching uses exact name equality. The operation does not construct resources,
    call scan(), update caches or indexes, or mutate the filesystem.
    """
    if not isinstance(directory, Directory):
        raise TypeError("directory must be a Directory")
    if on_error not in {"raise", "skip"}:
        raise ValueError("on_error must be 'raise' or 'skip'")
    if provider is None:
        provider = directory._require_provider()

    exists = require_provider_operation(provider, "exists")
    enumerate_entries = require_provider_operation(provider, "scan_entries")
    if not exists(directory):
        raise FileNotFoundError(f"physical directory does not exist: {directory.path()}")

    started_at = time.monotonic()
    directory_path = str(directory.path())
    errors: list[ComparisonError] = []
    unmodeled: list[PhysicalEntryObservation] = []
    unobserved: list[Directory | File | SymbolicLink | SpecialEntry] = []
    conflicts: list[ComparisonTypeConflict] = []
    examined_count = 0

    try:
        observation = enumerate_entries(directory)
        if not isinstance(observation, DirectoryScanObservation):
            raise TypeError(
                "provider scan_entries() must return DirectoryScanObservation"
            )
    except OSError as error:
        if on_error == "raise":
            raise
        errors.append(ComparisonError(
            directory_path, type(error).__name__, str(error)
        ))
        return ComparisonResult(
            directory=directory,
            unmodeled=(),
            unobserved=(),
            type_conflicts=(),
            errors=tuple(errors),
            examined_count=0,
            completed=False,
            elapsed_seconds=max(0.0, time.monotonic() - started_at),
        )

    model_by_name: dict[str, list[Directory | File | SymbolicLink | SpecialEntry]] = {}
    for child in directory.children:
        if not isinstance(child, (Directory, File, SymbolicLink, SpecialEntry)):
            continue
        model_by_name.setdefault(_model_name(child), []).append(child)

    ambiguous_names = {
        name for name, resources in model_by_name.items() if len(resources) > 1
    }
    for name in sorted(ambiguous_names):
        errors.append(ComparisonError(
            str(PurePath(directory_path) / name),
            "ModelAmbiguityError",
            f"multiple modeled children have the exact name {name!r}",
        ))

    observed_names: set[str] = set()
    indeterminate_names: set[str] = set()
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

    for entry in observation.entries:
        examined_count += 1
        name = entry.name
        entry_path = str(PurePath(directory_path) / name)
        observed_names.add(name)
        info = entry.info
        try:
            attributes = getattr(info, "st_file_attributes", 0)
            is_reparse = bool(attributes & reparse_flag)
            raw_tag = getattr(info, "st_reparse_tag", None)
            tag = raw_tag if isinstance(raw_tag, int) and not isinstance(raw_tag, bool) else None
            entry_type = _physical_type(info, reparse=is_reparse, tag=tag)
            physical = PhysicalEntryObservation(
                path=entry_path,
                name=name,
                entry_type=entry_type,
                reparse_tag=tag if is_reparse else None,
                parent_mount_id=observation.parent_mount_id,
                child_mount_id=entry.mount_id,
            )
        except (AttributeError, TypeError, ValueError, OverflowError) as error:
            if on_error == "raise":
                raise
            errors.append(ComparisonError(
                entry_path, type(error).__name__, str(error)
            ))
            indeterminate_names.add(name)
            continue

        if entry_type == "unknown":
            errors.append(ComparisonError(
                entry_path,
                "UnknownEntryTypeError",
                "physical entry type or reparse tag is missing or inconsistent",
            ))
            indeterminate_names.add(name)

        if name in ambiguous_names:
            continue

        modeled = model_by_name.get(name)
        if not modeled:
            unmodeled.append(physical)
            continue

        resource = modeled[0]
        compatible = (
            (entry_type == "directory" and isinstance(resource, Directory))
            or (entry_type == "file" and isinstance(resource, File))
            or (entry_type == "symbolic_link" and isinstance(resource, SymbolicLink))
            or (isinstance(resource, SpecialEntry) and entry_type == resource.kind.value)
        )
        if entry_type == "unknown":
            # The name is present, but its category cannot be established.
            continue
        if not compatible:
            conflicts.append(ComparisonTypeConflict(physical, resource))

    for name, resources in model_by_name.items():
        if name in observed_names or name in ambiguous_names or name in indeterminate_names:
            continue
        unobserved.extend(resources)

    elapsed_seconds = max(0.0, time.monotonic() - started_at)
    return ComparisonResult(
        directory=directory,
        unmodeled=tuple(unmodeled),
        unobserved=tuple(unobserved),
        type_conflicts=tuple(conflicts),
        errors=tuple(errors),
        examined_count=examined_count,
        completed=not errors,
        elapsed_seconds=elapsed_seconds,
    )


__all__ = [
    "ComparisonError",
    "ComparisonResult",
    "ComparisonTypeConflict",
    "PhysicalEntryObservation",
    "compare",
]
