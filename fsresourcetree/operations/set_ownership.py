"""Set numeric POSIX ownership through an explicit filesystem provider."""

from __future__ import annotations

from ..core.directory import Directory
from ..core.file import File
from ..exceptions import ProviderNotConfiguredError
from ..providers import FilesystemProviderProtocol, require_provider_operation


def set_ownership(
    resource: Directory | File,
    uid: int | None,
    gid: int | None,
    *,
    provider: FilesystemProviderProtocol | None = None,
) -> None:
    """Set one or both numeric POSIX identity components on one resource.

    None preserves the corresponding native ID. Account names are not
    resolved. The provider is taken from the resource when omitted.
    """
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
    if provider is None:
        provider = resource.filesystem_provider
    if provider is None:
        raise ProviderNotConfiguredError(
            "resource has no configured filesystem provider"
        )
    operation = require_provider_operation(provider, "set_ownership")
    operation(resource, uid, gid)


__all__ = ["set_ownership"]
