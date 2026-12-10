"""Render filesystem resource hierarchies as safe Mermaid flowcharts."""

from __future__ import annotations

import unicodedata

from ..core.directory import Directory
from ..core.file import File
from ..core.symbolic_link import SymbolicLink
from ..core.special_entry import SpecialEntry
from ..operations.walker import walk
from ..query import (
    AllOf,
    AnyOf,
    FieldPredicate,
    QueryExpression,
    query_resources,
)

Resource = Directory | File | SymbolicLink | SpecialEntry
_QUERY_TYPES = (FieldPredicate, AllOf, AnyOf)
_UNKNOWN_POLICIES = frozenset({"omit", "include", "error"})


def _validate_options(max_depth: int | None, query, unknown: str) -> None:
    if max_depth is not None and (
        isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 0
    ):
        raise ValueError("max_depth must be a non-negative integer or None")
    if query is not None and not isinstance(query, _QUERY_TYPES):
        raise TypeError("query must be a FieldPredicate, AllOf, AnyOf or None")
    if not isinstance(unknown, str) or unknown not in _UNKNOWN_POLICIES:
        raise ValueError("unknown must be 'omit', 'include' or 'error'")


def _resource_label(resource: Resource) -> str:
    if isinstance(resource, File):
        return resource.filename()
    return resource.name


def _visible_resources(
    resource: Resource,
    *,
    max_depth: int | None,
    query: QueryExpression | None,
    unknown: str,
) -> tuple[list[Resource], dict[int, int]]:
    ordered = list(walk(resource, max_depth=max_depth))
    depths: dict[int, int] = {id(resource): 0}
    for node in ordered[1:]:
        parent_depth = depths.get(id(node.parent))
        if parent_depth is None:
            raise ValueError("walk yielded a resource outside the rendering root")
        depths[id(node)] = parent_depth + 1

    if query is None:
        return ordered, depths

    result = query_resources(resource, query, max_depth=max_depth)
    indeterminate = [item.resource for item in result.indeterminate]
    if unknown == "error" and indeterminate:
        fields = sorted({
            field for item in result.indeterminate for field in item.fields
        })
        raise ValueError(
            "query produced indeterminate results for fields: " + ", ".join(fields)
        )

    selected = {id(node) for node in result.matched}
    if unknown == "include":
        selected.update(id(node) for node in indeterminate)

    # Retain ancestors as connectors without changing their match status.
    by_identity = {id(node): node for node in ordered}
    for identity in tuple(selected):
        node = by_identity[identity]
        parent = node.parent
        while parent is not None and id(parent) in by_identity:
            selected.add(id(parent))
            if parent is resource:
                break
            parent = parent.parent

    return [node for node in ordered if id(node) in selected], depths


def _mermaid_label(value: str) -> str:
    """Encode untrusted labels using Mermaid's HTML-entity label syntax."""
    encoded: list[str] = []
    for character in value:
        codepoint = ord(character)
        category = unicodedata.category(character)
        if character == "&":
            encoded.append("#amp;")
        elif character == '"':
            encoded.append("#quot;")
        elif character == "<":
            encoded.append("#lt;")
        elif character == ">":
            encoded.append("#gt;")
        elif character == "\\":
            encoded.append("#92;")
        elif character == "|":
            encoded.append("#124;")
        elif character == "#":
            encoded.append("#35;")
        elif character == ";":
            encoded.append("#59;")
        elif category.startswith("C"):
            encoded.append(f"#{codepoint};")
        else:
            encoded.append(character)
    return "".join(encoded)


def _node_id(resource: Resource) -> str:
    # Hex-encoding the UID gives a stable identifier restricted to [0-9a-f].
    return "n" + resource.uid.encode("utf-8").hex()


def mermaid(
    resource: Resource,
    *,
    max_depth: int | None = None,
    query: QueryExpression | None = None,
    unknown: str = "omit",
) -> str:
    """Return a Mermaid flowchart for an already-modeled resource hierarchy.

    The root is depth zero. Symbolic links are terminal nodes; their targets
    are displayed as label data and are never resolved or traversed. Optional
    query filtering uses the in-memory query API and retains ancestors as
    connectors. This function performs no filesystem or provider operations.
    """
    if not isinstance(resource, (Directory, File, SymbolicLink, SpecialEntry)):
        raise TypeError("resource must be a Directory, File or SymbolicLink")
    _validate_options(max_depth, query, unknown)
    nodes, _ = _visible_resources(
        resource, max_depth=max_depth, query=query, unknown=unknown
    )
    if not nodes:
        return ""

    visible = {id(node) for node in nodes}
    identifiers: dict[int, str] = {}
    used_ids: set[str] = set()
    declarations: list[str] = []
    classes: list[str] = []
    edges: list[str] = []

    for node in nodes:
        identifier = _node_id(node)
        if identifier in used_ids:
            raise ValueError("resource UIDs must be unique within a rendered hierarchy")
        used_ids.add(identifier)
        identifiers[id(node)] = identifier

        label = _resource_label(node)
        if isinstance(node, Directory):
            kind = "directory"
            declaration = f'{identifier}(["{_mermaid_label(label)}"])'
        elif isinstance(node, SymbolicLink):
            kind = "symbolic_link"
            declaration = (
                f'{identifier}[/"{_mermaid_label(label + " → " + node.target)}"/]'
            )
        elif isinstance(node, SpecialEntry):
            kind = "special_entry"
            special_label = f"{label} [{node.kind.value}]"
            if node.device_major is not None:
                special_label += f" ({node.device_major}:{node.device_minor})"
            declaration = f'{identifier}[["{_mermaid_label(special_label)}"]]'
        else:
            kind = "file"
            declaration = f'{identifier}["{_mermaid_label(label)}"]'
        declarations.append(f"    {declaration}")
        classes.append(f"    class {identifier} {kind};")

    for node in nodes:
        if not isinstance(node, Directory):
            continue
        for child in node.children:
            if id(child) in visible:
                edges.append(
                    f"    {identifiers[id(node)]} --> {identifiers[id(child)]}"
                )

    class_definitions = [
        "    classDef directory fill:#e8f1ff,stroke:#4776b8,color:#172b4d;",
        "    classDef file fill:#edf7ed,stroke:#4d8b50,color:#183a1b;",
        "    classDef symbolic_link fill:#fff4df,stroke:#b7791f,color:#593b0c;",
        "    classDef special_entry fill:#f2eaff,stroke:#7652a8,color:#35204d;"
    ]
    return "\n".join([
        "flowchart TD",
        *declarations,
        *edges,
        *classes,
        *class_definitions,
    ])


__all__ = ["mermaid"]
