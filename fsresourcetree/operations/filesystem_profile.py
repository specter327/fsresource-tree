"""Observe filesystem volume statistics through an explicit provider."""

from ..core.directory import Directory
from ..profile import FilesystemProfile
from ..providers import FilesystemProviderProtocol, require_provider_operation


def filesystem_profile(
    directory: Directory,
    *,
    provider: FilesystemProviderProtocol,
) -> FilesystemProfile:
    """Return volume statistics for the filesystem containing the directory."""
    if not isinstance(directory, Directory):
        raise TypeError("filesystem_profile requires a Directory")
    observe = require_provider_operation(provider, "filesystem_profile")
    result = observe(directory)
    if not isinstance(result, FilesystemProfile):
        raise TypeError("provider filesystem_profile() must return FilesystemProfile")
    return result


__all__ = ["filesystem_profile"]
