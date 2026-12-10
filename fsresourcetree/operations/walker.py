"""Iterative traversal of filesystem resource hierarchies."""

from __future__ import annotations

from collections.abc import Iterator

from ..core.directory import Directory
from ..core.file import File
from ..core.symbolic_link import SymbolicLink
from ..core.special_entry import SpecialEntry


Resource = Directory | File | SymbolicLink | SpecialEntry


def walk(
    resource: Resource,
    inverse: bool = False,
    *,
    max_depth: int | None = None,
) -> Iterator[Resource]:
    """Traverse a subtree iteratively; inverse=True yields post-order.

    The root is depth zero. When max_depth is supplied, children below that
    depth are not visited or validated. This keeps bounded consumers from
    traversing unrelated deeper model branches.
    """
    if not isinstance(resource, (Directory, File, SymbolicLink, SpecialEntry)):
        raise TypeError("resource must be a Directory, File, SymbolicLink or SpecialEntry")
    if not isinstance(inverse, bool):
        raise TypeError("inverse must be a bool")
    if max_depth is not None and (
        isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 0
    ):
        raise ValueError("max_depth must be a non-negative integer or None")
    if resource.parent is not None:
        if not isinstance(resource.parent, Directory):
            raise TypeError("filesystem resource parents must be Directory instances")
        if sum(child is resource for child in resource.parent.children) != 1:
            raise ValueError("inconsistent parent/child relationship")

    stack: list[tuple[Resource, bool, int]] = [(resource, False, 0)]
    visited: set[int] = set()

    while stack:
        node, expanded, depth = stack.pop()
        if expanded:
            yield node
            continue

        identity = id(node)
        if identity in visited:
            raise ValueError("cycle or duplicate reference in filesystem hierarchy")
        visited.add(identity)

        if inverse:
            stack.append((node, True, depth))
        else:
            yield node

        if isinstance(node, Directory) and (
            max_depth is None or depth < max_depth
        ):
            children = node.children
            child_ids: set[int] = set()
            for child in children:
                if not isinstance(child, (Directory, File, SymbolicLink, SpecialEntry)):
                    raise TypeError(
                        "filesystem hierarchies can contain only Directory, File or SymbolicLink resources, "
                        "plus terminal SpecialEntry resources"
                    )
                if id(child) in child_ids:
                    raise ValueError("duplicate child reference in filesystem hierarchy")
                child_ids.add(id(child))
                if child.parent is not node:
                    raise ValueError("inconsistent parent/child relationship")
            stack.extend((child, False, depth + 1) for child in reversed(children))


__all__ = ["walk"]
