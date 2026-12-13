#!/usr/bin/env python3
"""CLI entry point for the recursive resource-encryption demo.

This module currently handles argument reception and target-directory
validation. Resource discovery and encryption are implemented separately.
"""

import argparse
import sys
from pathlib import Path

from fsresourcetree import Directory, ScanResult, resource_from_path


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description="Prepare a directory as the target for recursive encryption."
    )
    parser.add_argument(
        "--target",
        metavar="DIRECTORY",
        help=(
            "directory to use as the encryption target; "
            "if omitted, it is requested interactively"
        ),
    )
    return parser


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments.

    When argv is not provided, read arguments explicitly from sys.argv.
    Supplying argv makes the parser straightforward to test.
    """
    arguments = sys.argv[1:] if argv is None else argv
    return build_parser().parse_args(arguments)


def request_target() -> str:
    """Request the target directory when --target was not supplied."""
    try:
        value = input("Directorio objetivo: ").strip()
    except EOFError as exc:
        raise ValueError("no se recibió una ruta de directorio") from exc

    if not value:
        raise ValueError("la ruta del directorio objetivo no puede estar vacía")

    return value


def resolve_target(value: str) -> Path:
    """Resolve and validate the target directory.

    Path.resolve(strict=True) makes the path absolute, resolves the target's
    symbolic links, and raises when the target does not exist.
    """
    if not value or not value.strip():
        raise ValueError("la ruta del directorio objetivo no puede estar vacía")

    try:
        target = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"no se pudo resolver el objetivo: {exc}") from exc

    if not target.is_dir():
        raise ValueError(f"el objetivo no es un directorio: {target}")

    return target


def explore_target(target: Path) -> ScanResult:
    resource = resource_from_path(target)
    if not isinstance(resource, Directory):
        raise TypeError("el objetivo no es un directorio")

    try:
        return resource.scan(
            recursive=True,
            symlink_policy="accept",
            on_error="skip",
            special_entry_policy="skip",
        )
    finally:
        resource.close_provider()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = parse_arguments(argv)

    target_value = arguments.target
    if target_value is None:
        try:
            target_value = request_target()
        except ValueError as exc:
            parser.error(str(exc))

    try:
        target = resolve_target(target_value)
    except ValueError as exc:
        parser.error(str(exc))

    try:
        result = explore_target(target)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        parser.error(f"no se pudo explorar el objetivo: {exc}")

    print(f"Directorio objetivo: {target}")
    print(f"Entradas examinadas: {result.examined_count}")
    print(f"Recursos descubiertos: {len(result.discovered)}")
    print(f"Recursos reutilizados: {len(result.reused)}")
    print(f"Entradas omitidas: {len(result.skipped)}")
    print(f"Errores: {len(result.errors)}")
    print(f"Exploración completa: {'sí' if result.completed else 'no'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
