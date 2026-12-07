"""Immutable point-in-time observations of physical filesystem metadata."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class PhysicalFileIdentity:
    """Provider-scoped POSIX identity observed for one regular-file entry.

    The device/inode pair is a point-in-time grouping key, not a resource UID
    or a globally unique, permanent identifier.
    """

    device_id: int
    inode: int

    def __post_init__(self) -> None:
        for field in ("device_id", "inode"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{field} must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class PhysicalProfile:
    """Metadata observed from one physical filesystem entry at a single instant.

    ``exists=False`` represents a successful query that found no entry.
    Query failures (permission errors, I/O errors, and so on) are raised and
    are never converted into an absent observation.
    """

    exists: bool
    observed_at: datetime
    entry_type: str | None = None
    size: int | None = None
    last_access_time: datetime | None = None
    last_modified_time: datetime | None = None
    creation_time: datetime | None = None
    permissions: int | None = None
    owner_id: int | None = None
    group_id: int | None = None
    device_id: int | None = None
    inode: int | None = None
    link_count: int | None = None
    native_attributes: tuple[tuple[str, int], ...] = ()
    allocated_size: int | None = None
    metadata_change_time: datetime | None = None
    preferred_io_block_size: int | None = None

    def to_dict(self) -> dict:
        """Return a serialization-friendly copy of the observation."""
        result = asdict(self)
        for key in (
            "observed_at",
            "last_access_time",
            "last_modified_time",
            "creation_time",
            "metadata_change_time",
        ):
            value = result[key]
            result[key] = value.isoformat() if value is not None else None
        result["native_attributes"] = dict(self.native_attributes)
        return result


@dataclass(frozen=True, slots=True)
class FilesystemProfile:
    """Volume-level metadata observed for the filesystem containing a directory."""

    observed_at: datetime
    capacity_bytes: int | None = None
    free_bytes: int | None = None
    available_bytes: int | None = None
    total_blocks: int | None = None
    free_blocks: int | None = None
    available_blocks: int | None = None
    fragment_size_bytes: int | None = None
    preferred_io_block_size_bytes: int | None = None
    device_id: int | None = None
    filesystem_type: str | None = None
    mount_point: str | None = None
    mount_id: int | None = None

    def __post_init__(self) -> None:
        if self.mount_id is not None and (
            isinstance(self.mount_id, bool)
            or not isinstance(self.mount_id, int)
            or self.mount_id < 0
        ):
            raise ValueError("mount_id must be a non-negative integer or None")

    def to_dict(self) -> dict:
        """Return a deterministic serialization-friendly snapshot."""
        result = asdict(self)
        result["observed_at"] = self.observed_at.isoformat()
        return result
