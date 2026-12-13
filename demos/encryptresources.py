#!/usr/bin/env python3
"""Recursive inventory and explicit single-file encryption demonstration.

The directory is inventoried recursively. Encryption is limited to one regular
file whose exact path the operator enters. The encrypted output is written
outside the selected tree, decrypted to a temporary location for verification,
and accompanied by a JSON manifest. The source file is never replaced or
deleted by this script.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

from fsresourcetree import Directory, FieldPredicate, query_resources, resource_from_path

DEFAULT_TARGET = Path("~/storage/shared/lab/")
DEFAULT_OUTPUT = Path("~/storage/shared/lab-encrypted/")
DEFAULT_KEY = Path("~/.config/fsresource-tree/encryptresources.key")


def ask_path(prompt: str, default: Path) -> Path:
    value = input(f"{prompt} [{default.expanduser()}]: ").strip()
    return Path(value).expanduser() if value else default.expanduser()


def is_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run_inventory(target: Path) -> int:
    """Recursively inventory a directory without changing its contents."""
    root = None
    try:
        if target.is_symlink():
            print(f"Enlace simbólico raíz: {target}")
            target = target.resolve(strict=True)

        root = resource_from_path(target)
        if not isinstance(root, Directory):
            print("Error: la ruta objetivo no es un directorio.", file=sys.stderr)
            return 2

        provider = root.filesystem_provider
        if provider is None:
            print("Error: no se pudo asociar un proveedor de filesystem.", file=sys.stderr)
            return 2

        with provider:
            result = root.scan(
                recursive=True,
                on_error="skip",
                symlink_policy="accept",
            )

        files = query_resources(
            root, FieldPredicate("resource_type", "eq", "file")
        ).matched
        directories = query_resources(
            root, FieldPredicate("resource_type", "eq", "directory")
        ).matched
        links = query_resources(
            root, FieldPredicate("resource_type", "eq", "symbolic_link")
        ).matched

        print("\n--- INVENTARIO RECURSIVO ---")
        print(f"Raíz:                 {target}")
        print(f"Archivos:             {len(files)}")
        print(f"Directorios:          {len(directories)}")
        print(f"Enlaces simbólicos:   {len(links)}")
        print(f"Recursos descubiertos:{result.count:>7}")
        print(f"Entradas examinadas:  {result.examined_count}")
        print(f"Entradas omitidas:    {len(result.skipped)}")
        print(f"Errores:              {len(result.errors)}")
        print(f"Exploración completa: {'sí' if result.completed else 'no'}")
        if not result.completed:
            print("Aviso: inventario parcial; no se habilitará el cifrado.")
            return 1
        return 0
    except (OSError, TypeError, ValueError) as error:
        print(f"Error de inventario: {error}", file=sys.stderr)
        return 2
    finally:
        # The provider context manager closes and may unbind the provider.
        # Only call close_provider when the resource still has one bound.
        if root is not None and root.filesystem_provider is not None:
            root.close_provider()


def load_or_create_key(key_path: Path):
    """Load an existing key or create one with owner-only permissions."""
    from fscryptography import key

    key_path = key_path.expanduser()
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
            raise PermissionError(
                "La clave existente tiene permisos demasiado abiertos. "
                "Restringe sus permisos a 600 antes de continuar."
            )
        return key.decode(key_path.read_text(encoding="ascii").strip())

    secret = key.generate()
    encoded = key.encode(secret)
    descriptor = os.open(
        key_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    with os.fdopen(descriptor, "w", encoding="ascii") as stream:
        stream.write(encoded)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    return secret


def encrypt_selected_file(target: Path) -> int:
    """Encrypt exactly one explicitly selected file to a separate destination."""
    try:
        from fscryptography import Manager
    except ImportError:
        print(
            "No se encontró fscryptography. Instala la dependencia en el "
            "entorno virtual antes de ejecutar el cifrado.",
            file=sys.stderr,
        )
        return 2

    try:
        entered = input("\nRuta exacta del único archivo que deseas cifrar (vacío para salir): ").strip()
        if not entered:
            print("Operación cancelada.")
            return 0

        source = Path(entered).expanduser()
        if not source.is_absolute():
            source = target / source
        source = source.absolute()

        canonical_target = target.resolve(strict=True)
        canonical_source = source.resolve(strict=True)

        if not is_within(canonical_source, canonical_target):
            raise ValueError("El archivo seleccionado debe estar dentro de la carpeta inventariada.")
        if source.is_symlink() or canonical_source.is_symlink():
            raise ValueError("No se aceptan enlaces simbólicos como archivo de entrada.")
        if not canonical_source.is_file():
            raise ValueError("La ruta seleccionada no es un archivo regular.")

        relative = canonical_source.relative_to(canonical_target)
        output_dir = ask_path("Directorio de salida cifrada", DEFAULT_OUTPUT)
        output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        output_dir = output_dir.resolve(strict=True)
        if is_within(output_dir, canonical_target):
            raise ValueError("El destino cifrado debe estar fuera de la carpeta objetivo.")

        key_path = ask_path("Archivo independiente para la clave", DEFAULT_KEY)
        key_path = key_path.absolute()
        if is_within(key_path, canonical_target):
            raise ValueError("El archivo de clave debe estar fuera de la carpeta objetivo.")
        if is_within(key_path, output_dir):
            raise ValueError("La clave debe almacenarse fuera del directorio de archivos cifrados.")

        encrypted = output_dir / (str(relative) + ".enc")
        encrypted.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if encrypted.exists() or encrypted.is_symlink():
            raise FileExistsError(
                f"El destino ya existe; no se sobrescribirá: {encrypted}"
            )

        source_digest_before = sha256_file(canonical_source)
        source_size = canonical_source.stat().st_size
        secret = load_or_create_key(key_path)

        manager = Manager(key=secret)
        try:
            manager.encrypt(str(canonical_source), str(encrypted))
            encrypted_digest = sha256_file(encrypted)

            with tempfile.TemporaryDirectory(prefix="fsresource-tree-verify-") as temp:
                restored = Path(temp) / "restored.bin"
                manager.decrypt(str(encrypted), str(restored))
                restored_digest = sha256_file(restored)
                restored_size = restored.stat().st_size
        finally:
            manager.close()

        source_digest_after = sha256_file(canonical_source)
        if source_digest_before != source_digest_after:
            raise RuntimeError(
                "El archivo de origen cambió durante la operación. "
                "Conserva ambos archivos y revisa el estado manualmente."
            )
        if restored_digest != source_digest_before or restored_size != source_size:
            raise RuntimeError(
                "La verificación de recuperación no coincide. "
                "No se debe retirar ni modificar el original."
            )

        manifest = {
            "format": "fsresource-tree-encryption-manifest-v1",
            "source": str(canonical_source),
            "source_size": source_size,
            "source_sha256": source_digest_before,
            "encrypted_file": str(encrypted),
            "encrypted_size": encrypted.stat().st_size,
            "encrypted_sha256": encrypted_digest,
            "key_file": str(key_path),
            "verification": {
                "authenticated_decryption": True,
                "restored_size": restored_size,
                "restored_sha256": restored_digest,
                "matches_source": True,
            },
            "source_modified_or_deleted": False,
        }
        manifest_path = encrypted.with_name(encrypted.name + ".manifest.json")
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        try:
            manifest_path.chmod(0o600)
        except OSError:
            pass

        print("\n--- CIFRADO Y VERIFICACIÓN COMPLETADOS ---")
        print(f"Original conservado: {canonical_source}")
        print(f"Archivo cifrado:     {encrypted}")
        print(f"Clave independiente: {key_path}")
        print(f"Manifiesto:          {manifest_path}")
        print("Descifrado autenticado y SHA-256 verificado correctamente.")
        print("El original no fue reemplazado ni eliminado.")
        print(
            "La clave es necesaria para recuperar el archivo. "
            "Guarda una copia protegida fuera del dispositivo."
        )
        return 0
    except (OSError, ValueError, RuntimeError, TypeError) as error:
        print(f"Error durante el cifrado: {error}", file=sys.stderr)
        return 1


def main() -> int:
    print("fsresource-tree — inventario y cifrado explícito de un archivo")
    print("El inventario es recursivo; el cifrado nunca se ejecuta en lote.")
    print("El archivo original se conserva y el destino se crea por separado.")

    try:
        target = ask_path("Carpeta que se inventariará", DEFAULT_TARGET)
        if not target.exists() or not target.is_dir():
            print(f"Error: la carpeta no existe o no es válida: {target}", file=sys.stderr)
            return 2

        status = run_inventory(target)
        if status != 0:
            return status

        answer = input(
            "\n¿Deseas cifrar un único archivo que seleccionarás por ruta? [s/N]: "
        ).strip().casefold()
        if answer not in {"s", "si", "sí", "y", "yes"}:
            print("No se ha cifrado ningún archivo.")
            return 0

        return encrypt_selected_file(target)
    except (EOFError, KeyboardInterrupt):
        print("\nOperación cancelada.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
