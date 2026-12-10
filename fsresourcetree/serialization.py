"""Versioned, filesystem-specific resource serialization.

This module exports modeled filesystem resources only. It never consults a
provider, refreshes physical observations, or accesses filesystem contents.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from .core.directory import Directory
from .core.file import File
from .core.symbolic_link import SymbolicLink
from .core.special_entry import SpecialEntry
from .profile import PhysicalProfile


SCHEMA_ID = "fsresourcetree.filesystem-resource-tree"
SCHEMA_VERSION = 1
SPECIAL_ENTRY_SCHEMA_VERSION = 2

_RESOURCE_TYPES = (Directory, File, SymbolicLink, SpecialEntry)
_PROFILE_DATETIME_FIELDS = (
    "observed_at",
    "last_access_time",
    "last_modified_time",
    "creation_time",
    "metadata_change_time",
)
_PROFILE_FIELDS = (
    "exists",
    "observed_at",
    "entry_type",
    "size",
    "allocated_size",
    "preferred_io_block_size",
    "last_access_time",
    "last_modified_time",
    "creation_time",
    "metadata_change_time",
    "permissions",
    "owner_id",
    "group_id",
    "device_id",
    "inode",
    "link_count",
    "native_attributes",
)


def _validate_integer(value: Any, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"physical_profile.{field} must be an integer or None")


def _datetime_to_string(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, datetime):
        raise TypeError(f"physical_profile.{field} must be a datetime or None")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"physical_profile.{field} must be timezone-aware")
    if field == "observed_at" and value.utcoffset() != timedelta(0):
        raise ValueError("physical_profile.observed_at must be UTC")
    return value.isoformat()


def _physical_profile_to_dict(profile: PhysicalProfile) -> dict[str, object]:
    if type(profile) is not PhysicalProfile:
        raise TypeError("physical_profile must be an exact PhysicalProfile instance")

    if not isinstance(profile.exists, bool):
        raise TypeError("physical_profile.exists must be a bool")
    if profile.entry_type is not None and not isinstance(profile.entry_type, str):
        raise TypeError("physical_profile.entry_type must be a string or None")

    result: dict[str, object] = {}
    for field in _PROFILE_FIELDS:
        value = getattr(profile, field)
        if field == "observed_at":
            if value is None:
                raise ValueError("physical_profile.observed_at is required")
            result[field] = _datetime_to_string(value, field)
        elif field in _PROFILE_DATETIME_FIELDS:
            result[field] = _datetime_to_string(value, field)
        elif field == "native_attributes":
            if not isinstance(value, tuple):
                raise TypeError("physical_profile.native_attributes must be a tuple")
            attributes: dict[str, int] = {}
            for item in value:
                if not isinstance(item, tuple) or len(item) != 2:
                    raise TypeError(
                        "physical_profile.native_attributes entries must be key/value pairs"
                    )
                key, attribute_value = item
                if not isinstance(key, str):
                    raise TypeError(
                        "physical_profile.native_attributes keys must be strings"
                    )
                if key in attributes:
                    raise ValueError(
                        f"duplicate physical_profile.native_attributes key: {key!r}"
                    )
                if isinstance(attribute_value, bool) or not isinstance(attribute_value, int):
                    raise TypeError(
                        "physical_profile.native_attributes values must be integers"
                    )
                attributes[key] = attribute_value
            result[field] = {key: attributes[key] for key in sorted(attributes)}
        elif field == "exists":
            result[field] = value
        elif field == "entry_type":
            result[field] = value
        else:
            if value is not None:
                _validate_integer(value, field)
            result[field] = value

    return result


def _validate_resource(resource: object) -> None:
    if type(resource) not in _RESOURCE_TYPES:
        raise TypeError("resource must be a Directory, File or SymbolicLink instance, or a SpecialEntry instance")
    if not isinstance(resource.uid, str) or not resource.uid:
        raise ValueError("resource uid must be a non-empty string")
    if not isinstance(resource.name, str) or not resource.name:
        raise ValueError("resource name must be a non-empty string")

    if type(resource) is File:
        if resource.extension is not None and not isinstance(resource.extension, str):
            raise TypeError("file extension must be a string or None")
        if not isinstance(resource.filename(), str):
            raise TypeError("file filename must be a string")
    elif type(resource) is SymbolicLink:
        if not isinstance(resource.target, str) or not resource.target:
            raise ValueError("symbolic-link target must be a non-empty string")
    elif type(resource) is SpecialEntry:
        from .core.special_entry import SpecialEntryKind
        if not isinstance(resource.kind, SpecialEntryKind):
            raise TypeError("special-entry kind must be a SpecialEntryKind")
        device_kind = resource.kind in {SpecialEntryKind.CHARACTER_DEVICE, SpecialEntryKind.BLOCK_DEVICE}
        if device_kind:
            for field in ("device_major", "device_minor"):
                value = getattr(resource, field)
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise ValueError(f"special-entry {field} must be a non-negative integer")
        elif resource.device_major is not None or resource.device_minor is not None:
            raise ValueError("FIFO and socket entries cannot contain device numbers")


def filesystem_to_dict(
    resource: Directory | File | SymbolicLink | SpecialEntry,
    *,
    include_physical_profile: bool = False,
    max_depth: int | None = None,
) -> dict[str, object]:
    """Convert one modeled filesystem resource subtree to a versioned mapping.

    The supplied resource is depth zero. At a depth boundary, child resources
    are not visited; directories report whether modeled children were omitted.
    """
    if type(resource) not in _RESOURCE_TYPES:
        raise TypeError("resource must be a Directory, File or SymbolicLink instance, or a SpecialEntry instance")
    if not isinstance(include_physical_profile, bool):
        raise TypeError("include_physical_profile must be a bool")
    if max_depth is not None:
        if isinstance(max_depth, bool) or not isinstance(max_depth, int):
            raise TypeError("max_depth must be a non-negative integer or None")
        if max_depth < 0:
            raise ValueError("max_depth must be non-negative")

    if resource.parent is not None:
        if type(resource.parent) is not Directory:
            raise TypeError("filesystem resource parents must be Directory instances")
        if sum(child is resource for child in resource.parent.children) != 1:
            raise ValueError("inconsistent parent/child relationship")

    # Build records iteratively. The output is returned only after the entire
    # reachable portion has passed structural and field validation.
    records: dict[int, dict[str, object]] = {}
    directory_children: dict[int, list[object]] = {}
    visited: set[int] = set()
    stack: list[tuple[object, int, bool]] = [(resource, 0, False)]

    while stack:
        node, depth, expanded = stack.pop()
        identity = id(node)

        if expanded:
            record = records[identity]
            children = directory_children.pop(identity)
            record["children"] = [records[id(child)] for child in children]
            record["children_truncated"] = False
            continue

        _validate_resource(node)
        if identity in visited:
            raise ValueError("cycle or duplicate reference in filesystem hierarchy")
        visited.add(identity)

        resource_type = {
            Directory: "directory",
            File: "file",
            SymbolicLink: "symbolic_link",
            SpecialEntry: "special_entry",
        }[type(node)]
        record: dict[str, object] = {
            "type": resource_type,
            "uid": node.uid,
            "name": node.name,
        }

        if type(node) is File:
            record["extension"] = node.extension
            record["filename"] = node.filename()
        elif type(node) is SymbolicLink:
            record["target"] = node.target
        elif type(node) is SpecialEntry:
            record["kind"] = node.kind.value
            if node.device_major is not None:
                record["device_major"] = node.device_major
                record["device_minor"] = node.device_minor
        else:
            children = node.children
            at_boundary = max_depth is not None and depth >= max_depth
            if at_boundary:
                # Inspect only whether children exist; do not iterate or validate
                # child objects beyond the requested boundary.
                record["children"] = []
                record["children_truncated"] = bool(children)
            else:
                children = list(children)
                child_ids: set[int] = set()
                for child in children:
                    if type(child) not in _RESOURCE_TYPES:
                        raise TypeError(
                            "filesystem hierarchies can contain only Directory, File, "
                            "SymbolicLink or SpecialEntry instances"
                        )
                    if id(child) in child_ids:
                        raise ValueError("duplicate child reference in filesystem hierarchy")
                    child_ids.add(id(child))
                    if child.parent is not node:
                        raise ValueError("inconsistent parent/child relationship")

                record["children"] = []
                record["children_truncated"] = False
                directory_children[identity] = children
                stack.append((node, depth, True))
                for child in reversed(children):
                    stack.append((child, depth + 1, False))

        if include_physical_profile:
            cached_profile = getattr(node, "_physical_profile", None)
            if cached_profile is not None:
                record["physical_profile"] = _physical_profile_to_dict(cached_profile)

        records[identity] = record

    contains_special_entry = any(
        record.get("type") == "special_entry" for record in records.values()
    )
    return {
        "schema": SCHEMA_ID,
        "schema_version": SPECIAL_ENTRY_SCHEMA_VERSION if contains_special_entry else SCHEMA_VERSION,
        "root": records[id(resource)],
    }


def filesystem_to_json(
    resource: Directory | File | SymbolicLink | SpecialEntry,
    *,
    include_physical_profile: bool = False,
    max_depth: int | None = None,
    indent: int | None = 2,
) -> str:
    """Return deterministic JSON text for one modeled filesystem resource."""
    if indent is not None:
        if isinstance(indent, bool) or not isinstance(indent, int):
            raise TypeError("indent must be a non-negative integer or None")
        if indent < 0:
            raise ValueError("indent must be non-negative")

    document = filesystem_to_dict(
        resource,
        include_physical_profile=include_physical_profile,
        max_depth=max_depth,
    )
    options: dict[str, object] = {
        "ensure_ascii": False,
        "allow_nan": False,
        "sort_keys": False,
        "indent": indent,
    }
    if indent is None:
        options["separators"] = (",", ":")
    return json.dumps(document, **options)


__all__ = [
    "SCHEMA_ID",
    "SCHEMA_VERSION",
    "SPECIAL_ENTRY_SCHEMA_VERSION",
    "filesystem_to_dict",
    "filesystem_to_json",
]
