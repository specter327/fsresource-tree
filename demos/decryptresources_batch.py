#!/usr/bin/env python3
"""Restore and verify a batch created by encryptresources_batch.py.

The encrypted inputs are never modified or removed. Restored files are written
to a separate directory, and existing paths are never overwritten.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path, PurePosixPath

DEFAULT_MANIFEST = Path("~/storage/shared/lab-encrypted/encryptresources.manifest.json")
DEFAULT_KEY = Path("~/.config/fsresource-tree/encryptresources.key")
DEFAULT_DESTINATION = Path("~/storage/shared/lab-restored/")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_relative_path(value: str) -> Path:
    """Convert a manifest POSIX path into a safe, non-empty relative path."""
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError(f"Ruta relativa inválida en el manifiesto: {value!r}")
    relative = PurePosixPath(value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ValueError(f"Ruta fuera del directorio permitido: {value!r}")
    return Path(*relative.parts)


def load_batch_manifest(path: Path) -> tuple[dict, list[dict]]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("El manifiesto debe ser un archivo regular, no un enlace simbólico.")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("El manifiesto debe contener un objeto JSON.")
    if payload.get("format") != "fsresource-tree-encryption-batch-v1":
        raise ValueError("Formato de manifiesto no compatible.")
    results = payload.get("results")
    if not isinstance(results, list):
        raise ValueError("El manifiesto no contiene una lista de resultados.")
    verified = []
    for item in results:
        if not isinstance(item, dict):
            raise ValueError("Registro inválido en el manifiesto.")
        if item.get("status") == "verified" and item.get("verified") is True:
            safe_relative_path(item.get("source_relative_path"))
            safe_relative_path(item.get("encrypted_relative_path"))
            digest = item.get("encrypted_sha256")
            source_digest = item.get("source_sha256")
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(character not in "0123456789abcdefABCDEF" for character in digest)
            ):
                raise ValueError("SHA-256 cifrado inválido en el manifiesto.")
            if (
                not isinstance(source_digest, str)
                or len(source_digest) != 64
                or any(character not in "0123456789abcdefABCDEF" for character in source_digest)
            ):
                raise ValueError("SHA-256 original inválido en el manifiesto.")
            # Normalize accepted hexadecimal digests because hashlib.hexdigest()\n            # always returns lowercase; this avoids rejecting valid uppercase manifests.\n            item["encrypted_sha256"] = digest.lower()\n            item["source_sha256"] = source_digest.lower()\n            if type(item.get("source_size")) is not int or item["source_size"] < 0:\n                raise ValueError("Tamaño original inválido en el manifiesto.")\n            verified.append(item)
    return payload, verified


def is_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def load_secret(key_path: Path):
    from fscryptography import key

    if key_path.is_symlink() or not key_path.is_file():
        raise ValueError("La clave debe ser un archivo regular y no un enlace simbólico.")
    if os.name == "posix" and stat.S_IMODE(key_path.stat().st_mode) & 0o077:
        raise PermissionError("La clave debe tener permisos 600.")
    return key.decode(key_path.read_text(encoding="ascii").strip())


def restore_batch(manifest_path: Path, key_path: Path, destination: Path) -> int:
    from fscryptography import Manager

    manifest, records = load_batch_manifest(manifest_path)
    if not records:
        print("El manifiesto no contiene archivos cifrados verificados para restaurar.")
        return 0

    encrypted_root = manifest_path.parent.resolve(strict=True)
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination = destination.resolve(strict=True)
    if is_within(destination, encrypted_root) or is_within(encrypted_root, destination):
        raise ValueError("El destino de restauración no puede coincidir ni solaparse con el lote cifrado.")
    key_path = key_path.absolute()
    if is_within(key_path, destination) or is_within(key_path, encrypted_root):
        raise ValueError("La clave debe permanecer fuera del destino y del lote cifrado.")

    report_path = destination / "encryptresources.restore.manifest.json"
    if report_path.exists() or report_path.is_symlink():
        raise FileExistsError(f"El informe de restauración ya existe: {report_path}")

    planned: list[tuple[dict, Path, Path]] = []
    seen_outputs: set[Path] = set()
    for record in records:
        encrypted_relative = safe_relative_path(record["encrypted_relative_path"])
        restored_relative = safe_relative_path(record["source_relative_path"])
        encrypted = encrypted_root / encrypted_relative
        output = destination / restored_relative
        if not is_within(encrypted, encrypted_root) or not is_within(output, destination):
            raise ValueError("Una ruta del manifiesto escapa de su directorio permitido.")
        if output in seen_outputs:
            raise ValueError(f"Dos registros apuntan al mismo destino: {output}")
        seen_outputs.add(output)
        # Reject symlinked path components, not just a symlink at the leaf.
        current = encrypted_root
        for part in encrypted_relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError(f"El árbol cifrado contiene un enlace simbólico: {current}")
        if not encrypted.is_file():
            raise FileNotFoundError(f"Archivo cifrado ausente o no regular: {encrypted}")
        current = destination
        for part in restored_relative.parts[:-1]:
            current = current / part
            if current.is_symlink():
                raise ValueError(f"El destino contiene un directorio simbólico: {current}")
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"El destino ya existe; no se sobrescribirá: {output}")
        planned.append((record, encrypted, output))

    print("\n--- RESUMEN PREVIO DE RESTAURACIÓN ---")
    print(f"Manifiesto:             {manifest_path}")
    print(f"Archivos cifrados:      {len(planned)}")
    print(f"Destino de recuperación:{destination}")
    print(f"Clave:                  {key_path}")
    print("Archivos cifrados:      se conservarán")
    print("Archivos existentes:    nunca se sobrescribirán")
    print("\nPara autorizar, escribe exactamente:")
    if input("> ").strip() != f"RESTAURAR {len(planned)}":
        print("Operación cancelada. No se restauró ningún archivo.")
        return 0

    secret = load_secret(key_path)
    manager = Manager(key=secret)
    results: list[dict] = []
    try:
        for record, encrypted, output in planned:
            relative = record["source_relative_path"]
            try:
                actual_encrypted_hash = sha256_file(encrypted)
                if actual_encrypted_hash != record["encrypted_sha256"]:
                    raise ValueError("El SHA-256 del archivo cifrado no coincide con el manifiesto.")

                output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if not is_within(output.parent.resolve(strict=True), destination):
                    raise ValueError("Un directorio de destino escapa de la raíz de restauración.")
                with tempfile.TemporaryDirectory(
                    prefix="fsresource-tree-restore-", dir=output.parent
                ) as temporary_directory:
                    temporary = Path(temporary_directory) / "restored.tmp"
                    manager.decrypt(str(encrypted), str(temporary))
                    restored_size = temporary.stat().st_size
                    restored_hash = sha256_file(temporary)
                    if restored_size != record["source_size"]:
                        raise ValueError("El tamaño recuperado no coincide con el manifiesto.")
                    if restored_hash != record["source_sha256"]:
                        raise ValueError("El SHA-256 recuperado no coincide con el manifiesto.")

                    # O_EXCL provides a final no-overwrite guard, including races
                    # after the preflight collision check.
                    descriptor = os.open(
                        output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                    )
                    try:
                        with os.fdopen(descriptor, "wb") as target, temporary.open("rb") as source:
                            shutil.copyfileobj(source, target, length=1024 * 1024)
                            target.flush()
                            os.fsync(target.fileno())
                    except BaseException:
                        try:
                            output.unlink()
                        except OSError:
                            pass
                        raise

                results.append({"path": relative, "status": "restored", "sha256": restored_hash})
                print(f"[OK] {relative}")
            except Exception as error:
                results.append({"path": relative, "status": "error", "error": str(error)})
                print(f"[ERROR] {relative}: {error}")
    finally:
        manager.close()

    restored_count = sum(item["status"] == "restored" for item in results)
    error_count = len(results) - restored_count
    report = {
        "format": "fsresource-tree-restore-batch-v1",
        "source_manifest": str(manifest_path),
        "destination": str(destination),
        "restored": restored_count,
        "errors": error_count,
        "encrypted_files_modified_or_deleted": 0,
        "results": results,
    }
    descriptor = os.open(report_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())

    print("\n--- RESULTADO DE RESTAURACIÓN ---")
    print(f"Restaurados: {restored_count}")
    print(f"Errores:     {error_count}")
    print(f"Informe:     {report_path}")
    print("Los archivos cifrados originales se conservaron.")
    return 1 if error_count else 0


def main() -> int:
    print("fsresource-tree — restauración verificable de un lote")
    print("Los archivos cifrados nunca se modifican ni se eliminan.")
    manifest_input = input(
        f"Manifiesto del lote [{DEFAULT_MANIFEST.expanduser()}]: "
    ).strip()
    manifest_path = Path(manifest_input).expanduser() if manifest_input else DEFAULT_MANIFEST.expanduser()
    manifest_path = manifest_path.absolute()
    if not manifest_path.exists():
        raise FileNotFoundError(f"No existe el manifiesto: {manifest_path}")

    key_input = input(f"Archivo de clave [{DEFAULT_KEY.expanduser()}]: ").strip()
    key_path = Path(key_input).expanduser() if key_input else DEFAULT_KEY.expanduser()

    destination_input = input(
        f"Directorio de restauración [{DEFAULT_DESTINATION.expanduser()}]: "
    ).strip()
    destination = (
        Path(destination_input).expanduser()
        if destination_input
        else DEFAULT_DESTINATION.expanduser()
    )
    return restore_batch(manifest_path, key_path, destination)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (EOFError, KeyboardInterrupt):
        print("\nOperación cancelada.")
        raise SystemExit(130)
    except (OSError, ValueError, RuntimeError, TypeError, json.JSONDecodeError) as error:
        print(f"Error: {error}")
        raise SystemExit(2)
