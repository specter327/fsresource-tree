#!/usr/bin/env python3
"""Remove residual .lock files recursively from a directory.

Run this utility only after stopping processes that may use fscryptography.
Lock files must not be removed while another process is using them.
"""

from __future__ import annotations

import argparse
import os
import stat
import sys
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Remove residual .lock files recursively from a directory."
    )
    parser.add_argument(
        "--target",
        required=True,
        metavar="DIRECTORY",
        help="directory to explore recursively",
    )
    return parser


def resolve_target(value: str) -> Path:
    if not value or not value.strip():
        raise ValueError("the target directory cannot be empty")

    try:
        target = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"cannot resolve target directory: {exc}") from exc

    if not target.is_dir():
        raise ValueError(f"target is not a directory: {target}")

    return target


def remove_lock_files(target: Path) -> tuple[int, int]:
    removed = 0
    errors = 0

    # followlinks=False prevents traversal outside the requested tree.
    for root, directories, filenames in os.walk(target, followlinks=False):
        # Do not descend into symbolic-link directories.
        root_path = Path(root)
        directories[:] = [
            name
            for name in directories
            if not (root_path / name).is_symlink()
        ]

        for filename in filenames:
            if not filename.endswith(".lock"):
                continue

            path = root_path / filename

            try:
                info = path.lstat()
                # Remove regular files only; never follow or unlink symlinks.
                if not stat.S_ISREG(info.st_mode):
                    continue

                path.unlink()
                removed += 1
                print(f"Removed: {path}")
            except OSError as exc:
                errors += 1
                print(f"Error: {path}: {exc}", file=sys.stderr)

    return removed, errors


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)

    try:
        target = resolve_target(arguments.target)
    except ValueError as exc:
        parser.error(str(exc))

    print(f"Target: {target}")
    print(
        "Warning: run only after stopping processes that may use "
        "fscryptography lock files."
    )

    removed, errors = remove_lock_files(target)

    print(f"Lock files removed: {removed}")
    print(f"Errors: {errors}")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
