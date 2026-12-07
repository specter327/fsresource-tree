"""Group observed regular-file resources by their current physical identity."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Iterable

from ..core.file import File
from ..profile import PhysicalFileIdentity
from ..providers import FilesystemProviderProtocol, require_provider_operation


@dataclass(frozen=True, slots=True)
class HardLinkGroup:
    """Observed File resources that currently identify the same physical inode.

    The group is limited to resources supplied to hard_link_groups(). It does
    not claim that every hard link on the filesystem has been discovered.
    """

    identity: PhysicalFileIdentity
    resources: tuple[File, ...]


def hard_link_groups(
    resources: Iterable[File],
    *,
    provider: FilesystemProviderProtocol,
) -> tuple[HardLinkGroup, ...]:
    """Group supplied File resources by a fresh provider identity observation.

    Only regular files supported by the provider can participate. Missing
    entries, type mismatches and provider errors propagate. Each resource is
    queried independently; the returned groups are point-in-time observations,
    not durable identity registrations or a volume-wide link inventory.
    """
    if isinstance(resources, (str, bytes)):
        raise TypeError("resources must be an iterable of File resources")

    try:
        candidates = tuple(resources)
    except TypeError as error:
        raise TypeError("resources must be an iterable of File resources") from error

    seen: set[int] = set()
    for resource in candidates:
        if not isinstance(resource, File):
            raise TypeError("hard-link queries accept only File resources")
        marker = id(resource)
        if marker in seen:
            raise ValueError("hard-link query contains the same File resource more than once")
        seen.add(marker)

    identify = require_provider_operation(provider, "file_identity")
    grouped: dict[PhysicalFileIdentity, list[File]] = {}
    for resource in candidates:
        identity = identify(resource)
        if not isinstance(identity, PhysicalFileIdentity):
            raise TypeError("provider.file_identity() must return PhysicalFileIdentity")
        grouped.setdefault(identity, []).append(resource)

    return tuple(
        HardLinkGroup(identity=identity, resources=tuple(members))
        for identity, members in grouped.items()
        if len(members) > 1
    )


__all__ = ["HardLinkGroup", "hard_link_groups"]
