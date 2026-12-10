"""POSIX special filesystem-entry resource."""

from __future__ import annotations

from enum import Enum
from typing import Any, TYPE_CHECKING

from resourcetree import Asset

if TYPE_CHECKING:
    from .directory import Directory


class SpecialEntryKind(str, Enum):
    """Closed classification of supported POSIX special directory entries."""

    FIFO = "fifo"
    SOCKET = "socket"
    CHARACTER_DEVICE = "character_device"
    BLOCK_DEVICE = "block_device"


class SpecialEntry(Asset):
    """Terminal, descriptive model of one POSIX special directory entry.

    This resource intentionally exposes no filesystem operation mixins.
    Device numbers describe the node; they are never used to access a device.
    """

    TYPE = "special_entry"

    def __init__(
        self,
        name: str,
        kind: SpecialEntryKind,
        *,
        device_major: int | None = None,
        device_minor: int | None = None,
        parent: Directory | None = None,
        uid: str | None = None,
        metadata: dict[str, Any] | None = None,
        data: Any = None,
    ) -> None:
        if not isinstance(kind, SpecialEntryKind):
            raise TypeError("kind must be a SpecialEntryKind")
        device_kind = kind in {
            SpecialEntryKind.CHARACTER_DEVICE,
            SpecialEntryKind.BLOCK_DEVICE,
        }
        if device_kind:
            for field, value in (
                ("device_major", device_major),
                ("device_minor", device_minor),
            ):
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise ValueError(f"{field} must be a non-negative integer for device entries")
        elif device_major is not None or device_minor is not None:
            raise ValueError("device numbers are only valid for character and block devices")
        if parent is not None:
            from .directory import Directory
            if not isinstance(parent, Directory):
                raise TypeError("a SpecialEntry parent must be a Directory")
        super().__init__(name=name, parent=parent, uid=uid, data=data, metadata=metadata)
        self.kind = kind
        self.device_major = device_major
        self.device_minor = device_minor

    def _to_dict_shallow(self) -> dict[str, Any]:
        result = super()._to_dict_shallow()
        result["kind"] = self.kind.value
        if self.device_major is not None:
            result["device_major"] = self.device_major
            result["device_minor"] = self.device_minor
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SpecialEntry:
        from .model import _resource_from_validated_dict, validate_resource_payload
        validate_resource_payload(data, allowed_root_types=("special_entry",))
        return _resource_from_validated_dict(data)

    def __repr__(self) -> str:
        return (
            f"SpecialEntry(uid={self.uid!r}, name={self.name!r}, "
            f"kind={self.kind.value!r})"
        )


__all__ = ["SpecialEntry", "SpecialEntryKind"]
