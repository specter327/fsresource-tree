#!/usr/bin/env python3
from __future__ import annotations

# Parametros
# --target <str>: 
# \tRecurso tipo directorio objetivo para la encriptacion recursiva
#   Si no se especifica, debe solicitarse en tiempo de ejecucion mediante interfaz CLI

# Algoritmo:
# 1. Resolucion de objetivo:
# \t1.1 Resolucion de ruta absoluta
#\t1.2 Resolucion de enlace simbolico (si aplica)
# \t1.3 Verifica la existencia del recurso - Debe existir
# \t1.4 Evalua el tipo del recurso - Debe ser una carpeta
#   1.5 Establece la carpeta objetivo
#
# 2. Exploracion recursiva
# \t2.1 Exploracion de carpeta objetivo
#\t2.2 Establecimiento de archivos objetivos (lista de rutas absolutas)
#
# 3. Operacion de recursos
#   3.1 Determinacion de operacion: cifrado / descifrado
#   3.2 Ejecucion de operacion determinada
#
# 4. Cifrado de archivos
#   4.1 Generacion de clave
#   4.2 Ciclo iterativo de cifrado
#   4.3 Impresion de resultados
#
# 5. Descifrado de archivos
#   5.1 Solicitud de clave por parametros: --key, o en tiempo de ejecucion mediante interfaz CLI
#   5.2 Filtramiento de recursos con marcador señalizador de cifrado: extension de encriptado
#   5.3 Ciclo iterativo de descifrado
#   5.4 Impresion de resultados

# Importacion de librerias
import argparse
import io
import asyncio
import datetime
import hashlib
import json
import getpass
import sys
import time
import shutil
import unicodedata
import re
from pathlib import Path
import typing
import os
import uuid
from dataclasses import dataclass
from typing import Any
import secrets
import socket
import threading

try:
    from starlette.applications import Starlette
    from starlette.exceptions import HTTPException
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, JSONResponse
    import uvicorn
except ImportError:
    Starlette = None
    HTTPException = None
    Request = None
    HTMLResponse = None
    JSONResponse = None
    uvicorn = None

from fsresourcetree import Directory, File, resource_from_path
import fscryptography

try:
    from demos.engine import AssuranceEngine
except ModuleNotFoundError:
    from engine import AssuranceEngine

# Definicion de constantes
ENCRYPTED_EXTENSION = ".fscrypt"

# Construccion de funciones
def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description="Prepare a directory as the target for recursive encryption."
    )
    interface_group = parser.add_mutually_exclusive_group()
    interface_group.add_argument(
        "--cli",
        dest="interface",
        action="store_const",
        const="cli",
        help="launch the interactive command-line interface (default)",
    )
    interface_group.add_argument(
        "--web",
        dest="interface",
        action="store_const",
        const="web",
        help="launch the local Web interface",
    )
    parser.set_defaults(interface="cli")
    parser.add_argument(
        "--target",
        metavar="DIRECTORY",
        help=(
            "directory to use as the encryption target; "
            "if omitted, it is requested interactively"
        ),
    )
    parser.add_argument(
        "--operation",
        choices=("encrypt", "decrypt"),
        help="operation to perform; if omitted, it is requested interactively",
    )
    parser.add_argument(
        "--logfile",
        metavar="FILE",
        help="append operation records to this log file",
    )
    parser.add_argument(
        "--key",
        metavar="BASE64",
        help="Base64-encoded encryption key; if omitted, it is generated or requested",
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
        value = input("Target directory: ").strip()
    except EOFError as exc:
        raise ValueError("no target directory was provided") from exc

    if not value:
        raise ValueError("target directory cannot be empty")

    return value


def request_operation() -> str:
    """Request the operation when --operation was not supplied."""
    try:
        value = input("Operation (encrypt/decrypt): ").strip().lower()
    except EOFError as exc:
        raise ValueError("no operation was provided") from exc

    operations = {
        "encrypt": "encrypt",
        "cifrar": "encrypt",
        "cifrado": "encrypt",
        "decrypt": "decrypt",
        "descifrar": "decrypt",
        "descifrado": "decrypt",
    }
    if value not in operations:
        raise ValueError("invalid operation; use encrypt or decrypt")

    return operations[value]


def resolve_target(value: str) -> Path:
    """Resolve and validate the target directory.

    Path.resolve(strict=True) makes the path absolute, resolves the target's
    symbolic links, and raises when the target does not exist.
    """
    if not value or not value.strip():
        raise ValueError("target directory cannot be empty")

    try:
        target = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"could not resolve target: {exc}") from exc

    if not target.is_dir():
        raise ValueError(f"target is not a directory: {target}")

    return target


def _scan_resource_path(resource: typing.Any, root: Directory, target: Path) -> Path:
    """Build an absolute physical path from a scanned model resource."""
    parts = []
    current = resource
    while current is not None and current is not root:
        if isinstance(current, File):
            parts.append(current.filename())
        else:
            parts.append(current.name)
        current = current.parent
    if current is not root:
        raise ValueError("el recurso explorado no pertenece a la raíz objetivo")
    return target.joinpath(*reversed(parts)).absolute()


def explore_target_details(directory: Path):
    """Explore a physical directory and preserve the complete ScanResult."""
    target = Path(directory).resolve()
    resource = resource_from_path(target)
    if not isinstance(resource, Directory):
        raise TypeError("el objetivo no es un directorio")

    try:
        scan_result = resource.scan(
            recursive=True,
            symlink_policy="accept",
            on_error="skip",
            special_entry_policy="skip",
        )

        files = []
        directories = [target]
        stack = [(resource, target)]
        while stack:
            current, current_path = stack.pop()
            for child in current.children:
                if isinstance(child, Directory):
                    child_path = current_path / child.name
                    directories.append(child_path)
                    stack.append((child, child_path))
                elif isinstance(child, File):
                    files.append(current_path / child.filename())

        return files, directories, scan_result, resource
    finally:
        # ScanResult retains immutable diagnostic data and model references;
        # the provider is no longer needed after discovery has completed.
        resource.close_provider()


def explore_target(directory: Path) -> typing.Tuple[list[Path], list[Path]]:
    """Preserve the original two-value API for existing callers."""
    files, directories, _, _ = explore_target_details(directory)
    return files, directories


def _timestamp() -> str:
    """Return a timezone-aware ISO-8601 timestamp."""
    return datetime.datetime.now().astimezone().isoformat(timespec="microseconds")


def _stage_start(logfile: Path | None, name: str) -> float:
    started = time.monotonic()
    append_log(logfile, "=" * 20)
    append_log(logfile, f"STAGE: {name}")
    append_log(logfile, "=" * 20)
    append_log(logfile, f"TIMESTAMP_START: {_timestamp()}")
    return started


def _stage_end(logfile: Path | None, started: float) -> float:
    elapsed = max(0.0, time.monotonic() - started)
    append_log(logfile, f"TIMESTAMP_END: {_timestamp()}")
    append_log(logfile, f"DURATION: {elapsed:.9f}")
    append_log(logfile, f"DURATION_SECONDS: {elapsed:.9f}")
    return elapsed


def log_scan_result(
    logfile: Path | None,
    target: Path,
    files: list[Path],
    directories: list[Path],
    scan_result: typing.Any,
) -> None:
    """Write the complete ScanResult summary and its individual diagnostics."""
    discovered = scan_result.discovered
    reused = scan_result.reused
    reused_files = sum(isinstance(item, File) for item in reused)
    reused_directories = sum(isinstance(item, Directory) for item in reused)
    error_entries = {(error.path, error.message) for error in scan_result.errors}
    normal_skipped = [
        (path, reason)
        for path, reason in scan_result.skipped
        if (path, reason) not in error_entries
    ]

    statistics = {
        "TOTAL_ENTRIES_EXAMINED": scan_result.examined_count,
        "TOTAL_RESOURCES_DISCOVERED": len(discovered),
        "TOTAL_FILES_IDENTIFIED": len(files),
        "TOTAL_DIRECTORIES_IDENTIFIED": len(directories),
        "TOTAL_FILES_REUSED": reused_files,
        "TOTAL_DIRECTORIES_REUSED": reused_directories,
        "TOTAL_SKIPPED": len(normal_skipped),
        "TOTAL_SKIPPED_WITH_ERRORS": len(scan_result.skipped),
        "TOTAL_ERRORS": len(scan_result.errors),
        "TOTAL_MOUNT_BOUNDARIES": len(scan_result.mount_boundaries),
        "SCAN_COMPLETED": scan_result.completed,
        "SCAN_ELAPSED_SECONDS": scan_result.elapsed_seconds,
    }
    for name, value in statistics.items():
        append_log(logfile, f"{name}: {value}")

    append_log(
        logfile,
        f"RESOURCE_IDENTIFIED: PATH={target} | TYPE=DIRECTORY | ROLE=TARGET_ROOT",
    )
    for item in discovered:
        resource_type = (
            "FILE" if isinstance(item, File)
            else "DIRECTORY" if isinstance(item, Directory)
            else type(item).__name__.upper()
        )
        append_log(
            logfile,
            f"DISCOVERED: PATH={_scan_resource_path(item, scan_result.directory, target)} | TYPE={resource_type}",
        )
    for item in reused:
        resource_type = (
            "FILE" if isinstance(item, File)
            else "DIRECTORY" if isinstance(item, Directory)
            else type(item).__name__.upper()
        )
        append_log(
            logfile,
            f"REUSED: PATH={_scan_resource_path(item, scan_result.directory, target)} | TYPE={resource_type}",
        )
    for path, reason in normal_skipped:
        skipped_path = Path(path)
        if not skipped_path.is_absolute():
            skipped_path = target / skipped_path
        append_log(logfile, f"SKIPPED: PATH={skipped_path} | REASON={reason}")
    for error in scan_result.errors:
        error_path = Path(error.path)
        if not error_path.is_absolute():
            error_path = target / error_path
        append_log(
            logfile,
            f"SCAN_ERROR: PATH={error_path} | ERROR_TYPE={error.error_type} | ERROR_MESSAGE={error.message}",
        )
    for boundary in scan_result.mount_boundaries:
        append_log(
            logfile,
            f"MOUNT_BOUNDARY: PATH={_scan_resource_path(boundary.directory, scan_result.directory, target)} | "
            f"PARENT_MOUNT_ID={boundary.parent_mount_id} | CHILD_MOUNT_ID={boundary.child_mount_id}",
        )


def store_generated_key(encoded_key: str) -> Path:
    """Store a generated key outside the target directory with restrictive permissions."""
    key_directory = Path.home() / ".config" / "rware" / "keys"
    key_directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    try:
        os.chmod(key_directory, 0o700)
    except OSError:
        pass

    key_path = key_directory / f"{uuid.uuid4().hex}.key"
    descriptor = os.open(
        key_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    with os.fdopen(descriptor, "w", encoding="ascii") as key_file:
        key_file.write(encoded_key)
        key_file.write("\n")

    return key_path


def is_managed_key(file: Path) -> bool:
    """Identify key files managed by rware."""
    key_directory = (Path.home() / ".config" / "rware" / "keys").resolve()
    try:
        file.resolve().relative_to(key_directory)
        return True
    except ValueError:
        return False


def resolve_key(operation: str, value: str | None) -> bytes:
    """Resolve a Base64 key from arguments or the interactive prompt."""
    if value is None and operation == "decrypt":
        try:
            value = getpass.getpass("Base64 key: ").strip()
        except EOFError as exc:
            raise ValueError("no key was provided") from exc

    if value is None:
        return fscryptography.key.generate()

    if not value:
        raise ValueError("key cannot be empty")

    try:
        return fscryptography.key.decode(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("key is not valid Base64") from exc


def append_log(path: Path | None, message: str) -> None:
    """Append one operation record to the log file, creating it if necessary."""
    if path is None:
        return

    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    with os.fdopen(descriptor, "a", encoding="utf-8") as log_file:
        log_file.write(message + "\n")


def is_log_file(file: Path, logfile: Path | None) -> bool:
    """Identify the operation log by its resolved absolute path."""
    if logfile is None:
        return False

    try:
        return file.resolve() == logfile
    except (OSError, RuntimeError):
        return file.absolute() == logfile


def sha256_file(file: Path, chunk_size: int = 1024 * 1024) -> str:
    """Calculate a file's SHA-256 digest without loading it entirely into memory."""
    digest = hashlib.sha256()
    with file.open("rb") as source:
        for chunk in iter(lambda: source.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


# Terminal UI acronym glossary:
# PROC = files processed; SEL = files selected; ID = files identified.
# OK = successful files; ERR = failed files; CUR = current file.
# MB = decimal megabytes (1 MB = 1,000,000 bytes); MB/s = MB per second.
# AVG = average; ETA = estimated time remaining; EST = estimated.
# OP = operation; LOG = operation log; B64 = Base64-encoded key.
# TUI = terminal user interface; TTY = interactive terminal; ANSI = terminal control codes.
# Progress colors: RED = 0-25%, YELLOW = >25-50%, GREEN = >50-100%.


def terminal_supports_color(stream: typing.TextIO | None = None) -> bool:
    """Determine whether the output stream supports ANSI colors."""
    stream = sys.stdout if stream is None else stream
    return (
        hasattr(stream, "isatty")
        and stream.isatty()
        and "NO_COLOR" not in os.environ
        and os.environ.get("TERM") != "dumb"
    )


def colorize(value: str, color: str, stream: typing.TextIO | None = None) -> str:
    """Apply an ANSI color when the output supports it."""
    if not terminal_supports_color(stream):
        return value
    return f"\033[{color}m{value}\033[0m"


def format_duration(seconds: float) -> str:
    """Format a duration as HH:MM:SS without wrapping after 24 hours."""
    total_seconds = max(0, int(seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def progress_color(percentage: float) -> str:
    """Return the requested progress color for a percentage."""
    if percentage <= 25:
        return "31;1"
    if percentage <= 50:
        return "33;1"
    return "32;1"


def _visible_width(value: str) -> int:
    """Return terminal display width, ignoring ANSI sequences and combining marks."""
    plain = re.sub(r"\033\[[0-9;]*m", "", value)
    return sum(
        0 if unicodedata.combining(character)
        else 2 if unicodedata.east_asian_width(character) in ("W", "F")
        else 1
        for character in plain
    )


def _truncate_display(value: str, width: int) -> str:
    """Fit a value to a terminal cell width, preserving its rightmost characters."""
    if width <= 0:
        return ""
    if _visible_width(value) <= width:
        return value
    plain = re.sub(r"\033\[[0-9;]*m", "", value)
    if width == 1:
        return "…"
    result = []
    used = 0
    for character in reversed(plain):
        char_width = (
            0 if unicodedata.combining(character)
            else 2 if unicodedata.east_asian_width(character) in ("W", "F")
            else 1
        )
        if used + char_width > width - 1:
            break
        result.append(character)
        used += char_width
    return "…" + "".join(reversed(result))


def _get_terminal_size(fallback: tuple[int, int] = (80, 24)) -> os.terminal_size:
    """Return terminal geometry without exposing shutil to test monkeypatches."""
    return shutil.get_terminal_size(fallback=fallback)


class ProgressDisplay:
    """Render an adaptive, in-place terminal dashboard for one operation."""

    def __init__(
        self, identified: int, selected: int, total_bytes: int,
        encoded_key: str, operation: str, target: Path,
        logfile: Path | None, unknown_size_files: int = 0,
        stream: typing.TextIO | None = None,
    ) -> None:
        self.identified = identified
        self.selected = selected
        self.total_bytes = max(0, total_bytes)
        self.unknown_size_files = max(0, unknown_size_files)
        self.encoded_key = encoded_key
        self.operation = operation.upper()
        self.target = str(target.absolute())
        self.logfile = str(logfile.absolute()) if logfile is not None else "DISABLED"
        self.stream = sys.stdout if stream is None else stream
        self.interactive = bool(
            hasattr(self.stream, "isatty")
            and self.stream.isatty()
            and os.environ.get("TERM") != "dumb"
        )
        self._last_line_count = 0
        self._last_terminal_size: tuple[int, int] | None = None
        self._cursor_hidden = False
        self.processed = self.successful = self.failed = 0
        self.processed_bytes = self.failed_bytes = 0
        self.current_file = "—"
        self.current_file_size = None
        self.status = "STARTING"
        self.elapsed = 0.0

    @staticmethod
    def _format_row(
        left: str, right: str, left_width: int, right_width: int,
        left_color: str | None = None, right_color: str | None = None,
        stream: typing.TextIO | None = None,
    ) -> str:
        left = _truncate_display(left, left_width)
        right = _truncate_display(right, right_width)
        lp = max(0, left_width - _visible_width(left))
        rp = max(0, right_width - _visible_width(right))
        if left_color is not None:
            left = colorize(left, left_color, stream)
        if right_color is not None:
            right = colorize(right, right_color, stream)
        return f"| {left}{' ' * lp} | {right}{' ' * rp} |"

    @staticmethod
    def _format_full_row(value: str, width: int) -> str:
        cell_width = max(1, width - 4)
        if ": " in value:
            label, content = value.split(": ", 1)
            prefix = f"{label}: "
            available = max(1, cell_width - _visible_width(prefix))
            value = prefix + _truncate_display(content, available)
        else:
            value = _truncate_display(value, cell_width)
        return f"| {value}{' ' * max(0, cell_width - _visible_width(value))} |"

    def _render(self) -> list[str]:
        width = max(20, _get_terminal_size(fallback=(100, 30)).columns)
        left_width = max(1, (width - 7) // 2)
        right_width = max(1, width - 7 - left_width)
        border = "+" + "-" * (left_width + 2) + "+" + "-" * (right_width + 2) + "+"
        pct = min(100.0, self.processed * 100.0 / self.selected) if self.selected else 100.0
        remaining = max(0, self.selected - self.processed)
        average = self.elapsed / self.processed if self.processed else 0.0
        eta = average * remaining if self.processed else 0.0
        estimated = self.elapsed + eta
        eta_label = format_duration(eta) if self.processed else "CALCULATING"
        estimated_label = format_duration(estimated) if self.processed else "CALCULATING"
        speed = self.processed_bytes / 1_000_000 / self.elapsed if self.elapsed > 0 else 0.0
        pending = max(0, self.total_bytes - self.processed_bytes - self.failed_bytes)
        size = f"{self.current_file_size / 1_000_000:.2f} MB" if self.current_file_size is not None else "UNKNOWN"
        bar_width = max(8, min(32, width - 35))
        filled = round(bar_width * pct / 100)
        bar = "█" * filled + "░" * (bar_width - filled)
        progress = colorize(f"PROGRESS [{bar}] {pct:6.2f}%", progress_color(pct), self.stream)
        rows = [
            border,
            self._format_full_row(f"RWARE  |  {self.operation}  |  {self.status}", width),
            border,
            self._format_full_row(f"PROC: {self.processed}/{self.selected}  |  SEL: {self.selected}  |  ID: {self.identified}", width),
            self._format_row(
                f"OK: {self.successful}", f"ERR: {self.failed}",
                left_width, right_width, "32;1", "31;1", self.stream,
            ),
            self._format_row(
                f"DATA DONE: {self.processed_bytes / 1_000_000:.2f} MB",
                f"DATA LEFT: {pending / 1_000_000:.2f} MB",
                left_width, right_width, "32", "34", self.stream,
            ),
            self._format_row(
                f"DATA ERR: {self.failed_bytes / 1_000_000:.2f} MB",
                f"SIZE UNKNOWN: {self.unknown_size_files}",
                left_width, right_width, "31", "33", self.stream,
            ),
            self._format_row(
                f"SPEED: {speed:.2f} MB/s", f"AVG/FILE: {average:.3f} s",
                left_width, right_width, "35", "36", self.stream,
            ),
            self._format_full_row(f"CUR FILE ({size}): {self.current_file}", width),
            self._format_full_row(progress, width),
            self._format_row(
                f"ELAPSED: {format_duration(self.elapsed)}", f"ETA: {eta_label}",
                left_width, right_width, "90", "96;1", self.stream,
            ),
            self._format_full_row(f"EST TOTAL: {estimated_label}", width),
            self._format_full_row(f"KEY (B64): {self.encoded_key}", width),
            self._format_full_row(f"OP: {self.operation}", width),
            self._format_full_row(f"TARGET: {self.target}", width),
            self._format_full_row(f"LOG: {self.logfile}", width),
            border,
        ]
        if terminal_supports_color(self.stream):
            for index, color in {
                0: "36;1", 1: "97;44;1", 2: "36;1", 3: "1;97",
                8: "96", 10: "90", 11: "93;1", 12: "94;1",
                13: "36", 14: "90", 15: "90", 16: "36;1",
            }.items():
                rows[index] = colorize(rows[index], color, self.stream)
        return rows

    def update(
        self, processed: int, successful: int, failed: int,
        processed_bytes: int, failed_bytes: int,
        current_file: str | Path, current_file_size: int | None,
        elapsed: float, status: str = "PROCESSING",
    ) -> None:
        """Update counters and redraw the dashboard in place on an interactive TTY."""
        self.processed, self.successful, self.failed = processed, successful, failed
        self.processed_bytes, self.failed_bytes = processed_bytes, failed_bytes
        self.current_file = str(current_file) if current_file else "—"
        self.current_file_size = current_file_size
        self.elapsed = max(0.0, elapsed)
        self.status = status.upper()
        if not self.interactive:
            return
        terminal_size = _get_terminal_size(fallback=(100, 30))
        geometry = (terminal_size.columns, terminal_size.lines)
        if self._last_terminal_size is not None and geometry != self._last_terminal_size:
            # Cursor coordinates from the previous geometry are no longer reliable.
            # Clear the viewport and restart at its origin to prevent stale fragments.
            self.stream.write("\033[2J\033[H")
            self._last_line_count = 0
        self._last_terminal_size = geometry
        rows = self._render()
        if not self._cursor_hidden:
            self.stream.write("\033[?25l")
            self._cursor_hidden = True
        elif self._last_line_count:
            self.stream.write(f"\033[{self._last_line_count}A")
        for row in rows:
            self.stream.write("\r\033[2K" + row + "\n")
        self.stream.flush()
        self._last_line_count = len(rows)

    def finish(self, status: str) -> None:
        """Render final state or emit one concise non-interactive summary."""
        self.status = status.upper()
        self.current_file = "—"
        if self.interactive:
            # The dashboard can wrap on narrow terminals. Clear the visible
            # viewport before the final render so stale rows cannot remain.
            self.stream.write("\033[2J\033[H")
            self._last_line_count = 0
            self._last_terminal_size = None
            self.update(
                self.processed, self.successful, self.failed,
                self.processed_bytes, self.failed_bytes,
                self.current_file, None, self.elapsed, self.status,
            )
        else:
            self.stream.write(
                f"RWARE {self.status}: PROC {self.processed}/{self.selected} | "
                f"OK {self.successful} | ERR {self.failed} | "
                f"DATA {self.processed_bytes / 1_000_000:.2f} MB\n"
            )
            self.stream.flush()
        self.close()

    def close(self) -> None:
        """Restore the terminal cursor after dashboard updates."""
        if self._cursor_hidden:
            self.stream.write("\033[?25h")
            self.stream.flush()
            self._cursor_hidden = False


def print_progress(
    processed: int,
    total: int,
    stream: typing.TextIO | None = None,
) -> None:
    """Legacy single-line progress renderer retained for existing callers."""
    stream = sys.stdout if stream is None else stream
    percentage = (processed / total) * 100 if total else 100.0
    width = 24
    completed = round(width * processed / total) if total else width
    bar = "█" * completed + "░" * (width - completed)
    if terminal_supports_color(stream):
        bar = colorize("█" * completed, progress_color(percentage), stream) + colorize(
            "░" * (width - completed), "90", stream
        )
        label = colorize("Progress", "96;1", stream)
        percentage_text = colorize(f"{percentage:6.2f}%", "1;97", stream)
        count_text = colorize(f"{processed}/{total}", "90", stream)
    else:
        label = "Progress"
        percentage_text = f"{percentage:6.2f}%"
        count_text = f"{processed}/{total}"
    stream.write(f"\r{label} [{bar}] {percentage_text} {count_text}")
    if processed >= total:
        stream.write("\n")
    stream.flush()


def select_resources(
    files: list[Path],
    operation: str,
) -> tuple[list[Path], list[Path]]:
    """Select files and derive destination names for an encryption operation.

    Encryption skips files already marked with the exact .fscrypt suffix.
    Decryption processes only files with that suffix and removes exactly one
    occurrence from the end of the filename.
    """
    if operation == "encrypt":
        candidates = [
            file for file in files
            if (
                not file.name.endswith(ENCRYPTED_EXTENSION)
                and not is_managed_key(file)
            )
        ]
        candidate_destinations = [
            file.with_name(file.name + ENCRYPTED_EXTENSION)
            for file in candidates
        ]
    elif operation == "decrypt":
        candidates = [
            file for file in files
            if file.name.endswith(ENCRYPTED_EXTENSION)
        ]
        candidate_destinations = [
            file.with_name(file.name[:-len(ENCRYPTED_EXTENSION)])
            for file in candidates
        ]
    else:
        raise ValueError(f"operación no válida: {operation}")

    # A collision belongs to one resource, not to the whole batch. Preserve
    # both files and continue with candidates whose destinations are free.
    eligible = [
        (file, destination)
        for file, destination in zip(candidates, candidate_destinations)
        if not os.path.lexists(destination)
    ]
    resources = [file for file, _ in eligible]
    destinations = [destination for _, destination in eligible]
    return resources, destinations


def log_selection_result(
    logfile: Path | None,
    files: list[Path],
    resources: list[Path],
    destinations: list[Path],
    operation: str,
    operation_logfile: Path | None,
) -> None:
    """Record every identified file and the reason for its selection decision."""
    selected = set(resources)
    destination_by_source = dict(zip(resources, destinations))
    append_log(logfile, f"TOTAL_FILES_IDENTIFIED: {len(files)}")
    append_log(logfile, f"TOTAL_FILES_SELECTED: {len(resources)}")
    append_log(logfile, f"TOTAL_FILES_EXCLUDED: {len(files) - len(resources)}")
    for file in files:
        if operation_logfile is not None and is_log_file(file, operation_logfile):
            decision, reason = "EXCLUDED", "operation_logfile"
        elif file in selected:
            decision, reason = "SELECTED", "eligible"
        elif operation == "encrypt" and file.name.endswith(ENCRYPTED_EXTENSION):
            decision, reason = "EXCLUDED", "existing_encryption_marker"
        elif operation == "encrypt" and is_managed_key(file):
            decision, reason = "EXCLUDED", "managed_key"
        elif operation == "decrypt" and not file.name.endswith(ENCRYPTED_EXTENSION):
            decision, reason = "EXCLUDED", "missing_encryption_marker"
        elif operation == "encrypt" and os.path.lexists(
            file.with_name(file.name + ENCRYPTED_EXTENSION)
        ):
            decision, reason = "EXCLUDED", "destination_exists"
        elif operation == "decrypt" and os.path.lexists(
            file.with_name(file.name[:-len(ENCRYPTED_EXTENSION)])
        ):
            decision, reason = "EXCLUDED", "destination_exists"
        else:
            decision, reason = "EXCLUDED", "selection_policy"
        destination = destination_by_source.get(file)
        append_log(
            logfile,
            f"SELECTION_RECORD: PATH={file} | TYPE=FILE | "
            f"DECISION={decision} | REASON={reason} | "
            f"DESTINATION={destination if destination is not None else 'UNAVAILABLE'}",
        )
        if decision == "SELECTED":
            append_log(logfile, f"SELECTED: PATH={file} | TYPE=FILE")


def _exception_payload(exc: BaseException, include_cause: bool = True) -> dict[str, typing.Any]:
    """Return structured exception context suitable for a JSON log record."""
    payload: dict[str, typing.Any] = {
        "type": type(exc).__name__,
        "message": str(exc),
        "errno": getattr(exc, "errno", None),
    }
    for name in (
        "operation", "stage", "path", "source", "destination",
        "partial_effects", "cleanup_error",
    ):
        value = getattr(exc, name, None)
        if value is not None:
            if isinstance(value, BaseException):
                value = _exception_payload(value, include_cause=False)
            elif isinstance(value, (tuple, list, set)):
                value = list(value)
            elif isinstance(value, Path):
                value = str(value)
            payload[name] = value
    cause = exc.__cause__ or (exc.__context__ if include_cause else None)
    if cause is not None and include_cause:
        payload["cause"] = _exception_payload(cause, include_cause=False)
    return payload


def inspect_resource_access(path: Path) -> dict[str, dict[str, typing.Any]]:
    """Observe access through a provider bound to a physical Directory root."""
    path = Path(path).absolute()
    if path.is_dir():
        root = resource_from_path(path)
        resource = root
    else:
        root = resource_from_path(path.parent)
        resource = resource_from_path(path, parent=root)

    if not isinstance(root, Directory):
        raise TypeError("el recurso padre no es un directorio")
    try:
        inspection = resource.inspect()
        observations = {}
        for name in ("existence", "readable", "writable", "executable"):
            observation = getattr(inspection, name)
            observations[name] = {
                "status": observation.status,
                "value": observation.value,
                "error_type": observation.error_type,
                "error_message": observation.error_message,
                "observed_at": (
                    observation.observed_at.isoformat()
                    if observation.observed_at is not None else None
                ),
            }
        return observations
    finally:
        root.close_provider()


def describe_operation_error(exc: Exception) -> str:
    """Serialize fscryptography diagnostics without depending on exception text."""
    fields = [f"type={type(exc).__name__}", f"message={exc}"]
    for name in ("operation", "stage", "path", "source", "destination", "errno", "partial_effects", "cleanup_error"):
        value = getattr(exc, name, None)
        if value is not None:
            fields.append(f"{name}={value!r}")
    cause = exc.__cause__
    if cause is not None:
        fields.append(f"cause={type(cause).__name__}: {cause}")
    return " | ".join(fields)


def evaluate_operation_requirements(source: dict[str, dict[str, typing.Any]], parent: dict[str, dict[str, typing.Any]]) -> tuple[str, dict[str, str]]:
    """Interpret the minimum observed access requirements for in-place transformation."""
    requirements = {
        "source_readable": source["readable"],
        "parent_writable": parent["writable"],
        "parent_executable": parent["executable"],
    }
    assessment = {}
    for name, observation in requirements.items():
        if observation["status"] != "available":
            assessment[name] = "unknown"
        elif observation["value"] is True:
            assessment[name] = "available"
        else:
            assessment[name] = "denied"
    if "denied" in assessment.values():
        overall = "blocked"
    elif all(value == "available" for value in assessment.values()):
        overall = "ready"
    else:
        overall = "indeterminate"
    return overall, assessment


def log_access_observations(logfile: Path | None, resource_path: Path, observations: dict[str, dict[str, typing.Any]]) -> None:
    """Write advisory access observations for one resource."""
    for name, observation in observations.items():
        append_log(logfile, "Acceso observado: "
            f"recurso={resource_path} | capacidad={name} | "
            f"status={observation['status']} | value={observation['value']!r} | "
            f"error_type={observation['error_type']!r} | "
            f"error_message={observation['error_message']!r} | "
            f"observed_at={observation['observed_at']!r}")


def run_operation(
    argv: list[str] | None = None,
    *,
    event_callback: typing.Callable[[typing.Any], None] | None = None,
    key_callback: typing.Callable[[str], None] | None = None,
    selection_callback: typing.Callable[[int, int], None] | None = None,
    show_progress: bool = True,
) -> int:
    parser = build_parser()
    arguments = parse_arguments(argv)

    if arguments.interface != "cli":
        parser.error("run_operation() executes the CLI workflow; use main() to select an interface")

    logfile = None
    if arguments.logfile is not None:
        try:
            logfile = Path(arguments.logfile).expanduser().resolve()
            append_log(logfile, "=" * 10)
            append_log(logfile, "Inicio de operación")
            append_log(logfile, f"LOGFILE: {logfile}")
        except OSError as exc:
            parser.error(f"no se pudo abrir el archivo de registro: {exc}")

    target_value = arguments.target
    if target_value is None:
        try:
            target_value = request_target()
        except ValueError as exc:
            parser.error(str(exc))

    try:
        target = resolve_target(target_value)
    except ValueError as exc:
        append_log(logfile, f"Error resolviendo el objetivo: {exc}")
        parser.error(str(exc))

    operation = arguments.operation
    if operation is None:
        try:
            operation = request_operation()
        except ValueError as exc:
            append_log(logfile, f"Error determinando la operación: {exc}")
            parser.error(str(exc))

    append_log(logfile, f"OPERATION: {operation.upper()}")
    append_log(logfile, f"TARGET: {target}")
    append_log(logfile, f"Directorio objetivo: {target}")
    append_log(logfile, f"Operación: {operation}")
    append_log(logfile, f"LOGFILE: {logfile if logfile is not None else 'DISABLED'}")

    exploration_started = _stage_start(logfile, "EXPLORATION")
    try:
        files, directories, scan_result, _ = explore_target_details(target)
    except (OSError, TypeError, ValueError) as exc:
        append_log(logfile, f"EXPLORATION_ERROR: {describe_operation_error(exc)}")
        _stage_end(logfile, exploration_started)
        parser.error(str(exc))

    log_scan_result(logfile, target, files, directories, scan_result)
    _stage_end(logfile, exploration_started)

    selection_started = _stage_start(logfile, "SELECTION")
    selection_candidates = [
        file for file in files if not is_log_file(file, logfile)
    ]
    try:
        resources, destinations = select_resources(selection_candidates, operation)
    except ValueError as exc:
        append_log(logfile, f"SELECTION_ERROR: {exc}")
        _stage_end(logfile, selection_started)
        parser.error(str(exc))

    append_log(logfile, "SELECTION_POLICY: ALL_FILES")
    append_log(
        logfile,
        "SELECTION_FILTER: "
        + (
            "exclude_existing_marker_and_managed_keys"
            if operation == "encrypt"
            else "require_encrypted_marker_suffix"
        ),
    )
    log_selection_result(
        logfile, files, resources, destinations, operation, logfile
    )
    _stage_end(logfile, selection_started)
    if selection_callback is not None:
        try:
            selection_callback(len(files), len(resources))
        except Exception:
            pass

    if not resources:
        append_log(logfile, "KEY: UNAVAILABLE (no resources selected)")
        append_log(logfile, "TOTAL_FILES_PROCESSED: 0")
        append_log(logfile, "TOTAL_SUCCESS: 0")
        append_log(logfile, "TOTAL_FAILED: 0")
        append_log(logfile, "TOTAL_TIME_SECONDS: 0")
        append_log(logfile, "AVERAGE_TIME_SECONDS: 0")
        append_log(logfile, "OPERATION_STATUS: COMPLETED")
        append_log(logfile, "TOTAL_BYTES_SELECTED: 0")
        append_log(logfile, "TOTAL_BYTES_PROCESSED: 0")
        append_log(logfile, "TOTAL_BYTES_PENDING: 0")
        append_log(logfile, "TOTAL_BYTES_FAILED: 0")
        append_log(logfile, "TOTAL_MB_SELECTED: 0")
        append_log(logfile, "TOTAL_MB_PROCESSED: 0")
        append_log(logfile, "TOTAL_MB_PENDING: 0")
        append_log(logfile, "TOTAL_MB_FAILED: 0")
        append_log(logfile, "AVERAGE_SPEED_MBPS: 0")
        append_log(logfile, "ETA_SECONDS: 0")
        append_log(logfile, "ESTIMATED_TOTAL_SECONDS: 0")
        append_log(logfile, "Fin de operación")
        append_log(logfile, "=" * 10)
        print("RWARE COMPLETED: PROC 0/0 | OK 0 | ERR 0 | DATA 0.00 MB")
        return 0

    try:
        secret_key = resolve_key(operation, arguments.key)
        encoded_key = fscryptography.key.encode(secret_key)
        if operation == "encrypt" and arguments.key is None:
            key_path = store_generated_key(encoded_key)
            append_log(logfile, f"Clave generada y almacenada en: {key_path}")
        append_log(logfile, f"KEY: {encoded_key}")
        append_log(logfile, f"Clave Base64: {encoded_key}")
        if show_progress:
            print(colorize(f"Base64 key: {encoded_key}", "93;1"))
        if key_callback is not None:
            try:
                key_callback(encoded_key)
            except Exception:
                pass
    except (OSError, TypeError, ValueError) as exc:
        append_log(logfile, f"Error resolviendo la clave: {exc}")
        parser.error(str(exc))

    processing_started = _stage_start(logfile, "PROCESSING")
    engine = AssuranceEngine(key=secret_key)
    requested_resources = list(resources)
    destination_by_source = {
        str(file.absolute()): destination.absolute()
        for file, destination in zip(resources, destinations)
    }
    selected_paths = engine.select_targets(
        [str(file.absolute()) for file in resources],
        operation,
    )
    if len(selected_paths) != len(requested_resources):
        selected_path_set = set(selected_paths)
        append_log(
            logfile,
            "ENGINE_SELECTION_RECONCILIATION: "
            f"REQUESTED={len(requested_resources)} | SELECTED={len(selected_paths)}",
        )
        for file in requested_resources:
            source = str(file.absolute())
            if source not in selected_path_set:
                append_log(
                    logfile,
                    f"ENGINE_SELECTION_EXCLUDED: PATH={source} | REASON=engine_revalidation",
                )
    resources = [Path(value) for value in selected_paths]
    destinations = [
        destination_by_source.get(
            str(file.absolute()),
            file.with_name(
                file.name + ENCRYPTED_EXTENSION
                if operation == "encrypt"
                else file.name[:-len(ENCRYPTED_EXTENSION)]
            ),
        )
        for file in resources
    ]
    file_sizes: dict[Path, int | None] = {}
    for file in resources:
        try:
            file_sizes[file] = file.stat().st_size
        except OSError as exc:
            file_sizes[file] = None
            append_log(logfile, f"FILE_SIZE_UNAVAILABLE: PATH={file.absolute()} | ERROR={exc}")
    total_bytes = sum(size for size in file_sizes.values() if size is not None)
    unknown_size_files = sum(size is None for size in file_sizes.values())
    total = len(resources)
    append_log(logfile, f"ENGINE_SELECTED_FILES: {total}")
    append_log(logfile, f"SELECTED_BYTES_ESTIMATE: {total_bytes}")
    append_log(logfile, f"SELECTED_MB_ESTIMATE: {total_bytes / 1_000_000:.6f}")
    append_log(logfile, f"FILES_WITH_UNKNOWN_SIZE_ESTIMATE: {unknown_size_files}")

    errors = []
    processed = 0
    successful = 0
    processed_bytes = 0
    failed_bytes = 0
    operation_started = time.monotonic()
    display = ProgressDisplay(
        identified=len(files), selected=total, total_bytes=total_bytes,
        encoded_key=encoded_key, operation=operation, target=target,
        logfile=logfile, unknown_size_files=unknown_size_files,
        stream=None if show_progress else io.StringIO(),
    )
    append_log(logfile, "DASHBOARD_VERSION: 1")
    append_log(logfile, "DASHBOARD_ACRONYMS: PROC=processed, SEL=selected, ID=identified, OK=success, ERR=errors, CUR=current, MB=decimal megabytes, AVG=average, ETA=estimated time remaining, EST=estimated, OP=operation, LOG=logfile, B64=Base64")
    display.update(0, 0, 0, 0, 0, "—", None, 0.0, "STARTING")

    file_started_at: dict[str, float] = {}
    file_timestamps: dict[str, str] = {}

    def publish_engine_event(event) -> None:
        source_path = Path(event.source)
        destination_path = Path(event.destination)
        current_size = file_sizes.get(source_path)
        stats = event.statistics
        if event_callback is not None:
            try:
                event_callback(event)
            except Exception:
                pass

        if event.event_type == "file_started":
            file_started_at[event.source] = time.monotonic()
            file_timestamps[event.source] = _timestamp()
            append_log(logfile, "=" * 12)
            append_log(logfile, f"FILE_RECORD_START: PATH={source_path}")
            append_log(logfile, f"OPERATION: {operation.upper()}")
            append_log(
                logfile,
                f"FILE_SIZE_BYTES: {current_size if current_size is not None else 'UNAVAILABLE'}",
            )
            try:
                source_access = inspect_resource_access(source_path)
                parent_access = inspect_resource_access(source_path.parent)
                log_access_observations(logfile, source_path, source_access)
                log_access_observations(logfile, source_path.parent, parent_access)
                readiness, requirements = evaluate_operation_requirements(
                    source_access, parent_access
                )
                append_log(
                    logfile,
                    f"READ: {source_access['readable']!r} | "
                    f"WRITE: {parent_access['writable']!r} | "
                    f"EXECUTE: {parent_access['executable']!r} | PATH={source_path}",
                )
                append_log(
                    logfile,
                    f"ACCESS_REQUIREMENTS: STATUS={readiness} | "
                    f"DETAIL={requirements!r} | PATH={source_path} | "
                    "NON_PREDICTIVE=True",
                )
            except Exception as inspection_error:
                append_log(
                    logfile,
                    f"ACCESS_INSPECTION_ERROR: PATH={source_path} | "
                    f"DETAIL={describe_operation_error(inspection_error)}",
                )
            display.update(
                stats.processed_files, stats.successful_files, stats.failed_files,
                stats.processed_bytes, stats.failed_bytes, source_path,
                current_size, stats.elapsed_time, "PROCESSING",
            )
            return

        result = event.result
        if result is None:
            return
        started_at = file_started_at.pop(event.source, time.monotonic())
        timestamp_start = file_timestamps.pop(event.source, _timestamp())
        elapsed = max(0.0, time.monotonic() - started_at)
        status = (
            "SUCCESS" if result.status == "success"
            else "SKIPPED" if result.status == "skipped"
            else "FAIL"
        )
        destination_status = (
            "PUBLISHED" if result.status == "success"
            else "SKIPPED" if result.status == "skipped"
            else "FAILED"
        )
        detail = (
            "NONE" if result.error_message is None
            else result.error_message
        )
        partial_effects = result.partial_effects
        source_hash = result.sha256_before or "UNAVAILABLE"
        final_hash = result.sha256_after or "UNAVAILABLE"
        append_log(logfile, f"HASH_ORIGINAL: {source_hash} | PATH={source_path}")
        append_log(
            logfile,
            f"SHA-256 antes del {'cifrado' if operation == 'encrypt' else 'descifrado'}: "
            f"{source_hash} | Archivo: {source_path}",
        )
        append_log(logfile, f"HASH_FINAL: {final_hash} | PATH={source_path}")
        append_log(
            logfile,
            f"SHA-256 después del {'cifrado' if operation == 'encrypt' else 'descifrado'}: "
            f"{final_hash} | Archivo: {destination_path}",
        )
        if result.status == "failed":
            append_log(
                logfile,
                f"PROCESSING_ERROR: PATH={source_path} | "
                f"ERROR={result.error_message} | PARTIAL_EFFECTS={partial_effects!r}",
            )
            append_log(
                logfile,
                "EXCEPTION_JSON: "
                + json.dumps(
                    {
                        "type": result.error_type,
                        "message": result.error_message,
                        "source": result.source,
                        "destination": result.destination,
                        "partial_effects": list(partial_effects),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            )
        file_processed_bytes = result.bytes_processed
        file_failed_bytes = result.bytes_failed
        file_speed = (
            file_processed_bytes / 1_000_000 / elapsed
            if elapsed > 0 else 0.0
        )
        append_log(logfile, f"FILE_BYTES_PROCESSED: {file_processed_bytes}")
        append_log(logfile, f"FILE_BYTES_FAILED: {file_failed_bytes}")
        append_log(logfile, f"FILE_DURATION_SECONDS: {result.duration:.9f}")
        append_log(logfile, f"FILE_SPEED_MBPS: {file_speed:.9f}")
        append_log(logfile, f"PATH: {source_path}")
        append_log(logfile, f"SOURCE_PATH: {source_path}")
        append_log(logfile, f"DESTINATION_PATH: {destination_path}")
        append_log(logfile, f"DESTINATION_STATUS: {destination_status}")
        append_log(logfile, f"HASH_ORIGINAL: {source_hash}")
        append_log(logfile, f"HASH_FINAL: {final_hash}")
        append_log(logfile, f"STATUS: {status}")
        append_log(logfile, f"DETAIL: {detail}")
        append_log(logfile, f"PARTIAL_EFFECTS: {partial_effects!r}")
        append_log(logfile, f"TIMESTAMP_START: {timestamp_start}")
        append_log(logfile, f"TIMESTAMP_END: {_timestamp()}")
        append_log(logfile, f"DURATION: {result.duration:.9f}")
        append_log(logfile, f"DURATION_SECONDS: {result.duration:.9f}")
        append_log(
            logfile,
            f"CONTENT_TRANSFORMED: {'content_transformed_in_place' in partial_effects}",
        )
        append_log(logfile, f"FILE_RECORD_END: PATH={source_path}")
        append_log(logfile, "=" * 12)
        pending_now = stats.pending_bytes
        average_now = (
            stats.elapsed_time / stats.processed_files
            if stats.processed_files else 0.0
        )
        snapshot = {
            "processed": stats.processed_files,
            "selected": stats.total_files,
            "identified": len(files),
            "success": stats.successful_files,
            "errors": stats.failed_files,
            "processed_bytes": stats.processed_bytes,
            "pending_bytes": pending_now,
            "failed_bytes": stats.failed_bytes,
            "average_seconds_per_file": average_now,
            "elapsed_seconds": stats.elapsed_time,
            "eta_seconds": stats.eta_seconds,
            "estimated_total_seconds": stats.elapsed_time + stats.eta_seconds,
            "current_file": str(source_path),
            "status": status,
        }
        append_log(
            logfile,
            "PROGRESS_SNAPSHOT: "
            + json.dumps(snapshot, ensure_ascii=False, sort_keys=True),
        )
        display.update(
            stats.processed_files, stats.successful_files, stats.failed_files,
            stats.processed_bytes, stats.failed_bytes, source_path,
            current_size, stats.elapsed_time, status,
        )
    engine.add_event_listener(publish_engine_event)
    try:
        display_started = time.monotonic()
        try:
            final_statistics = asyncio.run(
                engine.insure()
                if operation == "encrypt"
                else engine.uninsure()
            )
        except KeyboardInterrupt:
            elapsed_total = max(0.0, time.monotonic() - display_started)
            append_log(logfile, "OPERATION_STATUS: INTERRUPTED")
            append_log(logfile, f"TOTAL_FILES_PROCESSED: {display.processed}")
            append_log(logfile, f"TOTAL_SUCCESS: {display.successful}")
            append_log(logfile, f"TOTAL_FAILED: {display.failed}")
            append_log(logfile, f"TOTAL_BYTES_PROCESSED: {display.processed_bytes}")
            append_log(logfile, f"TOTAL_BYTES_FAILED: {display.failed_bytes}")
            append_log(
                logfile,
                f"TOTAL_BYTES_PENDING: {max(0, total_bytes - display.processed_bytes - display.failed_bytes)}",
            )
            display.finish("INTERRUPTED")
            raise
    finally:
        engine.remove_event_listener(publish_engine_event)
        engine.close()
        display.close()

    processed = final_statistics.processed_files
    successful = final_statistics.successful_files
    errors = [
        result for result in final_statistics.results
        if result.status == "failed"
    ]
    processed_bytes = final_statistics.processed_bytes
    failed_bytes = final_statistics.failed_bytes
    total_elapsed = final_statistics.elapsed_time
    average_elapsed = total_elapsed / processed if processed else 0.0
    average_speed = final_statistics.average_speed_mbps
    pending_bytes = final_statistics.pending_bytes
    display.elapsed = total_elapsed
    operation_status = "COMPLETED_WITH_ERRORS" if errors else "COMPLETED"
    _stage_end(logfile, processing_started)
    append_log(logfile, f"OPERATION_STATUS: {operation_status}")
    append_log(logfile, f"TOTAL_FILES_PROCESSED: {processed}")
    append_log(logfile, f"TOTAL_SUCCESS: {successful}")
    append_log(logfile, f"TOTAL_FAILED: {len(errors)}")
    append_log(logfile, f"Archivos procesados correctamente: {successful}")
    append_log(logfile, f"Errores: {len(errors)}")
    append_log(logfile, f"TOTAL_BYTES_SELECTED: {total_bytes}")
    append_log(logfile, f"TOTAL_BYTES_PROCESSED: {processed_bytes}")
    append_log(logfile, f"TOTAL_BYTES_PENDING: {pending_bytes}")
    append_log(logfile, f"TOTAL_BYTES_FAILED: {failed_bytes}")
    append_log(logfile, f"TOTAL_MB_SELECTED: {total_bytes / 1_000_000:.6f}")
    append_log(logfile, f"TOTAL_MB_PROCESSED: {processed_bytes / 1_000_000:.6f}")
    append_log(logfile, f"TOTAL_MB_PENDING: {pending_bytes / 1_000_000:.6f}")
    append_log(logfile, f"TOTAL_MB_FAILED: {failed_bytes / 1_000_000:.6f}")
    append_log(logfile, f"FILES_WITH_UNKNOWN_SIZE: {unknown_size_files}")
    append_log(logfile, f"AVERAGE_SPEED_MBPS: {average_speed:.9f}")
    append_log(logfile, "ETA_SECONDS: 0")
    append_log(logfile, f"ESTIMATED_TOTAL_SECONDS: {total_elapsed:.9f}")
    append_log(logfile, f"TOTAL_TIME: {total_elapsed:.9f}")
    append_log(logfile, f"AVERAGE_TIME: {average_elapsed:.9f}")
    append_log(logfile, f"TOTAL_TIME_SECONDS: {total_elapsed:.9f}")
    append_log(logfile, f"AVERAGE_TIME_SECONDS: {average_elapsed:.9f}")
    append_log(logfile, f"Fin de operación: {_timestamp()}")
    append_log(logfile, "=" * 10)
    display.elapsed = total_elapsed
    display.finish(operation_status)
    return 1 if errors else 0


def main(argv: list[str] | None = None) -> int:
    """Select the user interface and launch the shared RWARE application."""
    parser = build_parser()
    arguments = parse_arguments(argv)
    if arguments.interface == "web":
        try:
            return run_web_server()
        except ImportError as exc:
            parser.error(
                "Web interface dependencies are missing; install them with "
                "'python -m pip install -e .[web]' "
                f"({exc})"
            )
    return run_operation(argv)




# Web interface
# The Web layer is optional; CLI operation remains available without Starlette/Uvicorn.
_STATE_LOCK = threading.Lock()
_STATE: dict[str, Any] = {
    "status": "IDLE",
    "processed": 0,
    "selected": 0,
    "identified": 0,
    "successful": 0,
    "failed": 0,
    "skipped": 0,
    "processed_bytes": 0,
    "failed_bytes": 0,
    "skipped_bytes": 0,
    "pending_bytes": 0,
    "current_file": None,
    "current_file_size": None,
    "current_status": None,
    "elapsed_seconds": 0.0,
    "eta_seconds": None,
    "speed_mbps": 0.0,
    "operation": None,
    "target": None,
    "logfile": None,
    "key": None,
    "exit_code": None,
    "error": None,
}
_TOKEN = secrets.token_urlsafe(32)
_WORKER: threading.Thread | None = None


@dataclass(frozen=True)
class StartRequest:
    target: str
    operation: str
    logfile: str | None = None
    key: str | None = None


def _snapshot() -> dict[str, Any]:
    with _STATE_LOCK:
        data = dict(_STATE)
    selected = data["selected"]
    processed = data["processed"]
    elapsed = data["elapsed_seconds"]
    total_bytes = data.get("total_bytes", 0)
    pending = max(
        0,
        total_bytes
        - data["processed_bytes"]
        - data["failed_bytes"]
        - data.get("skipped_bytes", 0),
    )
    data.update(
        percentage=round(processed * 100 / selected, 2) if selected else 0.0,
        pending_bytes=data.get("pending_bytes", pending),
        speed_mbps=(
            data["speed_mbps"]
            if data.get("speed_mbps") is not None
            else data["processed_bytes"] / 1_000_000 / elapsed if elapsed > 0 else 0.0
        ),
        eta_seconds=(
            data["eta_seconds"]
            if data.get("eta_seconds") is not None
            else elapsed / processed * (selected - processed) if processed else None
        ),
    )
    return data


def _publish_key(encoded_key: str) -> None:
    with _STATE_LOCK:
        _STATE["key"] = encoded_key


def _publish_selection(identified: int, selected: int) -> None:
    with _STATE_LOCK:
        _STATE.update(
            identified=identified,
            selected=selected,
        )


def _publish_engine_event(event: Any) -> None:
    stats = event.statistics
    if stats is None:
        return

    result = getattr(event, "result", None)
    if event.event_type == "file_started":
        try:
            current_file_size = Path(event.source).stat().st_size
        except OSError:
            current_file_size = None
    elif result is not None:
        current_file_size = (
            getattr(result, "bytes_processed", 0)
            + getattr(result, "bytes_failed", 0)
            + getattr(result, "bytes_skipped", 0)
        )
    else:
        current_file_size = None

    with _STATE_LOCK:
        _STATE.update(
            status="PROCESSING",
            processed=stats.processed_files,
            selected=stats.total_files,
            successful=stats.successful_files,
            failed=stats.failed_files,
            skipped=getattr(stats, "skipped_files", 0),
            processed_bytes=stats.processed_bytes,
            failed_bytes=stats.failed_bytes,
            skipped_bytes=getattr(stats, "skipped_bytes", 0),
            total_bytes=stats.total_bytes,
            pending_bytes=getattr(
                stats,
                "pending_bytes",
                max(
                    0,
                    stats.total_bytes
                    - stats.processed_bytes
                    - stats.failed_bytes
                    - getattr(stats, "skipped_bytes", 0),
                ),
            ),
            current_file=event.source,
            current_file_size=current_file_size,
            current_status=getattr(stats, "current_status", None),
            elapsed_seconds=stats.elapsed_time,
            eta_seconds=getattr(stats, "eta_seconds", None),
            speed_mbps=getattr(stats, "average_speed_mbps", None),
        )


def _run_operation(request: StartRequest) -> None:
    global _WORKER
    try:
        argv = ["--cli", "--target", request.target, "--operation", request.operation]
        if request.logfile:
            argv.extend(["--logfile", request.logfile])
        if request.key:
            argv.extend(["--key", request.key])
        result = run_operation(
            argv,
            event_callback=_publish_engine_event,
            key_callback=_publish_key,
            selection_callback=_publish_selection,
            show_progress=False,
        )
        with _STATE_LOCK:
            _STATE["exit_code"] = result
            _STATE["status"] = "COMPLETED" if result == 0 else "COMPLETED_WITH_ERRORS"
    except BaseException as exc:
        with _STATE_LOCK:
            _STATE["status"] = "FAILED"
            _STATE["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        with _STATE_LOCK:
            if _STATE["status"] in {"STARTING", "PROCESSING"}:
                _STATE["status"] = "STOPPED"


class LocalOnlyMiddleware:
    """Restrict HTTP requests to loopback hosts and the active session token."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        host = headers.get(b"host", b"").decode("ascii", errors="ignore")
        host = host.split(":", 1)[0].strip("[]")
        if host not in {"127.0.0.1", "localhost"}:
            response = JSONResponse(
                status_code=403,
                content={"detail": "Local access only"},
            )
            await response(scope, receive, send)
            return

        token = headers.get(b"x-rware-token", b"").decode("ascii", errors="ignore")
        if scope.get("path") != "/" and token != _TOKEN:
            response = JSONResponse(
                status_code=403,
                content={"detail": "Invalid local session token"},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


app = None
if Starlette is not None:
    app = Starlette(
        debug=False,
        exception_handlers={HTTPException: http_exception_handler},
    )
    app.add_middleware(LocalOnlyMiddleware)


async def index(request: Request) -> HTMLResponse:
    return HTMLResponse(_PAGE.replace("__TOKEN__", _TOKEN))


async def browse(request: Request) -> JSONResponse:
    path = request.query_params.get("path")
    if path is not None and len(path) > 4096:
        raise HTTPException(status_code=400, detail="Path exceeds 4096 characters")
    candidate = Path(path).expanduser() if path else Path.home()
    try:
        directory = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid directory: {exc}") from exc
    if not directory.is_dir():
        raise HTTPException(status_code=400, detail="The selected path is not a directory")
    entries = []
    try:
        children = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
        for child in children:
            try:
                if child.is_dir():
                    entries.append({"name": child.name, "path": str(child), "type": "directory"})
            except OSError:
                continue
        entries.sort(key=lambda item: item["name"].casefold())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Permission denied") from exc
    return JSONResponse({
        "path": str(directory),
        "parent": str(directory.parent) if directory.parent != directory else None,
        "directories": entries,
        "home": str(Path.home()),
    })


async def status(request: Request) -> JSONResponse:
    return JSONResponse(_snapshot())


async def start(request: Request) -> JSONResponse:
    global _WORKER
    try:
        payload = await request.json()
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Request body must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object")
    target_value = payload.get("target")
    operation_value = payload.get("operation")
    logfile_value = payload.get("logfile")
    log_directory_value = payload.get("log_directory")
    key_value = payload.get("key")
    if not isinstance(target_value, str) or not target_value.strip() or len(target_value) > 4096:
        raise HTTPException(status_code=422, detail="Target must be a non-empty string of at most 4096 characters")
    if not isinstance(operation_value, str) or not operation_value or len(operation_value) > 16:
        raise HTTPException(status_code=422, detail="Operation must be a string of at most 16 characters")
    if logfile_value is not None and (not isinstance(logfile_value, str) or len(logfile_value) > 4096):
        raise HTTPException(status_code=422, detail="Logfile must be null or a string of at most 4096 characters")
    if log_directory_value is not None and (not isinstance(log_directory_value, str) or len(log_directory_value) > 4096):
        raise HTTPException(status_code=422, detail="Log directory must be null or a string of at most 4096 characters")
    if key_value is not None and (not isinstance(key_value, str) or len(key_value) > 512):
        raise HTTPException(status_code=422, detail="Key must be null or a string of at most 512 characters")
    request_data = StartRequest(
        target=target_value.strip(),
        operation=operation_value,
        logfile=logfile_value,
        key=key_value,
    )
    target = request_data.target
    try:
        resolved = resolve_target(target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if request_data.operation not in {"encrypt", "decrypt"}:
        raise HTTPException(status_code=400, detail="Operation must be encrypt or decrypt")
    if request_data.operation == "decrypt" and not request_data.key:
        raise HTTPException(status_code=400, detail="A Base64 key is required for decryption")
    try:
        if logfile_value:
            logfile_path = Path(logfile_value).expanduser().resolve()
        else:
            log_directory = Path(log_directory_value).expanduser() if log_directory_value else Path.home()
            log_directory = log_directory.resolve(strict=True)
            if not log_directory.is_dir():
                raise ValueError("The log destination is not a directory")
            date_code = datetime.datetime.now().strftime("%d-%m-%Y")
            random_code = secrets.token_hex(3)
            logfile_path = log_directory / f"rware-operacion-{date_code}-{random_code}.txt"
        if not logfile_path.parent.is_dir():
            raise ValueError("The log file parent directory does not exist")
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid log destination: {exc}") from exc
    with _STATE_LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            raise HTTPException(status_code=409, detail="An operation is already running")
        _STATE.clear()
        _STATE.update({
            "status": "STARTING",
            "processed": 0,
            "selected": 0,
            "identified": 0,
            "successful": 0,
            "failed": 0,
            "skipped": 0,
            "processed_bytes": 0,
            "failed_bytes": 0,
            "skipped_bytes": 0,
            "pending_bytes": 0,
            "current_file": None,
            "current_file_size": None,
            "current_status": None,
            "elapsed_seconds": 0.0,
            "eta_seconds": None,
            "speed_mbps": 0.0,
            "total_bytes": 0,
            "operation": request_data.operation,
            "target": str(resolved),
            "logfile": str(logfile_path),
            "key": None,
            "exit_code": None,
            "error": None,
        })
        _WORKER = threading.Thread(
            target=_run_operation,
            args=(StartRequest(target=str(resolved), operation=request_data.operation, logfile=str(logfile_path), key=request_data.key),),
            name="rware-web-operation",
            daemon=True,
        )
        _WORKER.start()
    return JSONResponse({"status": "STARTING", "logfile": str(logfile_path)})


if app is not None:
    app.add_route("/", index, methods=["GET"])
    app.add_route("/api/browse", browse, methods=["GET"])
    app.add_route("/api/status", status, methods=["GET"])
    app.add_route("/api/start", start, methods=["POST"])


_PAGE = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0a1020"><title>RWARE · Consola</title>
<style>
:root{color-scheme:dark;--bg:#080d19;--panel:#101a2c;--panel2:#14223a;--line:#263956;--text:#edf4ff;--muted:#91a4c3;--cyan:#59d8e8;--blue:#668cff;--green:#4ade9a;--red:#fb7185;--amber:#fbbf24}
*{box-sizing:border-box}html{min-width:320px}body{margin:0;min-height:100vh;background:radial-gradient(ellipse at 12% 0%,#172b4b 0,transparent 44%),var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
button,input,select{font:inherit}button{touch-action:manipulation}
main{width:min(1180px,100%);margin:0 auto;padding:clamp(14px,3vw,34px) clamp(12px,2.5vw,24px) 48px}
.top{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:22px;min-width:0}
.brand{display:flex;align-items:center;gap:12px;min-width:0}.mark{width:44px;height:44px;flex:0 0 44px;border-radius:14px;background:linear-gradient(145deg,#3dd5e8,#4779e8);display:grid;place-items:center;color:#07111f;font-weight:900;font-size:20px;box-shadow:0 8px 28px #3dd5e833}
h1{font-size:clamp(20px,3vw,25px);letter-spacing:.02em;margin:0}.sub{color:var(--muted);font-size:12px}.pill{flex:0 0 auto;border:1px solid var(--line);border-radius:999px;padding:7px 11px;color:var(--cyan);font-size:11px;letter-spacing:.06em}
.layout{display:grid;grid-template-columns:minmax(0,.95fr) minmax(0,1.05fr);gap:16px;align-items:start}
.panel{min-width:0;background:linear-gradient(160deg,#141f34ed,#0e1728f5);border:1px solid var(--line);border-radius:18px;padding:clamp(15px,2vw,22px);box-shadow:0 18px 45px #0003}
h2{font-size:14px;margin:0 0 17px;letter-spacing:.07em;text-transform:uppercase;color:#c2d2ec}.field{margin-bottom:16px;min-width:0}label{display:block;font-size:11px;color:var(--muted);margin-bottom:7px;letter-spacing:.04em}
input,select{width:100%;min-width:0;background:#091222;border:1px solid #2b3b59;border-radius:10px;color:var(--text);padding:11px 12px;outline:none}
input:focus,select:focus{border-color:var(--cyan);box-shadow:0 0 0 3px #57d6e81c}
.pathrow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px}.pathrow input{min-width:0}
.btn{border:1px solid #334967;background:#1a2a43;color:var(--text);border-radius:10px;padding:10px 13px;cursor:pointer;font-weight:650;white-space:nowrap;min-height:42px}
.btn:hover{filter:brightness(1.16)}.btn:focus-visible{outline:2px solid var(--cyan);outline-offset:2px}.btn:disabled{opacity:.45;cursor:not-allowed}
.primary{background:linear-gradient(120deg,#20b9cf,#477fe7);border:0;color:#061321;padding:13px 18px;width:100%;margin-top:5px}
.inline-actions{display:flex;gap:8px;align-items:center}.inline-actions input{flex:1}
.browser{margin-top:10px;border:1px solid var(--line);border-radius:13px;background:#091222;overflow:hidden}
.browserhead{display:grid;grid-template-columns:auto auto minmax(0,1fr) auto;align-items:center;gap:7px;padding:9px;border-bottom:1px solid var(--line)}
.browserpath{font-size:11px;color:#c2d2ec;overflow-wrap:anywhere;min-width:0;padding:0 4px}
.dirlist{max-height:min(34vh,260px);min-height:54px;overflow:auto;padding:5px;overscroll-behavior:contain}
.dir{display:flex;align-items:center;gap:9px;width:100%;min-height:42px;text-align:left;border:0;background:transparent;color:#dbe8ff;padding:9px 10px;border-radius:8px;cursor:pointer}
.dir:hover,.dir:focus-visible{background:#1b2b45;outline:none}.diricon{color:var(--cyan);font-size:15px;flex:0 0 18px}.dirname{overflow-wrap:anywhere;min-width:0;flex:1}.dirhint{color:var(--muted);font-size:10px}
.browserfoot{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:9px 10px;border-top:1px solid var(--line);background:#0d182b}
.browserfoot small{color:var(--muted);font-size:10px;overflow-wrap:anywhere;min-width:0}
.empty{padding:15px;color:var(--muted);font-size:12px;text-align:center}
.help{color:var(--muted);font-size:11px;margin-top:6px}.keytools{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px}.keytools input{min-width:0}.keyresult{margin-top:13px;padding:12px;background:#091222;border:1px solid #314664;border-radius:12px}.keyresulthead{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px}.keyresulthead strong{font-size:11px;color:var(--cyan);letter-spacing:.05em}.keyresult .keytools{grid-template-columns:minmax(0,1fr) auto auto}
.metrics{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}.metric{min-width:0;background:#0b1425;border:1px solid #243550;border-radius:12px;padding:12px}.metric span{display:block;color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.06em}.metric strong{display:block;font-size:clamp(17px,2.2vw,22px);margin-top:4px;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.progressbox{margin:17px 0}.progressmeta{display:flex;justify-content:space-between;gap:8px;color:var(--muted);font-size:11px;margin-bottom:8px}.track{height:10px;border-radius:99px;background:#26334a;overflow:hidden}.fill{height:100%;width:0;background:linear-gradient(90deg,#37c9dc,#5b8cff);border-radius:99px;transition:width .25s}
.statusline{display:flex;align-items:center;gap:9px;margin:0 0 14px;color:var(--muted);font-size:12px;overflow-wrap:anywhere}.dot{width:8px;height:8px;flex:0 0 8px;border-radius:50%;background:var(--amber);box-shadow:0 0 12px currentColor}.dot.good{background:var(--green)}.dot.bad{background:var(--red)}
.current{margin-top:12px;padding:11px;background:#0a1220;border:1px solid var(--line);border-radius:10px;min-width:0}.current span{display:block;color:var(--muted);font-size:10px;margin-bottom:4px}.current strong{display:block;font-size:11px;overflow-wrap:anywhere;word-break:break-word;font-weight:500}
.note{color:var(--muted);font-size:10px;margin-top:11px}.hidden{display:none!important}
@media(max-width:850px){.layout{grid-template-columns:minmax(0,1fr)}.panel{padding:18px}.metrics{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media(max-width:600px){main{padding:13px 10px 30px}.top{align-items:flex-start;margin-bottom:15px}.pill{font-size:9px;padding:6px 8px}.brand{gap:9px}.mark{width:39px;height:39px;flex-basis:39px;border-radius:12px}.sub{font-size:10px}.layout{gap:12px}.panel{border-radius:14px;padding:14px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.metric{padding:10px}.browserhead{grid-template-columns:auto auto minmax(0,1fr);}.browserhead .select-current{grid-column:1/-1;width:100%}.browserpath{font-size:10px}.dirlist{max-height:30vh}.pathrow{grid-template-columns:minmax(0,1fr) auto}.btn{padding:9px 10px;min-height:40px;font-size:12px}.keyresult .keytools{grid-template-columns:minmax(0,1fr) auto}.keyresult .copykey{grid-column:1/-1;width:100%}}
@media(max-width:370px){.pill{display:none}.pathrow{grid-template-columns:1fr}.pathrow .btn{width:100%}.metrics{gap:7px}.metric strong{font-size:17px}}
</style></head>
<body><main>
<header class="top"><div class="brand"><div class="mark">R</div><div><h1>RWARE</h1><div class="sub">Panel local de operaciones · Sesión privada</div></div></div><div class="pill">127.0.0.1 · PRIVADO</div></header>
<div class="layout">
<section class="panel"><h2>Configuración</h2>
<form id="setup">
<div class="field"><label for="target">CARPETA OBJETIVO</label><div class="pathrow"><input id="target" required placeholder="/ruta/absoluta/a/la/carpeta" autocomplete="off"><button class="btn" type="button" id="browseTarget">Explorar</button></div>
<div id="targetBrowser" class="browser hidden"><div class="browserhead"><button class="btn" type="button" id="targetHome" aria-label="Ir al inicio">⌂</button><button class="btn" type="button" id="targetUp" aria-label="Subir un nivel">↑</button><div id="targetPath" class="browserpath"></div><button class="btn select-current" type="button" id="targetSelect">Usar carpeta</button></div><div id="targetDirs" class="dirlist"></div><div class="browserfoot"><small id="targetSelected">Selecciona una carpeta</small><button class="btn" type="button" id="targetCancel">Cerrar</button></div></div></div>
<div class="field"><label for="operation">OPERACIÓN</label><select id="operation"><option value="encrypt">Cifrar</option><option value="decrypt">Descifrar</option></select></div>
<div class="field"><label for="key">CLAVE BASE64</label><div class="keytools"><input id="key" type="password" autocomplete="off" placeholder="Se genera automáticamente al cifrar"><button class="btn" type="button" id="toggleInputKey">Mostrar</button></div><div class="help">Puedes introducir una clave existente o consultar la clave generada durante la operación.</div></div>
<div class="field"><label for="logdir">CARPETA DEL REGISTRO</label><div class="pathrow"><input id="logdir" placeholder="Por defecto: carpeta personal" autocomplete="off"><button class="btn" type="button" id="browseLog">Explorar</button></div><div class="help">El archivo se nombrará automáticamente: rware-operacion-DD-MM-AAAA-codigoaleatorio.txt</div>
<div id="logBrowser" class="browser hidden"><div class="browserhead"><button class="btn" type="button" id="logHome" aria-label="Ir al inicio">⌂</button><button class="btn" type="button" id="logUp" aria-label="Subir un nivel">↑</button><div id="logPath" class="browserpath"></div><button class="btn select-current" type="button" id="logSelect">Usar carpeta</button></div><div id="logDirs" class="dirlist"></div><div class="browserfoot"><small id="logSelected">Selecciona una carpeta</small><button class="btn" type="button" id="logCancel">Cerrar</button></div></div></div>
<button class="btn primary" id="startBtn" type="submit">Iniciar operación</button>
<div class="note">La operación utiliza el motor existente. La ruta del registro y la clave se mantienen en esta sesión local.</div></form>
<div id="keyResult" class="keyresult hidden"><div class="keyresulthead"><strong>CLAVE DE LA OPERACIÓN</strong><span class="help">Guárdala para recuperar los archivos</span></div><div class="keytools"><input id="keyOutput" type="password" readonly autocomplete="off"><button class="btn" type="button" id="toggleOutputKey">Mostrar</button><button class="btn copykey" type="button" id="copyKey">Copiar clave</button></div></div>
</section>
<section class="panel"><h2>Estado y métricas</h2><div class="statusline"><i id="dot" class="dot"></i><span id="status">INACTIVO · Esperando configuración</span></div>
<div class="progressbox"><div class="progressmeta"><span>PROGRESO DE ARCHIVOS</span><strong id="percent">0.00%</strong></div><div class="track"><div id="fill" class="fill"></div></div></div>
<div class="metrics">
<div class="metric"><span>Procesados</span><strong id="processed">0 / 0</strong></div><div class="metric"><span>Correctos</span><strong id="success">0</strong></div>
<div class="metric"><span>Errores</span><strong id="failed">0</strong></div><div class="metric"><span>Velocidad</span><strong id="speed">0.00 MB/s</strong></div>
<div class="metric"><span>Datos completados</span><strong id="done">0.00 MB</strong></div><div class="metric"><span>Datos pendientes</span><strong id="pending">0.00 MB</strong></div>
<div class="metric"><span>Tiempo transcurrido</span><strong id="elapsed">00:00:00</strong></div><div class="metric"><span>Tiempo restante</span><strong id="eta">—</strong></div></div>
<div class="current"><span>ARCHIVO ACTUAL</span><strong id="current">—</strong></div><div class="current"><span>CARPETA OBJETIVO</span><strong id="targetView">—</strong></div><div class="current"><span>ARCHIVO DE REGISTRO</span><strong id="logView">—</strong></div>
</section></div></main>
<script>
const TOKEN="__TOKEN__",headers={"X-RWARE-TOKEN":TOKEN};
const $=id=>document.getElementById(id);let running=false;
const explorers={
 target:{path:null,selected:null,root:"targetBrowser",pathView:"targetPath",dirs:"targetDirs",selectedView:"targetSelected",up:"targetUp",home:"targetHome",field:"target"},
 log:{path:null,selected:null,root:"logBrowser",pathView:"logPath",dirs:"logDirs",selectedView:"logSelected",up:"logUp",home:"logHome",field:"logdir"}
};
async function api(url,options={}){const response=await fetch(url,{...options,headers:{...headers,...(options.headers||{})}});const data=await response.json();if(!response.ok)throw Error(data.detail||"Error en la solicitud");return data}
function human(bytes){return (Number(bytes||0)/1e6).toFixed(2)+" MB"}
function duration(seconds){if(seconds===null||seconds===undefined)return "—";let n=Math.max(0,Math.floor(seconds)),h=Math.floor(n/3600),m=Math.floor(n%3600/60),s=n%60;return [h,m,s].map(x=>String(x).padStart(2,"0")).join(":")}
async function browse(kind,path){const e=explorers[kind];try{const data=await api("/api/browse"+(path?"?path="+encodeURIComponent(path):""));e.path=data.path;e.selected=data.path;$(e.pathView).textContent=data.path;$(e.selectedView).textContent="Carpeta seleccionada: "+data.path;$(e.up).disabled=!data.parent;$(e.up).onclick=()=>browse(kind,data.parent);$(e.home).onclick=()=>browse(kind,data.home);const list=$(e.dirs);list.replaceChildren();if(!data.directories.length){const empty=document.createElement("div");empty.className="empty";empty.textContent="No hay subcarpetas en esta ubicación";list.append(empty)}for(const item of data.directories){const button=document.createElement("button");button.className="dir";button.type="button";const icon=document.createElement("span");icon.className="diricon";icon.textContent="▰";const name=document.createElement("span");name.className="dirname";name.textContent=item.name;const hint=document.createElement("span");hint.className="dirhint";hint.textContent="Abrir ›";button.append(icon,name,hint);button.onclick=()=>browse(kind,item.path);list.append(button)}$(e.root).classList.remove("hidden")}catch(error){alert(error.message)}}
function closeBrowser(kind){$(explorers[kind].root).classList.add("hidden")}
$("browseTarget").onclick=()=>browse("target",explorers.target.path||undefined);
$("browseLog").onclick=()=>browse("log",explorers.log.path||undefined);
$("targetSelect").onclick=()=>{$("target").value=explorers.target.selected;closeBrowser("target")};
$("logSelect").onclick=()=>{$("logdir").value=explorers.log.selected;closeBrowser("log")};
$("targetCancel").onclick=()=>closeBrowser("target");$("logCancel").onclick=()=>closeBrowser("log");
$("toggleInputKey").onclick=()=>{const field=$("key");field.type=field.type==="password"?"text":"password";$("toggleInputKey").textContent=field.type==="password"?"Mostrar":"Ocultar"};
$("toggleOutputKey").onclick=()=>{const field=$("keyOutput");field.type=field.type==="password"?"text":"password";$("toggleOutputKey").textContent=field.type==="password"?"Mostrar":"Ocultar"};
$("copyKey").onclick=async()=>{try{await navigator.clipboard.writeText($("keyOutput").value);$("copyKey").textContent="Copiada";setTimeout(()=>{$("copyKey").textContent="Copiar clave"},1400)}catch(error){$("copyKey").textContent="No disponible"}};
$("setup").onsubmit=async event=>{event.preventDefault();if(running)return;const payload={target:$("target").value.trim(),operation:$("operation").value,key:$("key").value||null,log_directory:$("logdir").value.trim()||null};try{const result=await api("/api/start",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});running=true;$("startBtn").disabled=true;$("logView").textContent=result.logfile;$("status").textContent="INICIANDO · Solicitud aceptada"}catch(error){alert(error.message)}};
async function refresh(){try{const d=await api("/api/status");$("status").textContent=d.status+(d.operation?" · "+d.operation.toUpperCase():"");$("dot").className="dot"+(["COMPLETED"].includes(d.status)?" good":["FAILED","COMPLETED_WITH_ERRORS"].includes(d.status)?" bad":"");$("percent").textContent=(d.percentage||0).toFixed(2)+"%";$("fill").style.width=(d.percentage||0)+"%";$("processed").textContent=d.processed+" / "+d.selected;$("success").textContent=d.successful;$("failed").textContent=d.failed;$("speed").textContent=(d.speed_mbps||0).toFixed(2)+" MB/s";$("done").textContent=human(d.processed_bytes);$("pending").textContent=human(d.pending_bytes);$("elapsed").textContent=duration(d.elapsed_seconds);$("eta").textContent=duration(d.eta_seconds);$("current").textContent=d.current_file||"—";$("targetView").textContent=d.target||"—";$("logView").textContent=d.logfile||"—";if(d.key){$("keyOutput").value=d.key;$("keyResult").classList.remove("hidden")}if(["COMPLETED","COMPLETED_WITH_ERRORS","FAILED","STOPPED"].includes(d.status)){running=false;$("startBtn").disabled=false;if(d.error)$("status").textContent+=" · "+d.error}}catch(error){$("status").textContent="ERROR DE CONEXIÓN · "+error.message}}
refresh();setInterval(refresh,700);
</script></body></html>"""


def run_web_server() -> int:
    """Run Uvicorn on an OS-assigned loopback port."""
    if app is None or uvicorn is None:
        raise ImportError("install the Web dependencies with 'python -m pip install -e .[web]'")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server_socket:
        server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server_socket.bind(("127.0.0.1", 0))
        server_socket.listen(128)
        port = server_socket.getsockname()[1]
        server_socket.setblocking(False)
        print(f"WebGUI interface server deployed on: http://127.0.0.1:{port}/", flush=True)
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = uvicorn.Server(config)
        try:
            server.run(sockets=[server_socket])
        except KeyboardInterrupt:
            server.should_exit = True
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
