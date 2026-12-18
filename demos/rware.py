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
import datetime
import hashlib
import json
import getpass
import sys
import time
from pathlib import Path
import typing
import os
import uuid

from fsresourcetree import Directory, File, resource_from_path
import crypt_stream

# Definicion de constantes
ENCRYPTED_EXTENSION = ".fscrypt"

# Construccion de funciones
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
        value = input("Directorio objetivo: ").strip()
    except EOFError as exc:
        raise ValueError("no se recibió una ruta de directorio") from exc

    if not value:
        raise ValueError("la ruta del directorio objetivo no puede estar vacía")

    return value


def request_operation() -> str:
    """Request the operation when --operation was not supplied."""
    try:
        value = input("Operacion (encrypt/decrypt): ").strip().lower()
    except EOFError as exc:
        raise ValueError("no se recibió una operación") from exc

    operations = {
        "encrypt": "encrypt",
        "cifrar": "encrypt",
        "cifrado": "encrypt",
        "decrypt": "decrypt",
        "descifrar": "decrypt",
        "descifrado": "decrypt",
    }
    if value not in operations:
        raise ValueError("operación no válida; utiliza encrypt o decrypt")

    return operations[value]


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
            value = getpass.getpass("Clave Base64: ").strip()
        except EOFError as exc:
            raise ValueError("no se recibió una clave") from exc

    if value is None:
        return crypt_stream.key.generate()

    if not value:
        raise ValueError("la clave no puede estar vacía")

    try:
        return crypt_stream.key.decode(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("la clave no contiene un valor Base64 válido") from exc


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


def terminal_supports_color(stream: typing.TextIO | None = None) -> bool:
    """Determine whether the terminal supports ANSI colors."""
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


def print_progress(
    processed: int,
    total: int,
    stream: typing.TextIO | None = None,
) -> None:
    """Render an in-place progress bar for the current operation."""
    stream = sys.stdout if stream is None else stream
    percentage = (processed / total) * 100
    width = 24
    completed = round(width * processed / total)
    bar = "█" * completed + "░" * (width - completed)

    if terminal_supports_color(stream):
        bar = (
            colorize("█" * completed, "92", stream)
            + colorize("░" * (width - completed), "90", stream)
        )
        label = colorize("Progreso", "96;1", stream)
        percentage_text = colorize(f"{percentage:6.2f}%", "1;97", stream)
        count_text = colorize(f"{processed}/{total}", "90", stream)
    else:
        label = "Progreso"
        percentage_text = f"{percentage:6.2f}%"
        count_text = f"{processed}/{total}"

    stream.write(
        f"\r{label} [{bar}] {percentage_text} {count_text}"
    )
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
        resources = [
            file for file in files
            if (
                not file.name.endswith(ENCRYPTED_EXTENSION)
                and not is_managed_key(file)
            )
        ]
        destinations = [
            file.with_name(file.name + ENCRYPTED_EXTENSION)
            for file in resources
        ]
    elif operation == "decrypt":
        resources = [
            file for file in files
            if file.name.endswith(ENCRYPTED_EXTENSION)
        ]
        destinations = [
            file.with_name(file.name[:-len(ENCRYPTED_EXTENSION)])
            for file in resources
        ]
    else:
        raise ValueError(f"operación no válida: {operation}")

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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = parse_arguments(argv)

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

    if not resources:
        append_log(logfile, "KEY: UNAVAILABLE (no resources selected)")
        append_log(logfile, "TOTAL_FILES_PROCESSED: 0")
        append_log(logfile, "TOTAL_SUCCESS: 0")
        append_log(logfile, "TOTAL_FAILED: 0")
        append_log(logfile, "TOTAL_TIME_SECONDS: 0")
        append_log(logfile, "AVERAGE_TIME_SECONDS: 0")
        append_log(logfile, "Fin de operación")
        append_log(logfile, "=" * 10)
        print(colorize("Archivos procesados: 0", "92"))
        print(colorize("Errores: 0", "92"))
        return 0

    for destination in destinations:
        if os.path.lexists(destination):
            message = f"el destino ya existe: {destination}"
            append_log(logfile, f"Error de prevalidación: {message}")
            parser.error(message)

    try:
        secret_key = resolve_key(operation, arguments.key)
        encoded_key = crypt_stream.key.encode(secret_key)
        if operation == "encrypt" and arguments.key is None:
            key_path = store_generated_key(encoded_key)
            append_log(logfile, f"Clave generada y almacenada en: {key_path}")
        append_log(logfile, f"KEY: {encoded_key}")
        append_log(logfile, f"Clave Base64: {encoded_key}")
        print(colorize(f"Clave Base64: {encoded_key}", "93;1"))
    except (OSError, TypeError, ValueError) as exc:
        append_log(logfile, f"Error resolviendo la clave: {exc}")
        parser.error(str(exc))

    processing_started = _stage_start(logfile, "PROCESSING")
    manager = crypt_stream.Manager(key=secret_key)
    errors = []
    processed = 0
    successful = 0
    total = len(resources)
    operation_started = time.monotonic()

    try:
        for file, destiny_file in zip(resources, destinations):
            file_started = time.monotonic()
            timestamp_start = _timestamp()
            append_log(logfile, "=" * 12)
            append_log(logfile, f"FILE_RECORD_START: PATH={file.absolute()}")
            append_log(logfile, f"OPERATION: {operation.upper()}")
            source_path = file.absolute()
            destination_path = destiny_file.absolute()
            destination_status = "PENDING"
            source_hash = "UNAVAILABLE"
            final_hash = "UNAVAILABLE"
            status = "FAIL"
            detail = "NONE"
            partial_effects = ()

            try:
                try:
                    source_access = inspect_resource_access(file)
                    parent_access = inspect_resource_access(file.parent)
                    log_access_observations(logfile, file, source_access)
                    log_access_observations(logfile, file.parent, parent_access)
                    readiness, requirements = evaluate_operation_requirements(
                        source_access, parent_access
                    )
                    append_log(
                        logfile,
                        f"READ: {source_access['readable']!r} | "
                        f"WRITE: {parent_access['writable']!r} | "
                        f"EXECUTE: {parent_access['executable']!r} | PATH={file}",
                    )
                    append_log(
                        logfile,
                        f"ACCESS_REQUIREMENTS: STATUS={readiness} | "
                        f"DETAIL={requirements!r} | PATH={file} | "
                        "NON_PREDICTIVE=True",
                    )
                except Exception as inspection_error:
                    append_log(
                        logfile,
                        f"ACCESS_INSPECTION_ERROR: PATH={file} | "
                        f"DETAIL={describe_operation_error(inspection_error)}",
                    )

                source_hash = sha256_file(file)
                append_log(
                    logfile,
                    f"HASH_ORIGINAL: {source_hash} | PATH={source_path}",
                )
                append_log(
                    logfile,
                    f"SHA-256 antes del {'cifrado' if operation == 'encrypt' else 'descifrado'}: "
                    f"{source_hash} | Archivo: {file}",
                )
                if operation == "encrypt":
                    manager.file.encrypt(file)
                else:
                    manager.file.decrypt(file)
                partial_effects = ("content_transformed_in_place",)
                destination_path = source_path
                destination_status = "PENDING"

                final_hash = sha256_file(file)
                append_log(
                    logfile,
                    f"HASH_FINAL: {final_hash} | PATH={source_path}",
                )
                append_log(
                    logfile,
                    f"SHA-256 después del {'cifrado' if operation == 'encrypt' else 'descifrado'}: "
                    f"{final_hash} | Archivo: {destiny_file}",
                )
                try:
                    os.rename(file, destiny_file)
                except OSError as exc:
                    destination_path = source_path
                    destination_status = "PENDING"
                    detail = describe_operation_error(exc)
                    partial_effects = (
                        "content_transformed_in_place",
                        "marker_rename_failed",
                    )
                    raise
                destination_path = destiny_file.absolute()
                destination_status = "PUBLISHED"
                status = "SUCCESS"
                detail = "NONE"
                partial_effects = (
                    "content_transformed_in_place",
                    "destination_renamed",
                )
                successful += 1
            except Exception as exc:
                errors.append((file, exc))
                exception_effects = getattr(exc, "partial_effects", ())
                if exception_effects:
                    partial_effects = tuple(exception_effects)
                if not partial_effects:
                    destination_status = "UNAVAILABLE"
                if detail == "NONE":
                    detail = describe_operation_error(exc)
                append_log(
                    logfile,
                    f"PROCESSING_ERROR: PATH={source_path} | "
                    f"ERROR={describe_operation_error(exc)} | "
                    f"PARTIAL_EFFECTS={partial_effects!r}",
                )
                append_log(
                    logfile,
                    "EXCEPTION_JSON: "
                    + json.dumps(_exception_payload(exc), ensure_ascii=False, sort_keys=True),
                )
            finally:
                processed += 1
                elapsed = max(0.0, time.monotonic() - file_started)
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
                append_log(logfile, f"DURATION: {elapsed:.9f}")
                append_log(logfile, f"DURATION_SECONDS: {elapsed:.9f}")
                append_log(logfile, f"CONTENT_TRANSFORMED: {'content_transformed_in_place' in partial_effects}")
                append_log(logfile, f"FILE_RECORD_END: PATH={source_path}")
                append_log(logfile, "=" * 12)
                print_progress(processed, total)
    finally:
        manager.close()

    total_elapsed = max(0.0, time.monotonic() - operation_started)
    average_elapsed = total_elapsed / processed if processed else 0.0
    _stage_end(logfile, processing_started)
    append_log(logfile, f"TOTAL_FILES_PROCESSED: {processed}")
    append_log(logfile, f"TOTAL_SUCCESS: {successful}")
    append_log(logfile, f"TOTAL_FAILED: {len(errors)}")
    append_log(logfile, f"Archivos procesados correctamente: {successful}")
    append_log(logfile, f"Errores: {len(errors)}")
    append_log(logfile, f"TOTAL_TIME: {total_elapsed:.9f}")
    append_log(logfile, f"AVERAGE_TIME: {average_elapsed:.9f}")
    append_log(logfile, f"TOTAL_TIME_SECONDS: {total_elapsed:.9f}")
    append_log(logfile, f"AVERAGE_TIME_SECONDS: {average_elapsed:.9f}")
    append_log(logfile, f"Fin de operación: {_timestamp()}")
    append_log(logfile, "=" * 10)

    print(colorize(f"Archivos procesados: {successful}/{total}", "92" if successful == total else "93"))
    print(colorize(f"Errores: {len(errors)}", "91" if errors else "92"))

    return 1 if errors else 0

if __name__ == "__main__":
    raise SystemExit(main())
