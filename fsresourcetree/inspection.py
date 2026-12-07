"""Immutable, compositional observations of one modeled filesystem resource."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from typing import Generic, Literal, TypeVar

from .core.directory import Directory
from .core.file import File
from .exceptions import UnsupportedOperationError
from .profile import PhysicalProfile
from .providers import FilesystemProviderProtocol, require_provider_operation

T = TypeVar("T")
ObservationStatus = Literal["available", "unsupported", "unavailable", "error"]


@dataclass(frozen=True, slots=True)
class Observation(Generic[T]):
    """One immutable point-in-time observation or an explicit non-value state."""

    status: ObservationStatus
    value: T | None = None
    observed_at: datetime | None = None
    error_type: str | None = None
    error_message: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {"available", "unsupported", "unavailable", "error"}:
            raise ValueError("unsupported observation status")
        if self.error_type is not None and not isinstance(self.error_type, str):
            raise TypeError("error_type must be a string or None")
        if self.error_message is not None and not isinstance(self.error_message, str):
            raise TypeError("error_message must be a string or None")
        if self.status == "available":
            if self.value is None:
                raise ValueError("available observations require a value")
            if self.observed_at is None:
                raise ValueError("available observations require observed_at")
            if self.error_type is not None or self.error_message is not None:
                raise ValueError("available observations cannot contain error details")
        else:
            if self.value is not None:
                raise ValueError("non-available observations cannot contain a value")
            if self.status == "error":
                if not self.error_type or self.error_message is None:
                    raise ValueError("error observations require error_type and error_message")
                if self.observed_at is None:
                    raise ValueError("error observations require observed_at")
            elif self.error_type is not None or self.error_message is not None:
                raise ValueError("non-error observations cannot contain error details")
            elif self.observed_at is not None:
                raise ValueError("unattempted observations cannot contain observed_at")
        if self.observed_at is not None:
            if not isinstance(self.observed_at, datetime):
                raise TypeError("observed_at must be a datetime or None")
            if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
                raise ValueError("observed_at must be timezone-aware")
            if self.observed_at.utcoffset().total_seconds() != 0:
                raise ValueError("observed_at must use UTC")


@dataclass(frozen=True, slots=True)
class ResourceInspection:
    """Read-only inspection report for one Directory or File model resource."""

    resource: Directory | File
    resource_type: Literal["directory", "file"]
    existence: Observation[bool]
    physical_profile: Observation[PhysicalProfile]
    readable: Observation[bool]
    writable: Observation[bool]
    executable: Observation[bool]

    def __post_init__(self) -> None:
        if not isinstance(self.resource, (Directory, File)):
            raise TypeError("resource must be a Directory or File")
        expected = "directory" if isinstance(self.resource, Directory) else "file"
        if self.resource_type != expected:
            raise ValueError("resource_type does not match resource")
        for field, expected_type in (
            ("existence", bool),
            ("physical_profile", PhysicalProfile),
            ("readable", bool),
            ("writable", bool),
            ("executable", bool),
        ):
            observation = getattr(self, field)
            if not isinstance(observation, Observation):
                raise TypeError(f"{field} must be an Observation")
            if observation.status == "available" and not isinstance(observation.value, expected_type):
                raise TypeError(f"{field} contains an invalid observation value")


def _unavailable() -> Observation:
    return Observation(status="unavailable")


def _observe(call, expected_type):
    try:
        value = call()
    except UnsupportedOperationError:
        return Observation(status="unsupported")
    except OSError as error:
        return Observation(
            status="error",
            observed_at=datetime.now(timezone.utc),
            error_type=type(error).__name__,
            error_message=str(error),
        )
    if not isinstance(value, expected_type):
        raise TypeError(
            f"provider observation returned {type(value).__name__}; "
            f"expected {expected_type.__name__}"
        )
    return Observation(
        status="available",
        value=value,
        observed_at=datetime.now(timezone.utc),
    )


def inspect_resource(resource: Directory | File) -> ResourceInspection:
    """Inspect one resource without updating caches or mutating either tree."""
    if not isinstance(resource, (Directory, File)):
        raise TypeError("resource must be a Directory or File")
    provider: FilesystemProviderProtocol = resource._require_provider()

    existence = _observe(
        lambda: require_provider_operation(provider, "exists")(resource),
        bool,
    )
    if existence.status != "available" or existence.value is False:
        return ResourceInspection(
            resource=resource,
            resource_type="directory" if isinstance(resource, Directory) else "file",
            existence=existence,
            physical_profile=_unavailable(),
            readable=_unavailable(),
            writable=_unavailable(),
            executable=_unavailable(),
        )

    physical_profile = _observe(
        lambda: require_provider_operation(provider, "profile")(resource),
        PhysicalProfile,
    )

    def access_observation(mode: int) -> Observation[bool]:
        return _observe(
            lambda: require_provider_operation(provider, "access")(resource, mode),
            bool,
        )

    import os
    return ResourceInspection(
        resource=resource,
        resource_type="directory" if isinstance(resource, Directory) else "file",
        existence=existence,
        physical_profile=physical_profile,
        readable=access_observation(os.R_OK),
        writable=access_observation(os.W_OK),
        executable=access_observation(os.X_OK),
    )


__all__ = ["Observation", "ResourceInspection", "inspect_resource"]
