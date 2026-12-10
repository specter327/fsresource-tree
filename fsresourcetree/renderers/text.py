"""Render filesystem resource hierarchies as configurable text trees."""

from __future__ import annotations

import unicodedata

from ..core.directory import Directory
from ..core.file import File
from ..core.symbolic_link import SymbolicLink
from ..core.special_entry import SpecialEntry
from ..query import QueryExpression
from .mermaid import _validate_options, _visible_resources

Resource = Directory | File | SymbolicLink | SpecialEntry

_UNICODE = ("├── ", "└── ", "│   ", "    ")
_ASCII = ("|-- ", "\\-- ", "|   ", "    ")


def _safe_text(value: str) -> str:
    """Make control and non-printing characters visible in a terminal."""
    result: list[str] = []
    for character in value:
        if character == "\n":
            result.append("\\n")
        elif character == "\r":
            result.append("\\r")
        elif character == "\t":
            result.append("\\t")
        elif unicodedata.category(character).startswith("C"):
            codepoint = ord(character)
            if codepoint <= 0xFF:
                result.append(f"\\x{codepoint:02x}")
            elif codepoint <= 0xFFFF:
                result.append(f"\\u{codepoint:04x}")
            else:
                result.append(f"\\U{codepoint:08x}")
        else:
            result.append(character)
    return "".join(result)


def _label(resource: Resource, *, show_type: bool, show_uid: bool) -> str:
    if isinstance(resource, Directory):
        kind, name = "DIR", resource.name
    elif isinstance(resource, SymbolicLink):
        kind, name = "LINK", f"{resource.name} -> {resource.target}"
    elif isinstance(resource, SpecialEntry):
        kind, name = f"SPECIAL:{resource.kind.value.upper()}", resource.name
    else:
        kind, name = "FILE", resource.filename()

    parts = [_safe_text(name)]
    if show_type:
        parts.insert(0, f"[{kind}]")
    if show_uid:
        parts.append(f"uid={resource.uid}")
    return " ".join(parts)


def text_tree(
    resource: Resource,
    *,
    max_depth: int | None = None,
    show_root: bool = True,
    style: str = "unicode",
    show_type: bool = False,
    show_uid: bool = False,
    query: QueryExpression | None = None,
    unknown: str = "omit",
) -> str:
    """Return a deterministic text representation of a modeled hierarchy.

    The supplied root has depth zero. Filtering is model-only and retains
    ancestors of included matches as structural connectors. Control
    characters in names and symbolic-link targets are visibly escaped.
    """
    if not isinstance(resource, (Directory, File, SymbolicLink, SpecialEntry)):
        raise TypeError("resource must be a Directory, File, SymbolicLink or SpecialEntry")
    _validate_options(max_depth, query, unknown)
    for name, value in (
        ("show_root", show_root),
        ("show_type", show_type),
        ("show_uid", show_uid),
    ):
        if not isinstance(value, bool):
            raise TypeError(f"{name} must be a bool")
    if not isinstance(style, str) or style not in {"unicode", "ascii"}:
        raise ValueError("style must be 'unicode' or 'ascii'")

    nodes, _ = _visible_resources(
        resource, max_depth=max_depth, query=query, unknown=unknown
    )
    if not nodes:
        return ""

    visible = {id(node) for node in nodes}
    branch, last_branch, continuation, blank = (
        _UNICODE if style == "unicode" else _ASCII
    )
    lines: list[str] = []

    if show_root:
        lines.append(_label(resource, show_type=show_type, show_uid=show_uid))

    if not isinstance(resource, Directory):
        return "\n".join(lines) if show_root else ""

    children = [child for child in resource.children if id(child) in visible]
    stack: list[tuple[Resource, str, bool]] = [
        (children[index], "", index == len(children) - 1)
        for index in range(len(children) - 1, -1, -1)
    ]

    # Iterative traversal avoids recursion limits on deep hierarchies.
    while stack:
        node, prefix, is_last = stack.pop()
        marker = last_branch if is_last else branch
        lines.append(
            prefix + marker + _label(node, show_type=show_type, show_uid=show_uid)
        )
        if isinstance(node, Directory):
            child_prefix = prefix + (blank if is_last else continuation)
            descendants = [
                child for child in node.children if id(child) in visible
            ]
            for index in range(len(descendants) - 1, -1, -1):
                stack.append((
                    descendants[index],
                    child_prefix,
                    index == len(descendants) - 1,
                ))

    return "\n".join(lines)


__all__ = ["text_tree"]
