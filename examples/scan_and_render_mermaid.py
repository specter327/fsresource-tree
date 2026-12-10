#!/usr/bin/env python3
"""Scan a physical directory and print or save a Mermaid flowchart.

Examples:
    python examples/scan_and_render_mermaid.py ~/workspace
    python examples/scan_and_render_mermaid.py ~/workspace --max-depth 3
    python examples/scan_and_render_mermaid.py ~/workspace --include-symlinks
    python examples/scan_and_render_mermaid.py ~/workspace --output workspace.mmd

The scan is explicit and provider-backed. Mermaid rendering operates only on
the in-memory model produced by the scan. Symbolic links are skipped unless
--include-symlinks is supplied; accepted links are shown as terminal nodes.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fsresourcetree import Directory, resource_from_path
from fsresourcetree.renderers import mermaid


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scan a directory and generate Mermaid flowchart source."
    )
    parser.add_argument(
        "directory",
        type=Path,
        help="physical directory to scan",
    )
    parser.add_argument(
        "--shallow",
        action="store_true",
        help="scan only immediate children instead of recursively",
    )
    parser.add_argument(
        "--include-symlinks",
        action="store_true",
        help="materialize symbolic links as terminal nodes (never follow targets)",
    )
    parser.add_argument(
        "--on-error",
        choices=("raise", "skip"),
        default="raise",
        help="how scan handles per-entry operational errors (default: raise)",
    )
    parser.add_argument(
        "--max-depth",
        type=int,
        default=None,
        help="maximum rendered depth below the root; 0 renders only the root",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="write Mermaid source to this file instead of stdout",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.max_depth is not None and args.max_depth < 0:
        print("error: --max-depth must be non-negative", file=sys.stderr)
        return 2
    physical_root = args.directory.expanduser()

    try:
        root = resource_from_path(physical_root)
    except (OSError, TypeError, ValueError) as error:
        print(f"error: cannot materialize directory {physical_root}: {error}", file=sys.stderr)
        return 2
    if not isinstance(root, Directory):
        print("error: path did not materialize as a Directory", file=sys.stderr)
        return 2

    provider = root.filesystem_provider
    if provider is None:
        print("error: the materialized root has no filesystem provider", file=sys.stderr)
        return 2

    with provider:
        result = root.scan(
            recursive=not args.shallow,
            on_error=args.on_error,
            symlink_policy="accept" if args.include_symlinks else "skip",
        )

    # Rendering happens after the provider closes: it reads only the model.
    source = mermaid(root, max_depth=args.max_depth)
    if not result.completed:
        source = "%% WARNING: filesystem scan was incomplete; this diagram is partial\n" + source

    if args.output is None:
        print(source)
    else:
        output = args.output.expanduser()
        output.write_text(source + "\n", encoding="utf-8")
        print(f"Mermaid source written to: {output}", file=sys.stderr)

    print(
        (
            f"scan: discovered={result.count}, reused={len(result.reused)}, "
            f"examined={result.examined_count}, skipped={len(result.skipped)}, "
            f"errors={len(result.errors)}, completed={result.completed}"
        ),
        file=sys.stderr,
    )
    if result.skipped:
        print(f"skipped entries: {len(result.skipped)}", file=sys.stderr)
    return 0 if result.completed else 1


if __name__ == "__main__":
    raise SystemExit(main())
