"""Confined local filesystem access for filesystem resources.

The provider maps one logical Directory root to one existing physical directory.
It rejects path components, symbolic links and reparse-like entries instead of
following them. Operations are intentionally scoped below the configured root.
"""

from __future__ import annotations

import ctypes
import errno
import os
import re
import secrets
import stat
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING


class _Timespec(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]


def _datetime_timespec(value: datetime) -> _Timespec:
    """Convert an aware datetime to a native timespec without float arithmetic."""
    if not isinstance(value, datetime):
        raise TypeError("timestamps must be datetime instances")
    if value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    normalized = value.astimezone(timezone.utc)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = normalized - epoch
    nanoseconds = (
        (delta.days * 86400 + delta.seconds) * 1_000_000_000
        + delta.microseconds * 1_000
    )
    seconds, remainder = divmod(nanoseconds, 1_000_000_000)
    return _Timespec(seconds, remainder)

from ..profile import FilesystemProfile, PhysicalFileIdentity, PhysicalProfile
from ..exceptions import UnsupportedOperationError, UnsupportedPlatformError
from .contract import (
    DirectoryEntryObservation, DirectoryScanObservation, FinalEntryHandling,
    NamespaceAtomicity, ObjectIdentity, OperationGuarantees, PartialEffects,
    PathAnchoring, ProviderCapabilities,
)

if TYPE_CHECKING:
    from ..core.directory import Directory
    from ..core.file import File


_MOUNTINFO_ESCAPES = {
    "040": " ",
    "011": chr(9),
    "012": chr(10),
    "134": chr(92),
}


def _parse_fdinfo_mount_id(content: str) -> int:
    """Return the unique Linux mount ID from one procfs fdinfo document."""
    matches = [
        line.partition(":")[2].strip()
        for line in content.splitlines()
        if line.startswith("mnt_id:")
    ]
    if len(matches) != 1 or not matches[0].isdigit():
        raise ValueError("fdinfo does not contain one valid mnt_id")
    return int(matches[0])


def _decode_mountinfo_path(value: str) -> str:
    """Decode the four octal escapes defined for mountinfo path fields."""
    def replace(match: re.Match[str]) -> str:
        code = match.group(1)
        if code not in _MOUNTINFO_ESCAPES:
            raise ValueError("unsupported mountinfo path escape")
        return _MOUNTINFO_ESCAPES[code]

    return re.sub(r"\\([0-7]{3})", replace, value)


def _parse_mountinfo(content: str, mount_id: int) -> tuple[str, str]:
    """Return (filesystem type, mount point) for one exact mount ID."""
    matches: list[tuple[str, str]] = []
    for line in content.splitlines():
        left, separator, right = line.partition(" - ")
        if not separator:
            continue
        left_fields = left.split()
        right_fields = right.split()
        if len(left_fields) < 6 or len(right_fields) < 3:
            continue
        if not left_fields[0].isdigit():
            continue
        if int(left_fields[0]) != mount_id:
            continue
        matches.append((
            right_fields[0],
            _decode_mountinfo_path(left_fields[4]),
        ))
    if len(matches) != 1:
        raise ValueError("mount ID is missing or ambiguous in mountinfo")
    filesystem_type, mount_point = matches[0]
    if not filesystem_type:
        raise ValueError("mountinfo filesystem type is empty")
    return filesystem_type, mount_point


class FilesystemProvider:
    """Access resources beneath a single, pre-existing directory boundary."""

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        resource_root: Directory,
    ) -> None:
        from ..core.directory import Directory

        if not isinstance(resource_root, Directory):
            raise TypeError("resource_root must be a Directory")
        self._platform = "termux" if os.environ.get("TERMUX_VERSION") else sys.platform
        if self._platform not in {"linux", "termux", "win32"}:
            raise UnsupportedPlatformError(
                f"no filesystem provider is implemented for platform: {self._platform}"
            )
        self._resource_root = resource_root
        self._monitor_lock = threading.RLock()
        self._active_monitors = set()
        self._monitor_closed = False
        self._creation_identities: dict[tuple[str, ...], int] = {}
        self._set_permissions_disabled = False
        self._set_permissions_unsupported_mounts: set[int] = set()
        self._set_ownership_disabled = False
        self._set_ownership_unsupported_mounts: set[int] = set()
        candidate = Path(root).expanduser()
        try:
            root_info = candidate.lstat()
        except FileNotFoundError:
            raise FileNotFoundError(candidate) from None
        if self._is_reparse_point(root_info) or not candidate.is_dir():
            raise NotADirectoryError(candidate)
        initial_identity = (root_info.st_dev, root_info.st_ino)
        self._root = candidate.resolve(strict=True)
        resolved_root_info = self._root.lstat()
        if self._is_reparse_point(resolved_root_info) or not stat.S_ISDIR(resolved_root_info.st_mode):
            raise NotADirectoryError(self._root)
        resolved_identity = (resolved_root_info.st_dev, resolved_root_info.st_ino)
        if resolved_identity != initial_identity:
            raise ValueError("configured filesystem root changed during provider initialization")
        # Retain the identity for path-based checks and verify it again after
        # opening the POSIX descriptor, closing the initialization race.
        self._root_identity = resolved_identity
        self._descriptor_mode = (
            os.name == "posix"
            and hasattr(os, "O_NOFOLLOW")
            and os.open in os.supports_dir_fd
            and os.stat in os.supports_dir_fd
        )
        self._root_fd: int | None = None
        self._libc = None
        self._utimensat = None
        self._set_times_disabled = False
        self._set_times_unsupported_mount_ids: set[int] = set()
        self._fchmodat2 = None
        self._fchownat_libc = None
        self._fchownat = None
        self._fchmodat2_number = 452
        if self._descriptor_mode:
            flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
            descriptor = os.open(self._root, flags)
            try:
                opened_info = os.fstat(descriptor)
                opened_identity = (opened_info.st_dev, opened_info.st_ino)
                if opened_identity != self._root_identity:
                    raise ValueError("configured filesystem root changed before descriptor pinning")
            except BaseException:
                os.close(descriptor)
                raise
            self._root_fd = descriptor
        self._initialize_set_times_native()
        self._initialize_set_permissions_native()
        self._initialize_set_ownership_native()
        # Bind only after initialization succeeds; failed construction must not
        # leave a partially initialized provider attached to the resource tree.
        resource_root.bind_provider(self)

    @property
    def path_anchoring(self) -> PathAnchoring:
        """Return the configured provider's actual path-resolution mechanism."""
        return (
            PathAnchoring.DESCRIPTOR_RELATIVE
            if self._descriptor_mode
            else PathAnchoring.VALIDATED_PATH
        )

    @property
    def capabilities(self) -> ProviderCapabilities:
        """Describe operations and metadata supported by this provider instance."""
        metadata_fields = {
            "exists", "entry_type", "size", "last_access_time",
            "last_modified_time", "permissions", "device_id", "inode",
            "link_count",
        }
        if hasattr(os.stat_result, "st_birthtime") or os.name == "nt":
            metadata_fields.add("creation_time")
        if hasattr(os.stat_result, "st_uid"):
            metadata_fields.add("owner_id")
        if hasattr(os.stat_result, "st_gid"):
            metadata_fields.add("group_id")
        if os.name == "posix":
            if hasattr(os.stat_result, "st_blocks"):
                metadata_fields.add("allocated_size")
            if hasattr(os.stat_result, "st_ctime"):
                metadata_fields.add("metadata_change_time")
            if hasattr(os.stat_result, "st_blksize"):
                metadata_fields.add("preferred_io_block_size")
        if hasattr(os.stat_result, "st_flags"):
            metadata_fields.add("native_attributes")
        if hasattr(os.stat_result, "st_file_attributes"):
            metadata_fields.add("native_attributes")
        filesystem_fields: set[str] = set()
        if self._descriptor_mode and os.name == "posix" and hasattr(os, "fstatvfs"):
            statvfs_result = getattr(os, "statvfs_result", None)
            if statvfs_result is not None:
                if hasattr(os.stat_result, "st_dev"):
                    filesystem_fields.add("device_id")
                if hasattr(statvfs_result, "f_blocks") and hasattr(statvfs_result, "f_frsize"):
                    filesystem_fields.add("capacity_bytes")
                if hasattr(statvfs_result, "f_bfree") and hasattr(statvfs_result, "f_frsize"):
                    filesystem_fields.add("free_bytes")
                if hasattr(statvfs_result, "f_bavail") and hasattr(statvfs_result, "f_frsize"):
                    filesystem_fields.add("available_bytes")
                for native_name, public_name in (
                    ("f_blocks", "total_blocks"),
                    ("f_bfree", "free_blocks"),
                    ("f_bavail", "available_blocks"),
                    ("f_frsize", "fragment_size_bytes"),
                    ("f_bsize", "preferred_io_block_size_bytes"),
                ):
                    if hasattr(statvfs_result, native_name):
                        filesystem_fields.add(public_name)
                if self._root_fd is not None:
                    root_mount_id = self._filesystem_mount_id(self._root_fd)
                    if root_mount_id is not None:
                        filesystem_fields.add("mount_id")
                    mount_details = self._filesystem_mount_details_for_id(root_mount_id)
                    if mount_details is not None:
                        filesystem_fields.update({"filesystem_type", "mount_point"})
        elif os.name == "nt":
            filesystem_fields.update({"capacity_bytes", "free_bytes"})
            if hasattr(os.stat_result, "st_dev"):
                filesystem_fields.add("device_id")
        operations = {
            "create", "exists", "delete", "delete_tree", "purge",
            "profile", "move", "copy_file", "create_exclusive", "scan_entries",
        }
        if filesystem_fields:
            operations.add("filesystem_profile")
        if self._descriptor_mode and os.name == "posix" and (
            hasattr(os.stat_result, "st_dev") and hasattr(os.stat_result, "st_ino")
        ):
            operations.add("file_identity")
        if self._supports_access_checks:
            operations.add("access")
        if self._supports_set_times:
            operations.add("set_times")
        if self._supports_set_permissions:
            operations.add("set_permissions")
        if self._supports_set_ownership:
            operations.add("set_ownership")
        # Every advertised provider operation receives an immutable record.
        # Non-mutating operations leave inapplicable dimensions unspecified.
        operation_guarantees = {
            name: OperationGuarantees(path_anchoring=self.path_anchoring)
            for name in operations
        }
        posix_descriptor = self._descriptor_mode and os.name == "posix"
        operation_guarantees["move"] = OperationGuarantees(
            path_anchoring=self.path_anchoring,
            final_entry=FinalEntryHandling.NO_FOLLOW,
            object_identity=ObjectIdentity.PATH_LOOKUP_ONLY,
            atomicity=(
                NamespaceAtomicity.SINGLE_NAMESPACE_TRANSITION
                if posix_descriptor
                else NamespaceAtomicity.NOT_GUARANTEED
            ),
            # This record describes the provider's physical operation only.
            # The public facade's later in-memory model update is a separate step.
            partial_effects=(
                PartialEffects.NO_PHYSICAL_EFFECT_ON_REPORTED_FAILURE
                if posix_descriptor
                else PartialEffects.PARTIAL_EFFECTS_POSSIBLE
            ),
        )
        operation_guarantees["copy_file"] = OperationGuarantees(
            path_anchoring=self.path_anchoring,
            final_entry=FinalEntryHandling.NO_FOLLOW,
            object_identity=(
                ObjectIdentity.CREATION_TOKEN_FOR_ROLLBACK
                if posix_descriptor
                else ObjectIdentity.PATH_LOOKUP_ONLY
            ),
            atomicity=NamespaceAtomicity.MULTI_STEP_NON_ATOMIC,
            partial_effects=PartialEffects.PARTIAL_EFFECTS_POSSIBLE,
        )
        operation_guarantees["create_exclusive"] = OperationGuarantees(
            path_anchoring=self.path_anchoring,
            final_entry=FinalEntryHandling.NO_FOLLOW,
            object_identity=(
                ObjectIdentity.CREATION_TOKEN_FOR_ROLLBACK
                if posix_descriptor
                else ObjectIdentity.PATH_LOOKUP_ONLY
            ),
            atomicity=(
                NamespaceAtomicity.MULTI_STEP_NON_ATOMIC
                if posix_descriptor
                else NamespaceAtomicity.SINGLE_NAMESPACE_TRANSITION
            ),
            partial_effects=(
                PartialEffects.PARTIAL_EFFECTS_REPORTED_AND_PRESERVED
                if posix_descriptor
                else PartialEffects.NO_PHYSICAL_EFFECT_ON_REPORTED_FAILURE
            ),
        )
        operation_guarantees["delete"] = OperationGuarantees(
            path_anchoring=self.path_anchoring,
            final_entry=FinalEntryHandling.NO_FOLLOW,
            object_identity=(
                ObjectIdentity.PINNED_FOR_MUTATION
                if posix_descriptor
                else ObjectIdentity.PATH_LOOKUP_ONLY
            ),
            atomicity=NamespaceAtomicity.MULTI_STEP_NON_ATOMIC,
            partial_effects=(
                PartialEffects.PARTIAL_EFFECTS_REPORTED_AND_PRESERVED
                if posix_descriptor
                else PartialEffects.PARTIAL_EFFECTS_POSSIBLE
            ),
        )
        for operation in ("delete_tree", "purge"):
            operation_guarantees[operation] = OperationGuarantees(
                path_anchoring=self.path_anchoring,
                final_entry=FinalEntryHandling.NO_FOLLOW,
                object_identity=(
                    ObjectIdentity.PINNED_FOR_MUTATION
                    if posix_descriptor
                    else ObjectIdentity.PATH_LOOKUP_ONLY
                ),
                atomicity=NamespaceAtomicity.MULTI_STEP_NON_ATOMIC,
                partial_effects=(
                    PartialEffects.PARTIAL_EFFECTS_REPORTED_AND_PRESERVED
                    if posix_descriptor
                    else PartialEffects.PARTIAL_EFFECTS_POSSIBLE
                ),
            )
        return ProviderCapabilities(
            platform=self._platform,
            filesystem=None,
            path_anchoring=self.path_anchoring,
            operations=frozenset(operations),
            metadata_fields=frozenset(metadata_fields),
            filesystem_fields=frozenset(filesystem_fields),
            operation_guarantees=operation_guarantees,
        )

    def _initialize_set_times_native(self) -> None:
        """Load the 64-bit Linux descriptor-bound timestamp primitive.

        This is deliberately excluded from Android/Termux and from path-based
        providers. Runtime-level syscall absence is learned globally; errors
        that may be specific to a filesystem or entry do not disable the
        provider-wide capability.
        """
        if not (
            self._platform == "linux"
            and sys.platform == "linux"
            and os.name == "posix"
            and self._descriptor_mode
            and self._root_fd is not None
            and hasattr(os, "O_PATH")
            and hasattr(os, "O_NOFOLLOW")
            and ctypes.sizeof(ctypes.c_long) == 8
        ):
            return
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            function = libc.utimensat
            function.argtypes = (
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.POINTER(_Timespec),
                ctypes.c_int,
            )
            function.restype = ctypes.c_int
        except (AttributeError, OSError):
            return
        self._libc = libc
        self._utimensat = function

    @property
    def _supports_set_times(self) -> bool:
        return self._utimensat is not None and not self._set_times_disabled

    def _invoke_utimensat(self, descriptor: int, times: ctypes.Array) -> None:
        """Apply two timestamps to the object pinned by descriptor."""
        if self._utimensat is None:
            raise UnsupportedOperationError(
                "descriptor-bound set_times is unavailable on this runtime"
            )
        ctypes.set_errno(0)
        result = self._utimensat(descriptor, b"", times, 0x1000)  # AT_EMPTY_PATH
        if result != 0:
            error = ctypes.get_errno() or errno.EIO
            raise OSError(error, os.strerror(error))

    def set_times(
        self,
        resource: Directory | File,
        access_time: datetime,
        modification_time: datetime,
    ) -> None:
        """Set access and modification times on one descriptor-pinned entry.

        Only GNU/Linux runtimes with a 64-bit libc utimensat ABI are eligible.
        The final object is opened with O_PATH|O_NOFOLLOW and validated with
        fstat; no pathname-based fallback is permitted.
        """
        from ..core.directory import Directory
        from ..core.file import File

        if not isinstance(resource, (Directory, File)):
            raise TypeError("resource must be a Directory or File")
        access = _datetime_timespec(access_time)
        modification = _datetime_timespec(modification_time)
        if not self._supports_set_times:
            raise UnsupportedOperationError(
                "filesystem provider does not support descriptor-bound set_times"
            )
        if self._root_fd is None:
            raise RuntimeError("provider descriptor is closed or unavailable")

        relative = self.relative_path(resource)
        if not relative.parts:
            descriptor = os.dup(self._root_fd)
        else:
            parent_fd, name = self._open_parent_fd(relative, search_only=True)
            try:
                flags = (
                    os.O_PATH | os.O_NOFOLLOW
                    | getattr(os, "O_CLOEXEC", 0)
                )
                if isinstance(resource, Directory):
                    flags |= getattr(os, "O_DIRECTORY", 0)
                descriptor = os.open(name, flags, dir_fd=parent_fd)
            finally:
                os.close(parent_fd)

        try:
            info = os.fstat(descriptor)
            if self._is_reparse_point(info):
                raise ValueError("set_times refuses symbolic links and reparse points")
            if isinstance(resource, Directory) and not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError(self._root / relative)
            if isinstance(resource, File) and not stat.S_ISREG(info.st_mode):
                if stat.S_ISDIR(info.st_mode):
                    raise IsADirectoryError(self._root / relative)
                raise ValueError("set_times supports only regular files and directories")

            mount_id = self._filesystem_mount_id(descriptor)
            if (
                mount_id is not None
                and mount_id in self._set_times_unsupported_mount_ids
            ):
                raise UnsupportedOperationError(
                    "the resource mount does not support descriptor-bound set_times"
                )

            times = (_Timespec * 2)(access, modification)
            try:
                self._invoke_utimensat(descriptor, times)
            except OSError as exc:
                # Once the native mutation was attempted, discard cached
                # metadata even on failure: the outcome must not be represented
                # by a potentially stale PhysicalProfile.
                resource._physical_profile = None
                if exc.errno == errno.ENOSYS:
                    # ENOSYS means the native syscall is unavailable in this
                    # runtime/kernel, independent of the target mount.
                    self._set_times_disabled = True
                    raise UnsupportedOperationError(
                        "the Linux runtime does not provide descriptor-bound set_times"
                    ) from exc
                unsupported_errors = {
                    getattr(errno, "EOPNOTSUPP", errno.EINVAL),
                    getattr(errno, "ENOTSUP", errno.EINVAL),
                }
                if exc.errno in unsupported_errors:
                    # These errors describe an unsupported operation on this
                    # mount. Cache the negative result only when mount identity
                    # is known; never poison the provider-wide capability.
                    if mount_id is not None:
                        self._set_times_unsupported_mount_ids.add(mount_id)
                    raise UnsupportedOperationError(
                        "the resource mount does not support descriptor-bound set_times"
                    ) from exc
                if exc.errno == errno.EINVAL:
                    # EINVAL is ambiguous: it may reflect an invalid syscall
                    # interface or an entry-specific condition. Do not infer a
                    # mount-wide or provider-wide capability failure.
                    raise UnsupportedOperationError(
                        "descriptor-bound set_times was rejected for this resource; support remains undetermined"
                    ) from exc
                raise
            resource._physical_profile = None
        finally:
            os.close(descriptor)

    def _initialize_set_permissions_native(self) -> None:
        """Load fchmodat2 only on the explicitly validated GNU/Linux ABI."""
        if not (
            self._platform == "linux"
            and sys.platform == "linux"
            and os.name == "posix"
            and self._descriptor_mode
            and self._root_fd is not None
            and hasattr(os, "O_PATH")
            and hasattr(os, "O_NOFOLLOW")
            and ctypes.sizeof(ctypes.c_long) == 8
            and getattr(os, "uname", lambda: None)() is not None
            and os.uname().machine.lower() in {"x86_64", "amd64"}
        ):
            return
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            syscall = libc.syscall
            syscall.restype = ctypes.c_long
        except (AttributeError, OSError):
            return
        self._fchmodat2 = syscall
        self._fchmodat2_number = 452

    @property
    def _supports_set_permissions(self) -> bool:
        """Whether the validated GNU/Linux fchmodat2 syscall ABI is callable."""
        return (
            self._platform == "linux"
            and self._descriptor_mode
            and not self._set_permissions_disabled
            and self._fchmodat2 is not None
            and self._fchmodat2_number == 452
            and ctypes.sizeof(ctypes.c_void_p) == 8
            and hasattr(os, "O_PATH")
            and self._root_fd is not None
        )

    def _initialize_set_ownership_native(self) -> None:
        """Load libc fchownat only on the validated GNU/Linux x86_64 ABI."""
        if not (
            self._platform == "linux"
            and sys.platform == "linux"
            and os.name == "posix"
            and self._descriptor_mode
            and self._root_fd is not None
            and hasattr(os, "O_PATH")
            and hasattr(os, "O_NOFOLLOW")
            and ctypes.sizeof(ctypes.c_long) == 8
            and ctypes.sizeof(ctypes.c_uint) == 4
            and getattr(os, "uname", lambda: None)() is not None
            and os.uname().machine.lower() in {"x86_64", "amd64"}
        ):
            return
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            function = libc.fchownat
            function.argtypes = (
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_int,
            )
            function.restype = ctypes.c_int
        except (AttributeError, OSError):
            return
        self._fchownat_libc = libc
        self._fchownat = function

    @property
    def _supports_set_ownership(self) -> bool:
        """Whether the validated descriptor-bound fchownat ABI is available."""
        return (
            self._platform == "linux"
            and sys.platform == "linux"
            and self._descriptor_mode
            and not self._set_ownership_disabled
            and self._fchownat is not None
            and ctypes.sizeof(ctypes.c_void_p) == 8
            and ctypes.sizeof(ctypes.c_uint) == 4
            and hasattr(os, "O_PATH")
            and self._root_fd is not None
        )

    def _invoke_fchownat(
        self, descriptor: int, uid: int | None, gid: int | None
    ) -> None:
        """Change IDs on the exact object pinned by an O_PATH descriptor."""
        if self._fchownat is None:
            raise UnsupportedOperationError(
                "descriptor-bound set_ownership is unavailable on this runtime"
            )
        unchanged = (1 << 32) - 1
        native_uid = unchanged if uid is None else uid
        native_gid = unchanged if gid is None else gid
        ctypes.set_errno(0)
        result = self._fchownat(
            descriptor,
            b"",
            native_uid,
            native_gid,
            0x1000 | 0x100,  # AT_EMPTY_PATH | AT_SYMLINK_NOFOLLOW
        )
        if result != 0:
            error = ctypes.get_errno() or errno.EIO
            raise OSError(error, os.strerror(error))

    @property
    def _supports_access_checks(self) -> bool:
        """Whether access checks can preserve this provider's confinement model."""
        if not self._descriptor_mode:
            # The Windows/path-based implementation already uses path checks.
            return True
        return (
            os.access in os.supports_dir_fd
            and os.access in os.supports_follow_symlinks
        )

    def close(self) -> None:
        """Release the provider's pinned root descriptor and unbind the root."""
        with self._monitor_lock:
            if self._active_monitors:
                raise RuntimeError(
                    "stop all directory filesystem monitors before closing their provider"
                )
            self._monitor_closed = True
            for descriptor in self._creation_identities.values():
                try:
                    os.close(descriptor)
                except OSError:
                    pass
            self._creation_identities.clear()
            if self._root_fd is not None:
                os.close(self._root_fd)
                self._root_fd = None
            if getattr(self._resource_root, "_filesystem_provider", None) is self:
                del self._resource_root._filesystem_provider

    def __enter__(self) -> FilesystemProvider:
        if self._descriptor_mode and self._root_fd is None:
            raise RuntimeError("provider descriptor is closed")
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    @staticmethod
    def _open_parent_at(
        root_fd: int,
        parts: tuple[str, ...],
        *,
        directory_flags: int | None = None,
    ) -> tuple[int, str]:
        if not parts:
            raise ValueError("the provider root has no parent resource")
        flags = (
            os.O_RDONLY if directory_flags is None else directory_flags
        ) | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
        current = os.dup(root_fd)
        try:
            for part in parts[:-1]:
                next_fd = os.open(part, flags, dir_fd=current)
                os.close(current)
                current = next_fd
            return current, parts[-1]
        except BaseException:
            os.close(current)
            raise

    def _open_parent_fd(
        self,
        relative: Path,
        *,
        search_only: bool = False,
    ) -> tuple[int, str]:
        if self._root_fd is None:
            raise RuntimeError("provider descriptor is closed or unavailable")
        directory_flags = None
        if search_only:
            # O_PATH (Linux/Android) and O_SEARCH (where exposed) permit
            # descriptor-relative traversal without requiring directory read
            # permission. O_RDONLY remains the portable fallback.
            directory_flags = getattr(
                os, "O_PATH", getattr(os, "O_SEARCH", os.O_RDONLY)
            )
        return self._open_parent_at(
            self._root_fd,
            tuple(relative.parts),
            directory_flags=directory_flags,
        )

    def _open_directory_fd(self, relative: Path) -> int:
        """Open a directory beneath the pinned root and return its descriptor."""
        if self._root_fd is None:
            raise RuntimeError("provider descriptor is closed or unavailable")
        if not relative.parts:
            return os.dup(self._root_fd)
        parent_fd, name = self._open_parent_fd(relative)
        try:
            return os.open(
                name,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW,
                dir_fd=parent_fd,
            )
        finally:
            os.close(parent_fd)

    def _stat_relative(
        self,
        relative: Path,
        *,
        search_only: bool = False,
    ) -> os.stat_result:
        if self._root_fd is None:
            raise RuntimeError("provider descriptor is closed or unavailable")
        if not relative.parts:
            return os.fstat(self._root_fd)
        parent_fd, name = self._open_parent_fd(relative, search_only=search_only)
        try:
            return os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        finally:
            os.close(parent_fd)

    def _exists_relative(self, relative: Path) -> bool:
        try:
            info = self._stat_relative(relative)
        except FileNotFoundError:
            return False
        if self._is_reparse_point(info):
            raise ValueError("symbolic links and reparse points are not traversable")
        return True

    def scan_entries(self, directory: Directory) -> DirectoryScanObservation:
        """Enumerate one directory and retain descriptor-anchored mount IDs.

        POSIX parent and child mount IDs are sampled from the exact descriptors
        used for enumeration and child identity verification. Windows returns
        the same observation shape with mount IDs unavailable.
        """
        from ..core.directory import Directory

        if not isinstance(directory, Directory):
            raise TypeError("directory must be a Directory")
        relative = self.relative_path(directory)
        entries: list[DirectoryEntryObservation] = []

        if self._descriptor_mode:
            directory_fd = self._open_directory_fd(relative)
            try:
                parent_mount_id = self._filesystem_mount_id(directory_fd)
                for name in sorted(os.listdir(directory_fd), key=str.casefold):
                    self._segment(name)
                    info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                    target = None
                    child_mount_id = None
                    if self._is_reparse_point(info):
                        if stat.S_ISLNK(info.st_mode):
                            target = os.readlink(name, dir_fd=directory_fd)
                            current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                            if (current.st_dev, current.st_ino, current.st_mode) != (
                                info.st_dev, info.st_ino, info.st_mode
                            ):
                                raise OSError(f"filesystem entry changed during scan: {name}")
                    elif stat.S_ISDIR(info.st_mode):
                        identity_flags = getattr(os, "O_PATH", os.O_RDONLY)
                        child_fd = os.open(
                            name,
                            identity_flags | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW,
                            dir_fd=directory_fd,
                        )
                        try:
                            opened = os.fstat(child_fd)
                            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                                raise OSError(f"filesystem entry changed during scan: {name}")
                            child_mount_id = self._filesystem_mount_id(child_fd)
                        finally:
                            os.close(child_fd)
                    entries.append(DirectoryEntryObservation(
                        name=name,
                        info=info,
                        symlink_target=target,
                        mount_id=child_mount_id,
                    ))
            finally:
                os.close(directory_fd)
            return DirectoryScanObservation(
                parent_mount_id=parent_mount_id,
                entries=tuple(entries),
            )

        directory_path = self.resolve(directory, allow_missing=False)
        for name in sorted(os.listdir(directory_path), key=str.casefold):
            self._segment(name)
            path = directory_path / name
            info = path.lstat()
            target = os.readlink(path) if stat.S_ISLNK(info.st_mode) else None
            entries.append(DirectoryEntryObservation(
                name=name, info=info, symlink_target=target, mount_id=None,
            ))
        return DirectoryScanObservation(parent_mount_id=None, entries=tuple(entries))

    def _listdir_relative(self, relative: Path) -> set[str]:
        if self._root_fd is None:
            raise RuntimeError("provider descriptor is closed or unavailable")
        if not relative.parts:
            directory_fd = os.dup(self._root_fd)
        else:
            parent_fd, name = self._open_parent_fd(relative)
            try:
                directory_fd = os.open(
                    name,
                    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW,
                    dir_fd=parent_fd,
                )
            finally:
                os.close(parent_fd)
        try:
            return set(os.listdir(directory_fd))
        finally:
            os.close(directory_fd)

    @staticmethod
    def _is_reparse_point(info: os.stat_result) -> bool:
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        attributes = getattr(info, "st_file_attributes", 0)
        return stat.S_ISLNK(info.st_mode) or bool(attributes & reparse_flag)

    @property
    def root(self) -> Path:
        return self._root

    @property
    def resource_root(self) -> Directory:
        return self._resource_root

    @staticmethod
    def _segment(value: str) -> str:
        if not isinstance(value, str) or not value or value in {".", ".."}:
            raise ValueError("resource names must be non-empty path components")
        if "/" in value or chr(0) in value:
            raise ValueError(f"resource name is not a valid path component: {value!r}")
        if os.name == "nt":
            if chr(92) in value or any(char in value for char in '<>:"|?*'):
                raise ValueError(f"resource name is not a valid Windows path component: {value!r}")
            if value.endswith((" ", ".")):
                raise ValueError("Windows resource names cannot end with a space or dot")
            device_name = value.split(".", 1)[0].upper()
            reserved = {"CON", "PRN", "AUX", "NUL"} | {
                f"{prefix}{index}" for prefix in ("COM", "LPT") for index in range(1, 10)
            }
            if device_name in reserved:
                raise ValueError(f"resource name is reserved on Windows: {value!r}")
        return value

    def relative_path(self, resource: Directory | File) -> Path:
        from ..core.directory import Directory
        from ..core.file import File

        if not isinstance(resource, (Directory, File)):
            raise TypeError("resource must be a Directory or File")
        chain = []
        current = resource
        while current.parent is not None:
            chain.append(current)
            current = current.parent
            if not isinstance(current, Directory):
                raise TypeError("filesystem resources must descend from Directory roots")
        if current is not self._resource_root:
            raise ValueError("resource does not belong to this provider's logical root")
        for node in reversed(chain):
            name = node.filename() if isinstance(node, File) else node.name
            self._segment(name)
            if isinstance(node, File) and node is not resource:
                raise ValueError("a File cannot contain child resources")
        # The top-level Directory represents the provider root itself.
        return Path(*(self._segment(n.filename() if isinstance(n, File) else n.name) for n in reversed(chain)))

    def _validate_path_based_root(self) -> None:
        """Reject a replaced root or reparse point in its absolute path.

        This is a pre-operation path check, not a race-free Windows boundary:
        a hostile process can still mutate path components after validation.
        """
        components = [*reversed(self._root.parents), self._root]
        for component in components:
            try:
                info = component.lstat()
            except FileNotFoundError:
                raise FileNotFoundError(component) from None
            if self._is_reparse_point(info):
                raise ValueError(
                    f"configured filesystem root contains a symbolic link or reparse point: {component}"
                )
            if not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError(component)
            if component == self._root:
                # Windows may report st_ino == 0 when the filesystem cannot
                # provide a stable file index. In that case a replacement on
                # the same volume cannot be distinguished from the original
                # directory, so path-based operations must fail closed.
                if not info.st_ino or not self._root_identity[1]:
                    raise ValueError(
                        "configured filesystem root has no stable file identity; "
                        "refusing path-based operation"
                    )
                identity = (info.st_dev, info.st_ino)
                if identity != self._root_identity:
                    raise ValueError("configured filesystem root was replaced after provider construction")

    def resolve(self, resource: Directory | File, *, allow_missing: bool = True) -> Path:
        """Return a checked path for display and diagnostics, not for physical I/O.

        Path validation is inherently subject to TOCTOU races. Call create(),
        exists(), delete(), delete_tree() or purge() for physical operations.
        """
        if not self._descriptor_mode:
            self._validate_path_based_root()
        relative = self.relative_path(resource)
        candidate = self._root.joinpath(relative)
        try:
            candidate.relative_to(self._root)
        except ValueError as exc:
            raise ValueError("resource path escapes the configured filesystem root") from exc

        current = self._root
        for part in relative.parts:
            current = current / part
            try:
                info = current.lstat()
            except FileNotFoundError:
                if allow_missing:
                    continue
                raise
            if self._is_reparse_point(info):
                raise ValueError(f"symbolic links and reparse points are not traversable: {current}")
            if current != candidate and not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError(current)
        return candidate

    def exists(self, resource: Directory | File) -> bool:
        relative = self.relative_path(resource)
        if self._descriptor_mode:
            return self._exists_relative(relative)
        return self.resolve(resource).exists()

    def create(self, resource: Directory | File) -> Path:
        from ..core.directory import Directory
        from ..core.file import File

        relative = self.relative_path(resource)
        if not self._descriptor_mode:
            self.resolve(resource)
        target = self._root / relative
        if isinstance(resource, Directory):
            if self._descriptor_mode:
                if not relative.parts:
                    if self._root_fd is None:
                        raise RuntimeError("provider descriptor is closed")
                    if not stat.S_ISDIR(os.fstat(self._root_fd).st_mode):
                        raise NotADirectoryError(self._root)
                    return target
                parent_fd, name = self._open_parent_fd(relative)
                try:
                    try:
                        os.mkdir(name, dir_fd=parent_fd)
                    except FileExistsError:
                        pass
                    child_fd = os.open(
                        name,
                        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW,
                        dir_fd=parent_fd,
                    )
                    os.close(child_fd)
                finally:
                    os.close(parent_fd)
            else:
                target.mkdir(exist_ok=True)
                if target.is_symlink() or not target.is_dir():
                    raise NotADirectoryError(target)
        elif isinstance(resource, File):
            if self._descriptor_mode:
                parent_fd, name = self._open_parent_fd(relative)
                try:
                    try:
                        descriptor = os.open(
                            name,
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                            0o666,
                            dir_fd=parent_fd,
                        )
                    except FileExistsError:
                        info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                        if self._is_reparse_point(info) or not stat.S_ISREG(info.st_mode):
                            raise FileExistsError(target)
                    else:
                        os.close(descriptor)
                finally:
                    os.close(parent_fd)
            else:
                if target.exists():
                    if target.is_symlink() or not target.is_file():
                        raise FileExistsError(target)
                else:
                    with target.open("xb"):
                        pass
        else:
            raise TypeError("resource must be a Directory or File")
        return target

    def _remove_identity_at(
        self,
        parent_fd: int,
        name: str,
        expected: os.stat_result,
        *,
        is_directory: bool,
    ) -> bool:
        """Remove an entry only after isolating and verifying its identity.

        The quarantine name is created in the same pinned parent directory.
        renameat2(RENAME_NOREPLACE) atomically moves whichever entry currently
        occupies the public name. Its identity is then checked while isolated.
        A mismatch is restored with no-replace semantics; if restoration
        conflicts, the quarantined entry is deliberately preserved.
        """
        expected_identity = (expected.st_dev, expected.st_ino, stat.S_IFMT(expected.st_mode))
        quarantine_name = f".fsresourcetree-quarantine-{secrets.token_hex(16)}"
        self._rename_noreplace(
            name,
            quarantine_name,
            source_parent_fd=parent_fd,
            destination_parent_fd=parent_fd,
        )
        try:
            isolated = os.stat(
                quarantine_name, dir_fd=parent_fd, follow_symlinks=False
            )
        except BaseException:
            # The entry has already been moved. Preserve it rather than
            # attempting an unverified destructive cleanup.
            raise
        isolated_identity = (
            isolated.st_dev, isolated.st_ino, stat.S_IFMT(isolated.st_mode)
        )
        if isolated_identity != expected_identity:
            try:
                self._rename_noreplace(
                    quarantine_name,
                    name,
                    source_parent_fd=parent_fd,
                    destination_parent_fd=parent_fd,
                )
            except BaseException as restore_error:
                raise OSError(
                    f"entry identity changed and quarantine recovery failed; "
                    f"preserved entry as {quarantine_name!r}"
                ) from restore_error
            raise OSError(
                f"entry identity changed before removal; replacement restored: {name}"
            )

        if self._is_reparse_point(isolated):
            # This should be impossible when the expected identity was
            # captured from an accepted regular file/directory, but fail
            # closed if filesystem metadata is inconsistent.
            try:
                self._rename_noreplace(
                    quarantine_name, name,
                    source_parent_fd=parent_fd,
                    destination_parent_fd=parent_fd,
                )
            except BaseException:
                pass
            raise ValueError("refusing to remove a symbolic link or reparse point")
        if is_directory and not stat.S_ISDIR(isolated.st_mode):
            self._rename_noreplace(
                quarantine_name, name,
                source_parent_fd=parent_fd,
                destination_parent_fd=parent_fd,
            )
            raise NotADirectoryError(name)
        if not is_directory and not stat.S_ISREG(isolated.st_mode):
            self._rename_noreplace(
                quarantine_name, name,
                source_parent_fd=parent_fd,
                destination_parent_fd=parent_fd,
            )
            raise IsADirectoryError(name)
        try:
            if is_directory:
                os.rmdir(quarantine_name, dir_fd=parent_fd)
            else:
                os.unlink(quarantine_name, dir_fd=parent_fd)
        except BaseException as removal_error:
            try:
                self._rename_noreplace(
                    quarantine_name, name,
                    source_parent_fd=parent_fd,
                    destination_parent_fd=parent_fd,
                )
            except BaseException as restore_error:
                raise OSError(
                    f"identity-verified entry could not be removed or restored; "
                    f"preserved as {quarantine_name!r}"
                ) from restore_error
            raise removal_error
        return True

    def delete(self, resource: Directory | File) -> bool:
        from ..core.directory import Directory
        from ..core.file import File

        relative = self.relative_path(resource)
        target = self._root / relative
        if not relative.parts:
            raise PermissionError("the provider root cannot be deleted")
        if not self._descriptor_mode:
            self.resolve(resource)
        if self._descriptor_mode:
            parent_fd, name = self._open_parent_fd(relative)
            try:
                try:
                    identity_fd = os.open(
                        name,
                        getattr(os, "O_PATH", os.O_RDONLY) | os.O_NOFOLLOW,
                        dir_fd=parent_fd,
                    )
                except FileNotFoundError:
                    return False
                try:
                    info = os.fstat(identity_fd)
                    if self._is_reparse_point(info):
                        raise ValueError("refusing to delete a symbolic link or reparse point")
                    if isinstance(resource, Directory):
                        if not stat.S_ISDIR(info.st_mode):
                            raise NotADirectoryError(target)
                        self._remove_identity_at(
                            parent_fd, name, info, is_directory=True
                        )
                    elif isinstance(resource, File):
                        if not stat.S_ISREG(info.st_mode):
                            raise IsADirectoryError(target)
                        self._remove_identity_at(
                            parent_fd, name, info, is_directory=False
                        )
                    else:
                        raise TypeError("resource must be a Directory or File")
                    return True
                finally:
                    os.close(identity_fd)
            finally:
                os.close(parent_fd)

        if not target.exists():
            return False
        if isinstance(resource, Directory):
            target.rmdir()
        elif isinstance(resource, File):
            target.unlink()
        else:
            raise TypeError("resource must be a Directory or File")
        return True

    def delete_tree(self, resource: Directory | File) -> bool:
        """Delete a modeled subtree after identity-bound POSIX preflight.

        Unknown physical children cause refusal before mutation. POSIX entries
        are pinned with O_PATH descriptors, then quarantined and identity-checked
        before unlink/rmdir. The operation is not an all-or-nothing transaction.
        """
        from ..core.directory import Directory
        from ..core.file import File
        from ..operations.walker import walk

        nodes = list(walk(resource, inverse=True))
        if not self._descriptor_mode:
            for node in nodes:
                relative = self.relative_path(node)
                target = self.resolve(node)
                if not relative.parts:
                    raise PermissionError("the provider root cannot be deleted")
                if not target.exists():
                    continue
                if isinstance(node, Directory):
                    if not target.is_dir():
                        raise NotADirectoryError(target)
                    expected = {self.relative_path(child).name for child in node.children}
                    actual = {entry.name for entry in target.iterdir()}
                    if actual != expected:
                        raise OSError(f"physical directory does not match modeled children: {target}")
                elif isinstance(node, File) and not target.is_file():
                    raise IsADirectoryError(target)
            for node in nodes:
                self.delete(node)
            return True

        pinned: dict[tuple[str, ...], os.stat_result] = {}
        descriptors: list[int] = []
        try:
            # Preflight and pin each exact inode. O_PATH keeps an inode alive,
            # preventing inode-number reuse while later entries are quarantined.
            for node in nodes:
                relative = self.relative_path(node)
                if not relative.parts:
                    raise PermissionError("the provider root cannot be deleted")
                parent_fd, name = self._open_parent_fd(relative)
                try:
                    try:
                        pin_fd = os.open(
                            name,
                            getattr(os, "O_PATH", os.O_RDONLY) | os.O_NOFOLLOW,
                            dir_fd=parent_fd,
                        )
                    except FileNotFoundError:
                        continue
                    pinned_info = os.fstat(pin_fd)
                    if self._is_reparse_point(pinned_info):
                        os.close(pin_fd)
                        raise ValueError("recursive deletion refuses symbolic links and reparse points")
                    if not (stat.S_ISDIR(pinned_info.st_mode) or stat.S_ISREG(pinned_info.st_mode)):
                        os.close(pin_fd)
                        raise ValueError("recursive deletion refuses special filesystem entries")
                    descriptors.append(pin_fd)
                    pinned[tuple(relative.parts)] = pinned_info
                    if isinstance(node, Directory):
                        if not stat.S_ISDIR(pinned_info.st_mode):
                            raise NotADirectoryError(self._root / relative)
                        expected = {self.relative_path(child).name for child in node.children}
                        directory_fd = os.open(
                            name,
                            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW,
                            dir_fd=parent_fd,
                        )
                        try:
                            directory_info = os.fstat(directory_fd)
                            if (directory_info.st_dev, directory_info.st_ino) != (
                                pinned_info.st_dev, pinned_info.st_ino
                            ):
                                raise OSError(
                                    f"directory changed during deletion preflight: {self._root / relative}"
                                )
                            actual = set(os.listdir(directory_fd))
                        finally:
                            os.close(directory_fd)
                        if actual != expected:
                            raise OSError(
                                f"physical directory does not match modeled children: {self._root / relative}"
                            )
                    elif isinstance(node, File) and not stat.S_ISREG(pinned_info.st_mode):
                        raise IsADirectoryError(self._root / relative)
                finally:
                    os.close(parent_fd)

            # Bottom-up order is supplied by walk(..., inverse=True). Each
            # entry is atomically isolated in its own parent before removal.
            for node in nodes:
                relative = self.relative_path(node)
                expected = pinned.get(tuple(relative.parts))
                if expected is None:
                    continue
                parent_fd, name = self._open_parent_fd(relative)
                try:
                    self._remove_identity_at(
                        parent_fd, name, expected,
                        is_directory=isinstance(node, Directory),
                    )
                except FileNotFoundError:
                    continue
                finally:
                    os.close(parent_fd)
            return True
        finally:
            for descriptor in descriptors:
                try:
                    os.close(descriptor)
                except OSError:
                    pass

    def purge(self, directory: Directory) -> bool:
        """Remove a modeled directory tree without following links.

        On POSIX, traversal and removal are anchored to open directory descriptors.
        The operation is confined against symlink substitution, but it is not an
        atomic transaction if another process concurrently renames entries.
        """
        relative = self.relative_path(directory)
        target = self._root / relative
        if not relative.parts:
            raise PermissionError("the provider root cannot be purged")

        if self._descriptor_mode:
            parent_fd, name = self._open_parent_fd(relative)
            target_fd = None
            opened: list[int] = []
            try:
                try:
                    target_fd = os.open(
                        name,
                        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW,
                        dir_fd=parent_fd,
                    )
                except FileNotFoundError:
                    return False
                opened_target = os.fstat(target_fd)
                if self._is_reparse_point(opened_target) or not stat.S_ISDIR(opened_target.st_mode):
                    raise NotADirectoryError(target)

                # Complete a no-follow preflight before removing anything.
                entries: list[tuple[tuple[str, ...], bool, os.stat_result]] = []
                initial_fd = os.dup(target_fd)
                opened.append(initial_fd)
                stack: list[tuple[int, tuple[str, ...]]] = [(initial_fd, ())]
                while stack:
                    current_fd, prefix = stack.pop()
                    for child_name in os.listdir(current_fd):
                        try:
                            pin_fd = os.open(
                                child_name,
                                getattr(os, "O_PATH", os.O_RDONLY) | os.O_NOFOLLOW,
                                dir_fd=current_fd,
                            )
                        except FileNotFoundError:
                            continue
                        child_info = os.fstat(pin_fd)
                        if self._is_reparse_point(child_info):
                            os.close(pin_fd)
                            raise ValueError("purge refuses symbolic links and reparse points")
                        child_parts = prefix + (child_name,)
                        is_directory = stat.S_ISDIR(child_info.st_mode)
                        if not is_directory and not stat.S_ISREG(child_info.st_mode):
                            os.close(pin_fd)
                            raise ValueError("purge refuses special filesystem entries")
                        opened.append(pin_fd)
                        if is_directory:
                            child_fd = os.open(
                                child_name,
                                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW,
                                dir_fd=current_fd,
                            )
                            opened_info = os.fstat(child_fd)
                            if (opened_info.st_dev, opened_info.st_ino, stat.S_IFMT(opened_info.st_mode)) != (
                                child_info.st_dev, child_info.st_ino, stat.S_IFMT(child_info.st_mode)
                            ):
                                os.close(child_fd)
                                raise OSError(f"purge directory changed during traversal: {child_name}")
                            opened.append(child_fd)
                            stack.append((child_fd, child_parts))
                        entries.append((child_parts, is_directory, child_info))

                for child_parts, is_directory, child_info in sorted(
                    entries, key=lambda item: len(item[0]), reverse=True
                ):
                    child_parent_fd, child_name = self._open_parent_at(target_fd, child_parts)
                    try:
                        try:
                            self._remove_identity_at(
                                child_parent_fd,
                                child_name,
                                child_info,
                                is_directory=is_directory,
                            )
                        except FileNotFoundError:
                            continue
                    finally:
                        os.close(child_parent_fd)

                # Isolate the selected purge root itself before removing it.
                # Its descriptor remains pinned throughout traversal.
                self._remove_identity_at(
                    parent_fd, name, opened_target, is_directory=True
                )
                return True
            finally:
                for descriptor in opened:
                    try:
                        os.close(descriptor)
                    except OSError:
                        pass
                if target_fd is not None:
                    os.close(target_fd)
                os.close(parent_fd)

        # Validate every existing ancestor before path-based filesystem I/O.
        self.resolve(directory)
        if not target.exists():
            return False
        if not target.is_dir() or target.is_symlink():
            raise NotADirectoryError(target)
        for current, dirs, files in os.walk(target, topdown=True, followlinks=False):
            for name in (*dirs, *files):
                item = Path(current) / name
                if self._is_reparse_point(item.lstat()):
                    raise ValueError(f"purge refuses symbolic links and reparse points: {item}")
        import shutil
        shutil.rmtree(target)
        return True


    def create_exclusive(self, resource: Directory) -> Path:
        """Create a new directory and fail if any physical entry already exists."""
        from ..core.directory import Directory

        if not isinstance(resource, Directory):
            raise TypeError("create_exclusive requires a Directory")
        relative = self.relative_path(resource)
        if not relative.parts:
            raise PermissionError("the provider root already exists")
        target = self._root / relative
        if self._descriptor_mode:
            parent_fd, name = self._open_parent_fd(relative)
            temporary_name = f".fsresourcetree-create-{secrets.token_hex(16)}"
            temporary_fd = None
            try:
                # Create under a private unpredictable name, pin the new inode,
                # then publish it with atomic no-replace semantics.
                os.mkdir(temporary_name, dir_fd=parent_fd)
                temporary_fd = os.open(
                    temporary_name,
                    getattr(os, "O_PATH", os.O_RDONLY)
                    | getattr(os, "O_DIRECTORY", 0)
                    | os.O_NOFOLLOW,
                    dir_fd=parent_fd,
                )
                created_info = os.fstat(temporary_fd)
                try:
                    self._rename_noreplace(
                        temporary_name, name,
                        source_parent_fd=parent_fd,
                        destination_parent_fd=parent_fd,
                    )
                except BaseException as creation_error:
                    try:
                        self._remove_identity_at(
                            parent_fd, temporary_name, created_info,
                            is_directory=True,
                        )
                    except BaseException as cleanup_error:
                        raise OSError(
                            f"directory creation failed; temporary entry preserved as {temporary_name!r}"
                        ) from cleanup_error
                    raise creation_error
                self._creation_identities[tuple(relative.parts)] = temporary_fd
                temporary_fd = None
            finally:
                if temporary_fd is not None:
                    os.close(temporary_fd)
                os.close(parent_fd)
        else:
            self.resolve(resource)
            target.mkdir(exist_ok=False)
        return target

    def delete_created(self, resource: Directory | File) -> bool:
        """Rollback one entry only when its creation-time inode token matches.

        This internal provider operation is intentionally unavailable on the
        path-based backend. Missing tokens never fall back to name-based delete.
        """
        from ..core.directory import Directory

        if not self._descriptor_mode or self._platform not in {"linux", "termux"}:
            raise UnsupportedOperationError(
                "identity-bound rollback is unavailable on this provider backend"
            )
        relative = self.relative_path(resource)
        token_fd = self._creation_identities.pop(tuple(relative.parts), None)
        if token_fd is None:
            return False
        expected = os.fstat(token_fd)
        try:
            parent_fd, name = self._open_parent_fd(relative)
            try:
                try:
                    return self._remove_identity_at(
                        parent_fd, name, expected,
                        is_directory=isinstance(resource, Directory),
                    )
                except FileNotFoundError:
                    return False
            finally:
                os.close(parent_fd)
        finally:
            os.close(token_fd)

    def commit_created(self, resource: Directory | File) -> None:
        """Release a creation identity after a successful higher-level operation."""
        relative = self.relative_path(resource)
        descriptor = self._creation_identities.pop(tuple(relative.parts), None)
        if descriptor is not None:
            os.close(descriptor)

    @staticmethod
    def _rename_noreplace(
        source_name: str,
        target_name: str,
        *,
        source_parent_fd: int,
        destination_parent_fd: int,
    ) -> None:
        """Atomically rename one entry without replacing a destination.

        Linux and Android expose renameat2(RENAME_NOREPLACE) through libc on
        supported runtimes. If the primitive is unavailable, fail closed:
        a preflight existence check followed by rename() is not equivalent.
        """
        if sys.platform not in {"linux"} and not os.environ.get("TERMUX_VERSION"):
            raise UnsupportedOperationError(
                "atomic no-replace rename is unavailable on this POSIX runtime"
            )
        try:
            renameat2 = getattr(ctypes.CDLL(None, use_errno=True), "renameat2")
        except AttributeError:
            raise UnsupportedOperationError(
                "runtime libc does not expose renameat2; refusing a non-atomic move"
            ) from None

        renameat2.argtypes = (
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        )
        renameat2.restype = ctypes.c_int
        result = renameat2(
            source_parent_fd,
            os.fsencode(source_name),
            destination_parent_fd,
            os.fsencode(target_name),
            1,  # RENAME_NOREPLACE
        )
        if result == 0:
            return

        error_number = ctypes.get_errno()
        unsupported = {
            errno.ENOSYS,
            errno.EINVAL,
            getattr(errno, "EOPNOTSUPP", errno.ENOSYS),
        }
        if error_number in unsupported:
            raise UnsupportedOperationError(
                "filesystem/runtime does not support atomic no-replace rename"
            )
        if error_number == errno.EEXIST:
            raise FileExistsError(
                error_number,
                os.strerror(error_number),
                target_name,
            )
        raise OSError(error_number, os.strerror(error_number), target_name)

    def move(self, resource: Directory | File, destination: Directory, new_name: str) -> Path:
        """Move/rename one modeled entry without replacing an existing target."""
        from ..core.directory import Directory
        from ..core.file import File

        if not isinstance(destination, Directory):
            raise TypeError("destination must be a Directory")
        if not isinstance(resource, (Directory, File)):
            raise TypeError("resource must be a Directory or File")
        if resource is self._resource_root:
            raise PermissionError("the provider root cannot be moved or renamed")
        old_relative = self.relative_path(resource)
        parent_relative = self.relative_path(destination)
        if isinstance(resource, File):
            target_component = self._segment(new_name + (("." + resource.extension) if resource.extension else ""))
        else:
            target_component = self._segment(new_name)
        new_relative = parent_relative / target_component
        if new_relative == old_relative:
            return self._root / new_relative
        if isinstance(resource, Directory) and old_relative in new_relative.parents:
            raise ValueError("a directory cannot be moved into itself or one of its descendants")
        if self._descriptor_mode:
            source_parent_fd, source_name = self._open_parent_fd(old_relative)
            destination_parent_fd = None
            try:
                destination_parent_fd = self._open_directory_fd(parent_relative)
                source_info = os.stat(source_name, dir_fd=source_parent_fd, follow_symlinks=False)
                if self._is_reparse_point(source_info):
                    raise ValueError("symbolic links and reparse points cannot be moved")
                if isinstance(resource, Directory) and not stat.S_ISDIR(source_info.st_mode):
                    raise NotADirectoryError(self._root / old_relative)
                if isinstance(resource, File) and not stat.S_ISREG(source_info.st_mode):
                    raise IsADirectoryError(self._root / old_relative)
                self._rename_noreplace(
                    source_name,
                    target_component,
                    source_parent_fd=source_parent_fd,
                    destination_parent_fd=destination_parent_fd,
                )
            finally:
                if destination_parent_fd is not None:
                    os.close(destination_parent_fd)
                os.close(source_parent_fd)
        else:
            source = self.resolve(resource, allow_missing=False)
            destination_path = self.resolve(destination, allow_missing=False) / target_component
            if destination_path.exists() or destination_path.is_symlink():
                raise FileExistsError(destination_path)
            if isinstance(resource, Directory) and source in destination_path.parents:
                raise ValueError("a directory cannot be moved into itself or one of its descendants")
            os.rename(source, destination_path)
        return self._root / new_relative

    def copy_file(self, source: File, destination: Directory, new_name: str) -> Path:
        """Copy opaque file bytes into a new physical file; bytes are never returned."""
        from ..core.directory import Directory
        from ..core.file import File

        if not isinstance(source, File) or not isinstance(destination, Directory):
            raise TypeError("copy_file requires a File source and Directory destination")
        source_relative = self.relative_path(source)
        destination_relative = self.relative_path(destination)
        target_component = self._segment(new_name + (("." + source.extension) if source.extension else ""))
        target_relative = destination_relative / target_component
        if self._descriptor_mode:
            source_parent_fd, source_name = self._open_parent_fd(source_relative)
            destination_parent_fd = None
            source_fd = target_fd = None
            try:
                destination_parent_fd = self._open_directory_fd(destination_relative)
                source_fd = os.open(
                    source_name,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=source_parent_fd,
                )
                source_info = os.fstat(source_fd)
                if not stat.S_ISREG(source_info.st_mode):
                    raise ValueError("only regular files can be copied")
                target_fd = os.open(
                    target_component,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    stat.S_IMODE(source_info.st_mode),
                    dir_fd=destination_parent_fd,
                )
                self._creation_identities[tuple(target_relative.parts)] = os.dup(target_fd)
                while True:
                    chunk = os.read(source_fd, 1024 * 1024)
                    if not chunk:
                        break
                    view = memoryview(chunk)
                    while view:
                        written = os.write(target_fd, view)
                        view = view[written:]
            except BaseException:
                if target_fd is not None:
                    os.close(target_fd)
                    target_fd = None
                # Do not unlink by name here. The destination may have been
                # replaced after creation; unlinkat(name) could delete that
                # unrelated entry. A failed copy may leave its partial file.
                raise
            finally:
                if target_fd is not None:
                    os.close(target_fd)
                if source_fd is not None:
                    os.close(source_fd)
                if destination_parent_fd is not None:
                    os.close(destination_parent_fd)
                os.close(source_parent_fd)
        else:
            import shutil

            source_path = self.resolve(source, allow_missing=False)
            destination_path = self.resolve(destination, allow_missing=False) / target_component
            if destination_path.exists() or destination_path.is_symlink():
                raise FileExistsError(destination_path)
            info = source_path.lstat()
            if self._is_reparse_point(info) or not stat.S_ISREG(info.st_mode):
                raise ValueError("only regular files can be copied")
            try:
                with source_path.open("rb") as reader, destination_path.open("xb") as writer:
                    shutil.copyfileobj(reader, writer, length=1024 * 1024)
                os.chmod(destination_path, stat.S_IMODE(info.st_mode))
            except BaseException:
                # Path-based cleanup is not identity-safe: another process may
                # have replaced the destination while the writer was open.
                # Preserve that entry rather than unlinking by name. A failed
                # copy may leave a partial file on this backend.
                raise
        return self._root / target_relative

    @staticmethod
    def _filesystem_mount_id(directory_fd: int) -> int | None:
        """Read the namespace-scoped mount ID for an already-open descriptor."""
        try:
            with open(f"/proc/self/fdinfo/{directory_fd}", encoding="utf-8") as stream:
                return _parse_fdinfo_mount_id(stream.read())
        except (OSError, UnicodeError, ValueError):
            return None

    @staticmethod
    def _filesystem_mount_details_for_id(
        mount_id: int | None,
    ) -> tuple[str, str] | None:
        """Resolve one already-observed mount ID to its mountinfo record."""
        if mount_id is None:
            return None
        try:
            with open("/proc/self/mountinfo", encoding="utf-8") as stream:
                return _parse_mountinfo(stream.read(), mount_id)
        except (OSError, UnicodeError, ValueError):
            # Mountinfo failures suppress descriptive fields only; the mount ID
            # remains independently available from fdinfo.
            return None

    def filesystem_profile(self, directory: Directory) -> FilesystemProfile:
        """Observe volume statistics and optional mount identity for a directory."""
        from ..core.directory import Directory

        if not isinstance(directory, Directory):
            raise TypeError("directory must be a Directory")
        relative = self.relative_path(directory)

        if self._descriptor_mode:
            if not hasattr(os, "fstatvfs"):
                raise UnsupportedOperationError(
                    "descriptor-relative filesystem statistics are unavailable"
                )
            directory_fd = self._open_directory_fd(relative)
            try:
                info = os.fstat(directory_fd)
                if self._is_reparse_point(info) or not stat.S_ISDIR(info.st_mode):
                    raise NotADirectoryError(self._root / relative)
                volume = os.fstatvfs(directory_fd)
                mount_id = self._filesystem_mount_id(directory_fd)
                mount_details = self._filesystem_mount_details_for_id(mount_id)
            finally:
                os.close(directory_fd)

            def native_value(name: str):
                value = getattr(volume, name, None)
                if value is None:
                    return None
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise ValueError(f"invalid filesystem statistic: {name}")
                return value

            fragment_size = native_value("f_frsize")
            if fragment_size == 0:
                raise ValueError("filesystem fragment size must be positive")
            total_blocks = native_value("f_blocks")
            free_blocks = native_value("f_bfree")
            available_blocks = native_value("f_bavail")
            return FilesystemProfile(
                observed_at=datetime.now(timezone.utc),
                capacity_bytes=(
                    total_blocks * fragment_size
                    if total_blocks is not None and fragment_size is not None else None
                ),
                free_bytes=(
                    free_blocks * fragment_size
                    if free_blocks is not None and fragment_size is not None else None
                ),
                available_bytes=(
                    available_blocks * fragment_size
                    if available_blocks is not None and fragment_size is not None else None
                ),
                total_blocks=total_blocks,
                free_blocks=free_blocks,
                available_blocks=available_blocks,
                fragment_size_bytes=fragment_size,
                preferred_io_block_size_bytes=native_value("f_bsize"),
                device_id=getattr(info, "st_dev", None),
                mount_id=mount_id,
                filesystem_type=mount_details[0] if mount_details is not None else None,
                mount_point=mount_details[1] if mount_details is not None else None,
            )

        target = self.resolve(directory, allow_missing=False)
        info = target.lstat()
        if self._is_reparse_point(info) or not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError(target)
        if os.name == "nt":
            import shutil

            usage = shutil.disk_usage(target)
            if (
                isinstance(usage.total, bool) or not isinstance(usage.total, int)
                or usage.total < 0 or isinstance(usage.free, bool)
                or not isinstance(usage.free, int) or usage.free < 0
            ):
                raise ValueError("invalid filesystem disk-usage statistics")
            return FilesystemProfile(
                observed_at=datetime.now(timezone.utc),
                capacity_bytes=usage.total,
                free_bytes=usage.free,
                device_id=getattr(info, "st_dev", None),
            )
        raise UnsupportedOperationError(
            "filesystem statistics are unavailable on this provider runtime"
        )

    def file_identity(self, resource: File) -> PhysicalFileIdentity:
        """Observe a regular file's POSIX device/inode identity without opening it.

        The lookup is descriptor-relative and does not follow symbolic links.
        The returned pair is an observation only; it is not pinned after this
        method returns and must not be cached as durable resource identity.
        """
        from ..core.file import File

        if not isinstance(resource, File):
            raise TypeError("file_identity requires a File resource")
        if not self._descriptor_mode or os.name != "posix":
            raise UnsupportedOperationError(
                "descriptor-relative POSIX file identity is unavailable"
            )
        relative = self.relative_path(resource)
        info = self._stat_relative(relative, search_only=True)
        if self._is_reparse_point(info):
            raise ValueError("cannot identify a symbolic link or reparse point")
        if stat.S_ISDIR(info.st_mode):
            raise IsADirectoryError(self._root / relative)
        if not stat.S_ISREG(info.st_mode):
            raise UnsupportedOperationError(
                "physical identity is supported only for regular files"
            )
        device_id = getattr(info, "st_dev", None)
        inode = getattr(info, "st_ino", None)
        if (
            isinstance(device_id, bool) or not isinstance(device_id, int)
            or isinstance(inode, bool) or not isinstance(inode, int)
            or device_id < 0 or inode <= 0
        ):
            raise UnsupportedOperationError(
                "the filesystem did not provide a stable POSIX file identity"
            )
        return PhysicalFileIdentity(device_id=device_id, inode=inode)


    def _invoke_fchmodat2(self, descriptor: int, mode: int) -> None:
        """Apply a POSIX mode to the object pinned by an O_PATH descriptor."""
        if self._fchmodat2 is None or self._fchmodat2_number is None:
            raise UnsupportedOperationError("fchmodat2 syscall ABI is unavailable")
        ctypes.set_errno(0)
        result = self._fchmodat2(
            ctypes.c_long(self._fchmodat2_number),
            ctypes.c_int(descriptor),
            ctypes.c_char_p(b""),
            ctypes.c_uint(mode),
            ctypes.c_uint(0x1000),  # AT_EMPTY_PATH
        )
        if result == 0:
            return
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))

    def set_permissions(self, resource: Directory | File, mode: int) -> None:
        """Set rwx permission bits on one descriptor-pinned regular file/directory."""
        from ..core.directory import Directory
        from ..core.file import File

        if not isinstance(resource, (Directory, File)):
            raise TypeError("resource must be a Directory or File")
        if isinstance(mode, bool) or not isinstance(mode, int):
            raise TypeError("mode must be an integer")
        if mode < 0 or mode > 0o777:
            raise ValueError("mode must contain only POSIX rwx permission bits (0o000..0o777)")
        if not self._supports_set_permissions:
            raise UnsupportedOperationError(
                "descriptor-bound set_permissions is unavailable on this provider runtime"
            )

        relative = self.relative_path(resource)
        descriptor = None
        parent_fd = None
        try:
            if not relative.parts:
                descriptor = os.open(
                    ".",
                    os.O_PATH | os.O_NOFOLLOW
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_CLOEXEC", 0),
                    dir_fd=self._root_fd,
                )
            else:
                parent_fd, name = self._open_parent_fd(relative, search_only=True)
                final_flags = (
                    os.O_PATH
                    | os.O_NOFOLLOW
                    | getattr(os, "O_CLOEXEC", 0)
                )
                if isinstance(resource, Directory):
                    final_flags |= getattr(os, "O_DIRECTORY", 0)
                descriptor = os.open(
                    name,
                    final_flags,
                    dir_fd=parent_fd,
                )

            info = os.fstat(descriptor)
            if self._is_reparse_point(info):
                raise ValueError("set_permissions refuses symbolic links and reparse points")
            if isinstance(resource, Directory) and not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError(self._root / relative)
            if isinstance(resource, File) and not stat.S_ISREG(info.st_mode):
                if stat.S_ISDIR(info.st_mode):
                    raise IsADirectoryError(self._root / relative)
                raise ValueError("set_permissions supports only regular files and directories")

            mount_id = self._filesystem_mount_id(descriptor)
            if mount_id is not None and mount_id in self._set_permissions_unsupported_mounts:
                raise UnsupportedOperationError(
                    f"set_permissions is unsupported on filesystem mount {mount_id}"
                )

            try:
                self._invoke_fchmodat2(descriptor, mode)
            except OSError as error:
                # Once the native mutation has been attempted, cached metadata
                # is no longer trusted, including on ambiguous native failures.
                resource._physical_profile = None
                if error.errno == errno.ENOSYS:
                    self._set_permissions_disabled = True
                    raise UnsupportedOperationError(
                        "fchmodat2 is unavailable on this GNU/Linux runtime"
                    ) from error
                if error.errno in {errno.EOPNOTSUPP, errno.ENOTSUP}:
                    if mount_id is not None:
                        self._set_permissions_unsupported_mounts.add(mount_id)
                        raise UnsupportedOperationError(
                            f"set_permissions is unsupported on filesystem mount {mount_id}"
                        ) from error
                    raise UnsupportedOperationError(
                        "set_permissions is unsupported on this filesystem; mount identity is unavailable"
                    ) from error
                if error.errno == errno.EINVAL:
                    raise UnsupportedOperationError(
                        "fchmodat2 rejected the request; filesystem/runtime support remains undetermined"
                    ) from error
                raise
            resource._physical_profile = None
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if parent_fd is not None:
                os.close(parent_fd)

    def set_ownership(
        self, resource: Directory | File, uid: int | None, gid: int | None
    ) -> None:
        """Set numeric owner/group IDs on one descriptor-pinned entry."""
        from ..core.directory import Directory
        from ..core.file import File

        if not isinstance(resource, (Directory, File)):
            raise TypeError("resource must be a Directory or File")
        for name, value in (("uid", uid), ("gid", gid)):
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, int):
                    raise TypeError(f"{name} must be an integer or None")
                if value < 0 or value > (1 << 32) - 2:
                    raise ValueError(f"{name} must be in range 0..4294967294")
        if uid is None and gid is None:
            raise ValueError("at least one of uid or gid must be specified")
        if not self._supports_set_ownership:
            raise UnsupportedOperationError(
                "descriptor-bound set_ownership is unavailable on this provider runtime"
            )
        if self._root_fd is None:
            raise RuntimeError("provider descriptor is closed or unavailable")

        relative = self.relative_path(resource)
        descriptor = None
        parent_fd = None
        try:
            if not relative.parts:
                descriptor = os.open(
                    ".",
                    os.O_PATH | os.O_NOFOLLOW
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_CLOEXEC", 0),
                    dir_fd=self._root_fd,
                )
            else:
                parent_fd, name = self._open_parent_fd(relative, search_only=True)
                final_flags = (
                    os.O_PATH | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
                )
                if isinstance(resource, Directory):
                    final_flags |= getattr(os, "O_DIRECTORY", 0)
                descriptor = os.open(name, final_flags, dir_fd=parent_fd)

            info = os.fstat(descriptor)
            if self._is_reparse_point(info):
                raise ValueError("set_ownership refuses symbolic links and reparse points")
            if isinstance(resource, Directory) and not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError(self._root / relative)
            if isinstance(resource, File) and not stat.S_ISREG(info.st_mode):
                if stat.S_ISDIR(info.st_mode):
                    raise IsADirectoryError(self._root / relative)
                raise ValueError("set_ownership supports only regular files and directories")

            mount_id = self._filesystem_mount_id(descriptor)
            if (
                mount_id is not None
                and mount_id in self._set_ownership_unsupported_mounts
            ):
                raise UnsupportedOperationError(
                    f"set_ownership is unsupported on filesystem mount {mount_id}"
                )

            try:
                self._invoke_fchownat(descriptor, uid, gid)
            except OSError as error:
                # The native attempt may have changed metadata even when the
                # syscall reports failure; discard any cached physical snapshot.
                resource._physical_profile = None
                if error.errno == errno.ENOSYS:
                    self._set_ownership_disabled = True
                    raise UnsupportedOperationError(
                        "fchownat(AT_EMPTY_PATH) is unavailable on this GNU/Linux runtime"
                    ) from error
                if error.errno in {errno.EOPNOTSUPP, errno.ENOTSUP}:
                    if mount_id is not None:
                        self._set_ownership_unsupported_mounts.add(mount_id)
                        raise UnsupportedOperationError(
                            f"set_ownership is unsupported on filesystem mount {mount_id}"
                        ) from error
                    raise UnsupportedOperationError(
                        "set_ownership is unsupported on this filesystem; mount identity is unavailable"
                    ) from error
                if error.errno == errno.EINVAL:
                    raise UnsupportedOperationError(
                        "fchownat rejected the request; filesystem/runtime support remains undetermined"
                    ) from error
                raise
            resource._physical_profile = None
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if parent_fd is not None:
                os.close(parent_fd)

    def profile(self, resource: Directory | File) -> PhysicalProfile:
        """Observe physical metadata without opening or reading file contents.

        Missing entries produce an explicit exists=False snapshot. Other
        operating-system errors propagate unchanged. Symbolic links and
        reparse points are rejected rather than followed.
        """
        from ..core.directory import Directory
        from ..core.file import File

        if not isinstance(resource, (Directory, File)):
            raise TypeError("resource must be a Directory or File")
        relative = self.relative_path(resource)
        try:
            if self._descriptor_mode:
                info = self._stat_relative(relative)
            else:
                info = self.resolve(resource).lstat()
        except FileNotFoundError:
            return PhysicalProfile(exists=False, observed_at=datetime.now(timezone.utc))

        if self._is_reparse_point(info):
            raise ValueError("cannot profile a symbolic link or reparse point")
        if isinstance(resource, Directory) and not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError(self._root / relative)
        if isinstance(resource, File) and not stat.S_ISREG(info.st_mode):
            raise IsADirectoryError(self._root / relative)

        if stat.S_ISDIR(info.st_mode):
            entry_type = "directory"
        elif stat.S_ISREG(info.st_mode):
            entry_type = "file"
        else:
            raise ValueError("unsupported physical filesystem entry type")

        def timestamp(name: str):
            value = getattr(info, name, None)
            return datetime.fromtimestamp(value, timezone.utc) if value is not None else None

        native = tuple(
            (name, int(getattr(info, name)))
            for name in ("st_flags", "st_file_attributes")
            if getattr(info, name, None) is not None
        )
        creation_time = timestamp("st_birthtime")
        if creation_time is None and os.name == "nt":
            creation_time = timestamp("st_ctime")

        return PhysicalProfile(
            exists=True,
            observed_at=datetime.now(timezone.utc),
            entry_type=entry_type,
            size=info.st_size,
            last_access_time=timestamp("st_atime"),
            last_modified_time=timestamp("st_mtime"),
            creation_time=creation_time,
            permissions=stat.S_IMODE(info.st_mode),
            owner_id=getattr(info, "st_uid", None),
            group_id=getattr(info, "st_gid", None),
            device_id=info.st_dev,
            inode=info.st_ino,
            link_count=info.st_nlink,
            native_attributes=native,
            allocated_size=(int(info.st_blocks) * 512)
            if os.name == "posix" and hasattr(info, "st_blocks") else None,
            metadata_change_time=timestamp("st_ctime")
            if os.name == "posix" else None,
            preferred_io_block_size=getattr(info, "st_blksize", None)
            if os.name == "posix" else None,
        )


    def access(self, resource: Directory | File, mode: int) -> bool:
        """Observe access for the current process identity using native OS checks.

        POSIX uses effective IDs when Python exposes that option. Other
        runtimes use native os.access semantics; on Windows this is not a
        complete NTFS ACL evaluator. This method cannot impersonate users or
        groups and does not guarantee that a later operation will succeed.
        """
        from ..core.directory import Directory
        from ..core.file import File

        if not isinstance(resource, (Directory, File)):
            raise TypeError("resource must be a Directory or File")
        if isinstance(mode, bool) or not isinstance(mode, int):
            raise TypeError("mode must be an integer access mask")
        allowed = os.R_OK | os.W_OK | os.X_OK | os.F_OK
        if mode < 0 or mode & ~allowed:
            raise ValueError("mode contains unsupported access flags")

        relative = self.relative_path(resource)
        try:
            info = self._stat_relative(
                relative, search_only=True
            ) if self._descriptor_mode else self.resolve(
                resource, allow_missing=False
            ).lstat()
        except FileNotFoundError:
            return False
        if self._is_reparse_point(info):
            raise ValueError("access checks refuse symbolic links and reparse points")
        if isinstance(resource, Directory) and not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError(self._root / relative)
        if isinstance(resource, File) and not stat.S_ISREG(info.st_mode):
            raise IsADirectoryError(self._root / relative)

        kwargs = {}
        if os.name == "posix" and os.access in os.supports_effective_ids:
            kwargs["effective_ids"] = True

        if (
            self._descriptor_mode
            and os.access in os.supports_dir_fd
            and os.access in os.supports_follow_symlinks
        ):
            if relative.parts:
                parent_fd, name = self._open_parent_fd(
                    relative, search_only=True
                )
                try:
                    return os.access(
                        name, mode, dir_fd=parent_fd,
                        follow_symlinks=False, **kwargs
                    )
                finally:
                    os.close(parent_fd)
            return os.access(
                ".", mode, dir_fd=self._root_fd,
                follow_symlinks=False, **kwargs
            )

        if self._descriptor_mode:
            # Falling back to a path here would bypass the pinned root
            # descriptor and could observe a replacement of the configured
            # root. Fail closed when this runtime lacks descriptor-relative
            # access checks instead of weakening the provider's guarantee.
            raise UnsupportedOperationError(
                "descriptor-relative access checks are unavailable on this runtime"
            )

        target = self.resolve(resource, allow_missing=False)
        return os.access(target, mode, **kwargs)
