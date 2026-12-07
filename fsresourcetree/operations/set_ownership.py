"""Set POSIX ownership through an explicit filesystem provider."""

from __future__ import annotations

from ..core.directory import Directory
from ..core.file import File
from ..exceptions import ProviderNotConfiguredError
from ..providers import FilesystemProviderProtocol, require_provider_operation

_UID_GID_MAX = (1 << 32) - 2


def set_ownership(
    resource: Directory | File,
    uid: int | None,
    gid: int | None,
    *,
    provider: FilesystemProviderProtocol | None = None,
) -> None:
    """Set numeric POSIX UID and/or GID on one existing File or Directory.

    None leaves the corresponding identity component unchanged. This is
    not a portable ownership abstraction and does not resolve account names.
    """
    if not isinstance(resource, (Directory, File)):
        raise TypeError("resource must be a Directory or File")
    for name, value in (("uid", uid), ("gid", gid)):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int)
        ):
            raise TypeError(f"{name} must be an integer or None")
        if value is not None and not 0 <= value <= _UID_GID_MAX:
            raise ValueError(f"{name} must be in range 0..{_UID_GID_MAX}")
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
