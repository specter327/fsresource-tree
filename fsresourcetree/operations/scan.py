"""Physical directory discovery and model materialization."""
from __future__ import annotations
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from ..core.directory import Directory
from ..core.file import File
from ..core.symbolic_link import SymbolicLink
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
class ScanResult:
    """Immutable summary of one physical directory scan."""
    directory: Directory
    discovered: tuple[Directory | File | SymbolicLink, ...]
    skipped: tuple[tuple[str, str], ...]
    mount_boundaries: tuple[MountBoundary, ...] = ()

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
                else child.filename()
            ) == name
        ),
        None,
    )


def scan(directory: Directory, *, provider: FilesystemProviderProtocol,
         recursive: bool = True,
         excluded_names: set[str] | frozenset[str] = frozenset(),
         exclude: Callable[[str, bool], bool] | None = None,
         on_error: str = "raise",
         symlink_policy: str = "skip") -> ScanResult:
    """Discover descendants through the configured filesystem provider.

    Physical enumeration is provider-owned: POSIX providers enumerate relative
    to pinned directory descriptors; path-based platforms retain their
    explicitly documented weaker race guarantees. Descendant links are never
    followed.
    """
    if not isinstance(directory, Directory):
        raise TypeError("directory must be a Directory")
    if not isinstance(recursive, bool):
        raise TypeError("recursive must be a bool")
    if on_error not in {"raise", "skip"}:
        raise ValueError("on_error must be 'raise' or 'skip'")
    if symlink_policy not in {"skip", "accept", "raise"}:
        raise ValueError("symlink_policy must be 'skip', 'accept' or 'raise'")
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

    discovered: list[Directory | File | SymbolicLink] = []
    skipped: list[tuple[str, str]] = []
    mount_boundaries: list[MountBoundary] = []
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
            skipped.append((str(current_model.path()), str(error)))
            continue

        current_path = resolve(current_model, allow_missing=False)
        for entry in observation.entries:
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
                        reason = f"Windows symbolic-link reparse point (tag=0x{tag:08X})"
                    elif tag == symlink_tag:
                        skipped.append((
                            entry_path,
                            "Windows reparse point tag unavailable",
                        ))
                        continue
                    elif tag == mount_tag:
                        skipped.append((
                            entry_path,
                            f"Windows mount-point reparse point (tag=0x{tag:08X})",
                        ))
                        continue
                    elif (
                        isinstance(tag, int)
                        and not isinstance(tag, bool)
                        and 0 <= tag <= 0xFFFFFFFF
                    ):
                        skipped.append((
                            entry_path,
                            f"Windows other reparse point (tag=0x{tag:08X})",
                        ))
                        continue
                    else:
                        skipped.append((
                            entry_path,
                            "Windows reparse point tag unavailable",
                        ))
                        continue
                elif is_symlink:
                    reason = "symbolic link or reparse point"
                else:
                    reason = None

                if is_symlink and reason is not None:
                    if symlink_policy == "raise":
                        raise _SymlinkPolicyError(f"{reason}: {entry_path}")
                    if symlink_policy == "accept":
                        if name in excluded_names or (
                            exclude is not None and exclude(name, False)
                        ):
                            skipped.append((entry_path, "excluded by scan policy"))
                            continue
                        if target is None:
                            raise OSError(f"symbolic-link target unavailable: {entry_path}")
                        existing = _existing_child(current_model, name)
                        normalized_target = _normalize_symlink_target(target)
                        if existing is not None:
                            if not isinstance(existing, SymbolicLink) or existing.target != normalized_target:
                                raise TypeError(f"model/physical type conflict at {entry_path!r}")
                        else:
                            resource = SymbolicLink(
                                name=name,
                                target=normalized_target,
                                parent=current_model,
                            )
                            discovered.append(resource)
                        continue
                    skipped.append((entry_path, reason))
                    continue
                if reason is not None:
                    skipped.append((entry_path, reason))
                    continue

                is_directory = stat.S_ISDIR(info.st_mode)
                is_file = stat.S_ISREG(info.st_mode)
                if not (is_directory or is_file):
                    skipped.append((entry_path, "unsupported filesystem entry type"))
                    continue
                if name in excluded_names or (
                    exclude is not None and exclude(name, is_directory)
                ):
                    skipped.append((entry_path, "excluded by scan policy"))
                    continue

                existing = _existing_child(current_model, name)
                expected_type = Directory if is_directory else File
                if existing is not None:
                    if not isinstance(existing, expected_type):
                        raise TypeError(f"model/physical type conflict at {entry_path!r}")
                    resource = existing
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
                if isinstance(error, _SymlinkPolicyError):
                    raise
                if on_error == "raise":
                    raise
                skipped.append((entry_path, str(error)))

    return ScanResult(
        directory=directory,
        discovered=tuple(discovered),
        skipped=tuple(skipped),
        mount_boundaries=tuple(mount_boundaries),
    )


__all__ = ["MountBoundary", "ScanResult", "scan"]
