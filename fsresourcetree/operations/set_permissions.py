"""Set POSIX permissions through an explicit filesystem provider."""

from ..core.directory import Directory
from ..core.file import File
from ..providers import FilesystemProviderProtocol, require_provider_operation


def set_permissions(
    resource: Directory | File,
    mode: int,
    *,
    provider: FilesystemProviderProtocol,
) -> None:
    """Set rwx permission bits on one existing regular file or directory.

    Only the low nine POSIX permission bits are accepted. This is not an ACL
    management API; native chmod semantics may update an ACL mask.
    """
    if not isinstance(resource, (Directory, File)):
        raise TypeError("resource must be a Directory or File")
    if isinstance(mode, bool) or not isinstance(mode, int):
        raise TypeError("mode must be an integer")
    if mode < 0 or mode > 0o777:
        raise ValueError("mode must contain only permission bits in range 0o000..0o777")
    operation = require_provider_operation(provider, "set_permissions")
    operation(resource, mode)


__all__ = ["set_permissions"]
