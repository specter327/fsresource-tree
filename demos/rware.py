#!/usr/bin/env python3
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

from fsresourcetree import Directory, File, resource_from_path
import crypt_stream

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
    parser.add_argument(
        "--web",
        action="store_true",
        help="launch the local WebGUI instead of the interactive CLI",
    )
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
        return crypt_stream.key.generate()

    if not value:
        raise ValueError("key cannot be empty")

    try:
        return crypt_stream.key.decode(value)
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
    """Serialize crypt-stream diagnostics without depending on exception text."""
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
) -> int:
    parser = build_parser()
    arguments = parse_arguments(argv)

    if arguments.web:
        try:
            try:
                from demos.rware_web import run_web_server
            except ModuleNotFoundError:
                from rware_web import run_web_server
        except ImportError as exc:
            parser.error(
                "WebGUI dependencies are missing; install them with "
                "'python -m pip install -e .[web]' "
                f"({exc})"
            )
        return run_web_server()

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
        encoded_key = crypt_stream.key.encode(secret_key)
        if operation == "encrypt" and arguments.key is None:
            key_path = store_generated_key(encoded_key)
            append_log(logfile, f"Clave generada y almacenada en: {key_path}")
        append_log(logfile, f"KEY: {encoded_key}")
        append_log(logfile, f"Clave Base64: {encoded_key}")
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
    """Preserve the command-line entry point."""
    return run_operation(argv)


if __name__ == "__main__":
    raise SystemExit(main())
