"""Set timestamps through an explicit filesystem provider."""

from datetime import datetime

from ..core.directory import Directory
from ..core.file import File
from ..providers import FilesystemProviderProtocol, require_provider_operation


def set_times(
    resource: Directory | File,
    access_time: datetime,
    modification_time: datetime,
    *,
    provider: FilesystemProviderProtocol,
) -> None:
    """Set both timestamps on one existing file or directory.

    Both values must be timezone-aware datetimes. Providers that cannot bind
    validation and mutation to the same physical object must reject the call.
    """
    if not isinstance(resource, (Directory, File)):
        raise TypeError("resource must be a Directory or File")
    if not isinstance(access_time, datetime):
        raise TypeError("access_time must be a datetime")
    if not isinstance(modification_time, datetime):
        raise TypeError("modification_time must be a datetime")
    if access_time.utcoffset() is None:
        raise ValueError("access_time must be timezone-aware")
    if modification_time.utcoffset() is None:
        raise ValueError("modification_time must be timezone-aware")
    operation = require_provider_operation(provider, "set_times")
    operation(resource, access_time, modification_time)


__all__ = ["set_times"]
