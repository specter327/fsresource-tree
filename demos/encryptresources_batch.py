#!/usr/bin/env python3
"""Recursively encrypt a directory into a separate, verifiable destination.

This demonstration never overwrites or deletes source files. Symbolic links
and non-regular filesystem entries are excluded. Each output is authenticated
by fscryptography and checked against the source SHA-256 before being recorded.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Callable

DEFAULT_SOURCE = Path("~/storage/shared/lab/")
DEFAULT_DESTINATION = Path("~/storage/shared/lab-encrypted/")
DEFAULT_KEY = Path("~/.config/fsresource-tree/encryptresources.key")
MANIFEST_NAME = "encryptresources.manifest.json"


def is_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def paths_overlap(first: Path, second: Path) -> bool:
    return is_within(first, second) or is_within(second, first)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def discover_regular_files(source: Path) -> tuple[list[Path], list[str]]:
    """Return regular files without following symlinks, plus traversal errors."""
    files: list[Path] = []
    errors: list[str] = []

    def on_error(error: OSError) -> None:
        errors.append(f"{error.filename or source}: {error}")

    for current, directories, filenames in os.walk(
        source, topdown=True, followlinks=False, onerror=on_error
    ):
        current_path = Path(current)
        kept_directories: list[str] = []
        for name in sorted(directories):
            candidate = current_path / name
            try:
                if stat.S_ISDIR(candidate.lstat().st_mode):
                    kept_directories.append(name)
            except OSError as error:
                errors.append(f"{candidate}: {error}")
        directories[:] = kept_directories

        for name in sorted(filenames):
            candidate = current_path / name
            try:
                mode = candidate.lstat().st_mode
                if stat.S_ISREG(mode):
                    files.append(candidate)
            except OSError as error:
                errors.append(f"{candidate}: {error}")

    return sorted(files), errors


def load_or_create_key(key_path: Path):
    from fscryptography import key

    key_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        key_path.parent.chmod(0o700)
    except OSError:
        pass

    if key_path.is_symlink():
        raise ValueError("La ruta de clave no puede ser un enlace simbólico.")
    if key_path.exists():
        if not key_path.is_file():
            raise ValueError("La ruta de clave existente no es un archivo regular.")
        if os.name == "posix" and stat.S_IMODE(key_path.stat().st_mode) & 0o077:
            raise PermissionError("La clave debe tener permisos 600.")
        return key.decode(key_path.read_text(encoding="ascii").strip())

    secret = key.generate()
    descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii") as stream:
        stream.write(key.encode(secret) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return secret


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        try:
            temporary.chmod(0o600)
        except OSError:
            pass
        os.replace(temporary, path)
    except BaseException:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def encrypt_batch(source: Path, destination: Path, key_path: Path) -> int:
    from fscryptography import Manager

    files, traversal_errors = discover_regular_files(source)
    if traversal_errors:
        print("No se iniciará el cifrado: el inventario tuvo errores.")
        for error in traversal_errors:
            print(f"  - {error}")
        return 2
    if not files:
        print("No se encontraron archivos regulares para cifrar.")
        return 0

    total_bytes = sum(path.stat().st_size for path in files)
    batch_manifest = destination / MANIFEST_NAME
    if batch_manifest.exists() or batch_manifest.is_symlink():
        raise FileExistsError(f"El manifiesto ya existe: {batch_manifest}")

    outputs: list[tuple[Path, Path, Path]] = []
    for original in files:
        relative = original.relative_to(source)
        encrypted = destination / (str(relative) + ".enc")
        manifest = encrypted.with_name(encrypted.name + ".manifest.json")
        if encrypted.exists() or encrypted.is_symlink():
            raise FileExistsError(f"El destino ya existe: {encrypted}")
        if manifest.exists() or manifest.is_symlink():
            raise FileExistsError(f"El manifiesto ya existe: {manifest}")
        outputs.append((original, encrypted, manifest))

    print("\n--- RESUMEN PREVIO ---")
    print(f"Origen:                 {source}")
    print(f"Destino cifrado:        {destination}")
    print(f"Archivos regulares:     {len(files)}")
    print(f"Tamaño total:           {total_bytes:,} bytes")
    print(f"Clave:                  {key_path}")
    print("Enlaces simbólicos:     excluidos")
    print("Archivos originales:    se conservarán")
    print("\nPara autorizar, escribe exactamente:")
    confirmation = f"CIFRAR {len(files)}"
    if input(f"> ").strip() != confirmation:
        print("Operación cancelada. No se cifró ningún archivo.")
        return 0

    secret = load_or_create_key(key_path)
    results: list[dict] = []
    manager = Manager(key=secret)
    try:
        for original, encrypted, manifest in outputs:
            encrypted.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            source_hash_before = sha256_file(original)
            source_size = original.stat().st_size
            try:
                manager.encrypt(str(original), str(encrypted))
                encrypted_hash = sha256_file(encrypted)

                with tempfile.TemporaryDirectory(
                    prefix="fsresource-tree-verify-"
                ) as temporary_directory:
                    restored = Path(temporary_directory) / "restored.bin"
                    manager.decrypt(str(encrypted), str(restored))
                    restored_hash = sha256_file(restored)
                    restored_size = restored.stat().st_size

                source_hash_after = sha256_file(original)
                verified = (
                    source_hash_before == source_hash_after
                    and restored_hash == source_hash_before
                    and restored_size == source_size
                )
                if not verified:
                    raise RuntimeError(
                        "El original cambió o el descifrado no coincide."
                    )

                record = {
                    "source_relative_path": original.relative_to(source).as_posix(),
                    "encrypted_relative_path": encrypted.relative_to(destination).as_posix(),
                    "source_size": source_size,
                    "source_sha256": source_hash_before,
                    "encrypted_size": encrypted.stat().st_size,
                    "encrypted_sha256": encrypted_hash,
                    "authenticated_decryption": True,
                    "restored_sha256": restored_hash,
                    "verified": True,
                    "source_retained": True,
                }
                write_json_atomic(
                    manifest,
                    {
                        "format": "fsresource-tree-encryption-file-v1",
                        "key_file": str(key_path),
                        **record,
                    },
                )
                results.append({"status": "verified", **record})
                print(f"[OK] {original.relative_to(source)}")
            except Exception as error:
                results.append(
                    {
                        "status": "error",
                        "source_relative_path": original.relative_to(source).as_posix(),
                        "encrypted_relative_path": encrypted.relative_to(destination).as_posix(),
                        "error": str(error),
                        "source_retained": True,
                    }
                )
                print(f"[ERROR] {original.relative_to(source)}: {error}")
    finally:
        manager.close()

    verified_count = sum(item["status"] == "verified" for item in results)
    error_count = len(results) - verified_count
    summary = {
        "format": "fsresource-tree-encryption-batch-v1",
        "source": str(source),
        "destination": str(destination),
        "key_file": str(key_path),
        "files_discovered": len(files),
        "bytes_discovered": total_bytes,
        "verified": verified_count,
        "errors": error_count,
        "source_files_deleted": 0,
        "results": results,
    }
    write_json_atomic(batch_manifest, summary)

    print("\n--- RESULTADO DEL LOTE ---")
    print(f"Verificados: {verified_count}")
    print(f"Errores:     {error_count}")
    print(f"Manifiesto:  {batch_manifest}")
    print("Los archivos originales se conservaron.")
    print("Respalda la clave fuera del dispositivo.")
    return 1 if error_count else 0


def main() -> int:
    print("fsresource-tree — cifrado recursivo verificable")
    print("Los originales nunca se sobrescriben ni se eliminan.")
    source_input = input(
        f"Directorio de origen [{DEFAULT_SOURCE.expanduser()}]: "
    ).strip()
    source = Path(source_input).expanduser() if source_input else DEFAULT_SOURCE.expanduser()
    if source.is_symlink():
        raise ValueError("El directorio de origen no puede ser un enlace simbólico.")
    source = source.resolve(strict=True)
    if not source.is_dir():
        raise ValueError("El origen debe ser un directorio.")

    destination_input = input(
        f"Directorio de destino [{DEFAULT_DESTINATION.expanduser()}]: "
    ).strip()
    destination = (
        Path(destination_input).expanduser()
        if destination_input
        else DEFAULT_DESTINATION.expanduser()
    )
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination = destination.resolve(strict=True)
    if paths_overlap(source, destination):
        raise ValueError("Origen y destino no pueden coincidir ni contenerse entre sí.")

    key_input = input(f"Archivo de clave [{DEFAULT_KEY.expanduser()}]: ").strip()
    key_path = Path(key_input).expanduser() if key_input else DEFAULT_KEY.expanduser()
    key_path = key_path.absolute()
    if is_within(key_path, source) or is_within(key_path, destination):
        raise ValueError("La clave debe almacenarse fuera del origen y del destino.")

    # Use fsresource-tree's filesystem scanner as the structural inventory gate.
    from fsresourcetree import Directory, resource_from_path

    root = resource_from_path(source)
    if not isinstance(root, Directory):
        raise ValueError("No se pudo construir el recurso Directory.")
    try:
        provider = root.filesystem_provider
        if provider is None:
            raise RuntimeError("No hay filesystem provider configurado.")
        with provider:
            scan = root.scan(
                recursive=True,
                on_error="skip",
                symlink_policy="accept",
            )
        print(
            f"\nInventario fsresource-tree: {scan.count} recursos; "
            f"{scan.examined_count} entradas examinadas."
        )
        if not scan.completed:
            raise RuntimeError(
                "El inventario no se completó; se cancela el cifrado."
            )
    finally:
        if root.filesystem_provider is not None:
            root.close_provider()

    return encrypt_batch(source, destination, key_path)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (EOFError, KeyboardInterrupt):
        print("\nOperación cancelada.")
        raise SystemExit(130)
    except (OSError, ValueError, RuntimeError, TypeError) as error:
        print(f"Error: {error}")
        raise SystemExit(2)
