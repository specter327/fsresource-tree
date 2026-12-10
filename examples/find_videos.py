#!/usr/bin/env python3
"""Recursively scan a directory and list files matching video extensions.

Examples:
    python examples/find_videos.py ~/Videos
    python examples/find_videos.py ~/Videos --extensions mp4,mkv,webm
    python examples/find_videos.py ~/Videos --shallow
    python examples/find_videos.py ~/Videos --include-symlinks

The filesystem is enumerated explicitly by Directory.scan(). Extension
filtering is then evaluated against the in-memory resource model; file
contents are never opened or inspected.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fsresourcetree import (
    Directory,
    FieldPredicate,
    query_resources,
    resource_from_path,
)

DEFAULT_VIDEO_EXTENSIONS = (
    "3gp",
    "avi",
    "flv",
    "m2ts",
    "m4v",
    "mkv",
    "mov",
    "mp4",
    "mpeg",
    "mpg",
    "mts",
    "ogv",
    "ts",
    "webm",
    "wmv",
)


def parse_extensions(value: str) -> tuple[str, ...]:
    """Normalize a comma-separated extension list and reject empty entries."""
    parts = value.split(",")
    if not parts or any(not item.strip() for item in parts):
        raise argparse.ArgumentTypeError(
            "provide one or more non-empty comma-separated file extensions"
        )

    extensions = tuple(
        dict.fromkeys(item.strip().removeprefix(".").casefold() for item in parts)
    )
    if any("/" in item or "\\" in item for item in extensions):
        raise argparse.ArgumentTypeError("extensions must not contain path separators")
    return extensions


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scan a directory and list files matching video extensions."
    )
    parser.add_argument("directory", type=Path, help="physical directory to explore")
    parser.add_argument(
        "--extensions",
        type=parse_extensions,
        default=DEFAULT_VIDEO_EXTENSIONS,
        metavar="EXT[,EXT...]",
        help=(
            "comma-separated extensions to match (case-insensitive; leading dots "
            "are optional). Default: common video extensions."
        ),
    )
    parser.add_argument(
        "--shallow",
        action="store_true",
        help="explore only immediate children instead of recursively",
    )
    parser.add_argument(
        "--follow-root-symlink",
        action="store_true",
        help="explicitly resolve and scan a symbolic-link root (for example Termux shared storage)",
    )
    parser.add_argument(
        "--include-symlinks",
        action="store_true",
        help="materialize symbolic links as terminal entries; never follow targets",
    )
    parser.add_argument(
        "--on-error",
        choices=("raise", "skip"),
        default="raise",
        help="how scan handles per-entry operational errors (default: raise)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    physical_root = args.directory.expanduser()

    try:
        root = resource_from_path(
            physical_root,
            follow_symlinks=args.follow_root_symlink,
        )
    except (OSError, TypeError, ValueError) as error:
        print(
            f"error: cannot materialize directory {physical_root}: {error}",
            file=sys.stderr,
        )
        return 2
    if not isinstance(root, Directory):
        print("error: path did not materialize as a Directory", file=sys.stderr)
        return 2

    provider = root.filesystem_provider
    if provider is None:
        print("error: the materialized root has no filesystem provider", file=sys.stderr)
        return 2

    try:
        with provider:
            scan_result = root.scan(
                recursive=not args.shallow,
                on_error=args.on_error,
                symlink_policy="accept" if args.include_symlinks else "skip",
            )
    except (OSError, TypeError, ValueError) as error:
        print(f"error: filesystem exploration failed: {error}", file=sys.stderr)
        return 2

    # Querying is model-only and uses the normalized extension field.
    query = FieldPredicate("extension", "in", args.extensions)
    matches = query_resources(root, query).matched

    for resource in matches:
        # Build the display path from modeled parent names and the explicit
        # extension field. Resource.path() intentionally represents logical
        # names and does not include a File extension.
        parts = [f"{resource.name}.{resource.extension}" if resource.extension else resource.name]
        parent = resource.parent
        while parent is not None and parent is not root:
            parts.append(parent.name)
            parent = parent.parent
        print(physical_root.joinpath(*reversed(parts)))

    print(
        (
            f"scan: discovered={scan_result.count}, "
            f"examined={scan_result.examined_count}, "
            f"videos={len(matches)}, skipped={len(scan_result.skipped)}, "
            f"errors={len(scan_result.errors)}, completed={scan_result.completed}"
        ),
        file=sys.stderr,
    )
    return 0 if scan_result.completed else 1


if __name__ == "__main__":
    raise SystemExit(main())
