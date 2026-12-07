"""Set POSIX permissions through an explicit filesystem provider."""

from __future__ import annotations

from ..core.directory import Directory
from ..core.file import File
from ..exceptions import ProviderNotConfiguredError
from ..providers import FilesystemProviderProtocol, require_provider_operation


def set_permissions(
    resource: Directory | File,
    mode: int,
    *,
    provider: FilesystemProviderProtocol | None = None,
) -> None:
    """Set rwx permission bits on one existing regular file or directory.

    When omitted, the provider is resolved from the resource's bound root.
    This is not an ACL management API; native chmod semantics may update an
    existing POSIX ACL mask.
    """
    if not isinstance(resource, (Directory, File)):
        raise TypeError("resource must be a Directory or File")
    if isinstance(mode, bool) or not isinstance(mode, int):
        raise TypeError("mode must be an integer")
    if mode < 0 or mode > 0o777:
        raise ValueError("mode must contain only permission bits in range 0o000..0o777")
    if provider is None:
        provider = resource.filesystem_provider
    if provider is None:
        raise ProviderNotConfiguredError(
            "resource has no configured filesystem provider"
        )
    operation = require_provider_operation(provider, "set_permissions")
    operation(resource, mode)


__all__ = ["set_permissions"]
