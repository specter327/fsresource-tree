"""Physical directory discovery and model materialization."""
from __future__ import annotations
import math
import os
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from ..core.directory import Directory
from ..core.file import File
from ..core.symbolic_link import SymbolicLink
from ..core.special_entry import SpecialEntry, SpecialEntryKind
from ..providers import (
    DirectoryScanObservation, FilesystemProviderProtocol,
    require_provider_operation,
)


def _normalize_symlink_target(target: str, *, windows: bool | None = None) -> str:
    """Remove Win32 extended-length prefixes from ordinary drive and UNC paths.

    os.readlink may expose the \\\\?\\ namespace prefix on Windows. It is an
    API detail rather than part of the user-facing link target. Keep other
    device namespaces untouched because stripping their prefix changes meaning.
    """
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return target
    if target.startswith("\\\\?\\UNC\\"):
        return "\\\\" + target[8:]
    if (
        len(target) >= 7
        and target.startswith("\\\\?\\")
        and target[4].isalpha()
        and target[5:7] == ":\\"
    ):
        return target[4:]
    return target


class _SymlinkPolicyError(ValueError):
    """Raised when the configured symlink policy rejects an entry."""


class _SpecialEntryPolicyError(ValueError):
    """Raised when the configured special-entry policy rejects an entry."""


class _SpecialEntryClassificationError(ValueError):
    """Raised when a POSIX entry cannot be classified safely."""


def _is_posix_platform() -> bool:
    """Return whether POSIX mode predicates define this provider runtime."""
    return os.name == "posix"


@dataclass(frozen=True, slots=True)
class MountBoundary:
    """Point-in-time observation that a child directory crosses a mount."""

    directory: Directory
    parent_mount_id: int
    child_mount_id: int

    def __post_init__(self) -> None:
        if not isinstance(self.directory, Directory):
            raise TypeError("directory must be a Directory")
        for field in ("parent_mount_id", "child_mount_id"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{field} must be a non-negative integer")
        if self.parent_mount_id == self.child_mount_id:
            raise ValueError("mount boundary IDs must differ")


@dataclass(frozen=True, slots=True)
class ScanEntryError:
    """Immutable diagnostic for an operational error encountered during scan."""

    path: str
    error_type: str
    message: str

    def __post_init__(self) -> None:
        for field in ("path", "error_type", "message"):
            if not isinstance(getattr(self, field), str):
                raise TypeError(f"{field} must be a string")
        if not self.path:
            raise ValueError("path must not be empty")
        if not self.error_type:
            raise ValueError("error_type must not be empty")


@dataclass(frozen=True, slots=True)
class ScanResult:
    """Immutable summary of one physical directory scan."""
    directory: Directory
    discovered: tuple[Directory | File | SymbolicLink | SpecialEntry, ...]
    skipped: tuple[tuple[str, str], ...]
    mount_boundaries: tuple[MountBoundary, ...] = ()
    reused: tuple[Directory | File | SymbolicLink | SpecialEntry, ...] = ()
    errors: tuple[ScanEntryError, ...] = ()
    examined_count: int = 0
    completed: bool = True
    elapsed_seconds: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.examined_count, bool) or not isinstance(self.examined_count, int) or self.examined_count < 0:
            raise ValueError("examined_count must be a non-negative integer")
        if not isinstance(self.completed, bool):
            raise TypeError("completed must be a bool")
        if isinstance(self.elapsed_seconds, bool) or not isinstance(self.elapsed_seconds, (int, float)):
            raise TypeError("elapsed_seconds must be a number")
        if not math.isfinite(self.elapsed_seconds) or self.elapsed_seconds < 0:
            raise ValueError("elapsed_seconds must be finite and non-negative")

    @property
    def count(self) -> int:
        return len(self.discovered)


def _existing_child(directory: Directory, name: str):
    """Find a modeled child using its physical filename representation."""
    return next(
        (
            child for child in directory.children
            if (
                child.name
                if isinstance(child, (Directory, SymbolicLink))
                else child.filename() if isinstance(child, File) else child.name
            ) == name
        ),
        None,
    )


def scan(directory: Directory, *, provider: FilesystemProviderProtocol,
         recursive: bool = True,
         excluded_names: set[str] | frozenset[str] = frozenset(),
         exclude: Callable[[str, bool], bool] | None = None,
         on_error: str = "raise",
         symlink_policy: str = "skip",
         special_entry_policy: str = "skip") -> ScanResult:
    """Discover descendants through the configured filesystem provider.

    Physical enumeration is provider-owned: POSIX providers enumerate relative
    to pinned directory descriptors; path-based platforms retain their
    explicitly documented weaker race guarantees. Descendant links are never
    followed. POSIX special entries are skipped by default; the independent
    special_entry_policy can accept or reject them explicitly.
    """
    if not isinstance(directory, Directory):
        raise TypeError("directory must be a Directory")
    if not isinstance(recursive, bool):
        raise TypeError("recursive must be a bool")
    if on_error not in {"raise", "skip"}:
        raise ValueError("on_error must be 'raise' or 'skip'")
    if symlink_policy not in {"skip", "accept", "raise"}:
        raise ValueError("symlink_policy must be 'skip', 'accept' or 'raise'")
    if special_entry_policy not in {"skip", "accept", "raise"}:
        raise ValueError("special_entry_policy must be 'skip', 'accept' or 'raise'")
    if not isinstance(excluded_names, (set, frozenset)) or any(
        not isinstance(name, str) or not name for name in excluded_names
    ):
        raise TypeError("excluded_names must be a set of non-empty strings")
    if exclude is not None and not callable(exclude):
        raise TypeError("exclude must be callable or None")

    exists = require_provider_operation(provider, "exists")
    enumerate_entries = require_provider_operation(provider, "scan_entries")
    if not exists(directory):
        raise FileNotFoundError(f"physical directory does not exist: {directory.path()}")
    resolve = getattr(provider, "resolve", None)
    if not callable(resolve):
        raise TypeError("provider must expose resolve(resource) for diagnostics")

    started_at = time.monotonic()
    discovered: list[Directory | File | SymbolicLink | SpecialEntry] = []
    reused: list[Directory | File | SymbolicLink | SpecialEntry] = []
    skipped: list[tuple[str, str]] = []
    errors: list[ScanEntryError] = []
    mount_boundaries: list[MountBoundary] = []
    examined_count = 0
    completed = True
    stack: list[Directory] = [directory]

    while stack:
        current_model = stack.pop()
        try:
            observation = enumerate_entries(current_model)
            if not isinstance(observation, DirectoryScanObservation):
                raise TypeError(
                    "provider scan_entries() must return DirectoryScanObservation"
                )
        except OSError as error:
            if on_error == "raise":
                raise
            error_path = str(current_model.path())
            skipped.append((error_path, str(error)))
            errors.append(ScanEntryError(error_path, type(error).__name__, str(error)))
            completed = False
            continue

        current_path = resolve(current_model, allow_missing=False)
        for entry in observation.entries:
            examined_count += 1
            name = entry.name
            info = entry.info
            target = entry.symlink_target
            entry_path = str(current_path / name)
            try:
                attributes = getattr(info, "st_file_attributes", 0)
                reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
                is_symlink = stat.S_ISLNK(info.st_mode)
                is_reparse_point = bool(attributes & reparse_flag)
                if is_reparse_point:
                    tag = getattr(info, "st_reparse_tag", None)
                    symlink_tag = getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)
                    mount_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
                    if tag == symlink_tag and is_symlink:
                        reason = "symbolic link or reparse point"
                    elif tag == symlink_tag:
                        skipped.append((entry_path, "Windows reparse point tag unavailable"))
                        continue
                    elif tag == mount_tag:
                        skipped.append((entry_path, f"Windows mount-point reparse point (tag=0x{tag:08X})"))
                        continue
                    elif isinstance(tag, int) and not isinstance(tag, bool) and 0 <= tag <= 0xFFFFFFFF:
                        skipped.append((entry_path, f"Windows other reparse point (tag=0x{tag:08X})"))
                        continue
                    else:
                        skipped.append((entry_path, "Windows reparse point tag unavailable"))
                        continue
                elif is_symlink:
                    reason = "symbolic link or reparse point"
                else:
                    reason = None
                if is_symlink and reason is not None:
                    if symlink_policy == "raise":
                        raise _SymlinkPolicyError(f"{reason}: {entry_path}")
                    if symlink_policy == "accept":
                        if name in excluded_names or (exclude is not None and exclude(name, False)):
                            skipped.append((entry_path, "excluded by scan policy"))
                            continue
                        if target is None:
                            raise OSError(f"symbolic-link target unavailable: {entry_path}")
                        existing = _existing_child(current_model, name)
                        normalized_target = _normalize_symlink_target(target)
                        if existing is not None:
                            if not isinstance(existing, SymbolicLink) or existing.target != normalized_target:
                                raise TypeError(f"model/physical type conflict at {entry_path!r}")
                            reused.append(existing)
                        else:
                            resource = SymbolicLink(name=name, target=normalized_target, parent=current_model)
                            discovered.append(resource)
                        continue
                    skipped.append((entry_path, reason))
                    continue
                if reason is not None:
                    skipped.append((entry_path, reason))
                    continue

                is_directory = stat.S_ISDIR(info.st_mode)
                is_file = stat.S_ISREG(info.st_mode)
                special_kind = None
                if not (is_directory or is_file):
                    mode = info.st_mode
                    is_posix = _is_posix_platform()
                    if is_posix and stat.S_ISFIFO(mode):
                        special_kind = SpecialEntryKind.FIFO
                    elif is_posix and stat.S_ISSOCK(mode):
                        special_kind = SpecialEntryKind.SOCKET
                    elif is_posix and stat.S_ISCHR(mode):
                        special_kind = SpecialEntryKind.CHARACTER_DEVICE
                    elif is_posix and stat.S_ISBLK(mode):
                        special_kind = SpecialEntryKind.BLOCK_DEVICE
                    else:
                        if is_posix and special_entry_policy == "raise":
                            raise _SpecialEntryPolicyError(
                                f"unsupported POSIX special entry type: {entry_path}"
                            )
                        skipped.append((entry_path, "unsupported filesystem entry type"))
                        continue

                    if special_entry_policy == "raise":
                        raise _SpecialEntryPolicyError(
                            f"POSIX special entry ({special_kind.value}): {entry_path}"
                        )
                    if special_entry_policy == "skip":
                        skipped.append((entry_path, "unsupported filesystem entry type"))
                        continue

                if name in excluded_names or (
                    exclude is not None and exclude(name, is_directory)
                ):
                    skipped.append((entry_path, "excluded by scan policy"))
                    continue

                existing = _existing_child(current_model, name)
                if special_kind is not None:
                    device_major = device_minor = None
                    if special_kind in {
                        SpecialEntryKind.CHARACTER_DEVICE,
                        SpecialEntryKind.BLOCK_DEVICE,
                    }:
                        try:
                            device_number = info.st_rdev
                            device_major = os.major(device_number)
                            device_minor = os.minor(device_number)
                        except (AttributeError, TypeError, ValueError, OverflowError) as error:
                            raise _SpecialEntryClassificationError(
                                f"device number unavailable for {entry_path}: {error}"
                            ) from error
                    if existing is not None:
                        if not isinstance(existing, SpecialEntry):
                            raise TypeError(f"model/physical type conflict at {entry_path!r}")
                        if (
                            existing.kind is not special_kind
                            or existing.device_major != device_major
                            or existing.device_minor != device_minor
                        ):
                            raise TypeError(
                                f"model/physical special-entry conflict at {entry_path!r}"
                            )
                        reused.append(existing)
                    else:
                        discovered.append(SpecialEntry(
                            name=name,
                            kind=special_kind,
                            device_major=device_major,
                            device_minor=device_minor,
                            parent=current_model,
                        ))
                    continue

                expected_type = Directory if is_directory else File
                if existing is not None:
                    if not isinstance(existing, expected_type):
                        raise TypeError(f"model/physical type conflict at {entry_path!r}")
                    resource = existing
                    reused.append(existing)
                elif is_directory:
                    resource = Directory(name=name, parent=current_model)
                    discovered.append(resource)
                else:
                    suffix = Path(name).suffix
                    if suffix == ".":
                        resource = File(name=name, parent=current_model)
                    else:
                        base_name = name[:-len(suffix)] if suffix else name
                        resource = File(
                            name=base_name,
                            extension=suffix[1:] or None,
                            parent=current_model,
                        )
                    discovered.append(resource)

                if (
                    is_directory
                    and observation.parent_mount_id is not None
                    and entry.mount_id is not None
                    and observation.parent_mount_id != entry.mount_id
                ):
                    mount_boundaries.append(MountBoundary(
                        directory=resource,
                        parent_mount_id=observation.parent_mount_id,
                        child_mount_id=entry.mount_id,
                    ))
                if is_directory and recursive:
                    stack.append(resource)
            except (OSError, ValueError, TypeError) as error:
                if isinstance(error, (_SymlinkPolicyError, _SpecialEntryPolicyError)):
                    raise
                if on_error == "raise":
                    raise
                skipped.append((entry_path, str(error)))
                errors.append(ScanEntryError(entry_path, type(error).__name__, str(error)))
                completed = False

    elapsed_seconds = max(0.0, time.monotonic() - started_at)
    return ScanResult(
        directory=directory,
        discovered=tuple(discovered),
        skipped=tuple(skipped),
        mount_boundaries=tuple(mount_boundaries),
        reused=tuple(reused),
        errors=tuple(errors),
        examined_count=examined_count,
        completed=completed,
        elapsed_seconds=elapsed_seconds,
    )


__all__ = ["MountBoundary", "ScanEntryError", "ScanResult", "scan"]
