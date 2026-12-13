#!/usr/bin/env python3
"""Read-only filesystem inventory plus an isolated fscryptography round-trip.

The selected directory is explored with fsresourcetree. Its files are never
opened, encrypted, renamed, copied, deleted, or otherwise modified.

The optional cryptography demonstration creates its own temporary fixture,
encrypts it to a separate file, decrypts to another separate file, and
compares the generated plaintext. It never uses files from the selected tree.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from fsresourcetree import (
    Directory,
    FieldPredicate,
    query_resources,
    resource_from_path,
)

DEFAULT_TARGET = Path("~/storage/shared/labs/")


def ask_target() -> Path:
    """Prompt for a target directory, defaulting to shared/labs."""
    default = DEFAULT_TARGET.expanduser()
    try:
        entered = input(f"Carpeta que se explorará [{default}]: ").strip()
    except (EOFError, KeyboardInterrupt):
        raise
    return Path(entered).expanduser() if entered else default


def run_inventory(target: Path) -> int:
    """Recursively inventory a directory without changing its contents."""
    try:
        if target.is_symlink():
            print(f"Enlace simbólico detectado: {target}")
            target = target.resolve(strict=True)
            print(f"Destino canónico: {target}")

        root = resource_from_path(target)
        if not isinstance(root, Directory):
            print("Error: la ruta seleccionada no es un directorio.", file=sys.stderr)
            return 2

        provider = root.filesystem_provider
        if provider is None:
            print("Error: no se pudo asociar un proveedor de filesystem.", file=sys.stderr)
            return 2

        try:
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

            print("\n--- INVENTARIO (solo lectura) ---")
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
                print("Aviso: el inventario es parcial; revisa los errores de exploración.")
            print("\nNo se ha modificado ningún elemento de la carpeta objetivo.")
            return 0 if result.completed else 1
        finally:
            root.close_provider()

    except (OSError, TypeError, ValueError) as error:
        print(f"Error al explorar {target}: {error}", file=sys.stderr)
        return 2


def isolated_crypto_demo() -> int:
    """Exercise fscryptography only against a self-created temporary file."""
    try:
        from fscryptography import Manager, key
    except ImportError:
        print(
            "\nDemostración criptográfica omitida: instala fscryptography "
            "en el entorno autorizado para habilitarla."
        )
        return 0

    original = b"fsresource-tree / fscryptography isolated round-trip test\n" * 128
    manager = None

    try:
        with tempfile.TemporaryDirectory(prefix="fsresource-tree-crypto-") as temp:
            workspace = Path(temp)
            source = workspace / "fixture.txt"
            encrypted = workspace / "fixture.txt.enc"
            decrypted = workspace / "fixture.restored.txt"
            source.write_bytes(original)

            secret = key.generate()
            manager = Manager(key=secret)
            manager.encrypt(str(source), str(encrypted))
            manager.decrypt(str(encrypted), str(decrypted))

            restored = decrypted.read_bytes()
            if restored != original:
                print("FALLO: el contenido restaurado no coincide.", file=sys.stderr)
                return 1

            print("\n--- PRUEBA CRIPTOGRÁFICA AISLADA ---")
            print("Fixture temporal creado por el propio script.")
            print(f"Original:   {source.name} ({source.stat().st_size} bytes)")
            print(f"Cifrado:    {encrypted.name} ({encrypted.stat().st_size} bytes)")
            print(f"Descifrado: {decrypted.name} ({decrypted.stat().st_size} bytes)")
            print("Verificación: correcta; los bytes restaurados coinciden.")
            print("Los tres archivos temporales se eliminarán al finalizar.")
            return 0
    except Exception as error:
        print(f"Fallo en la prueba criptográfica aislada: {error}", file=sys.stderr)
        return 1
    finally:
        if manager is not None:
            manager.close()


def main() -> int:
    print("fsresource-tree — inventario y prueba criptográfica aislada")
    print("La carpeta seleccionada se explora en modo de solo lectura.")
    try:
        target = ask_target()
    except (EOFError, KeyboardInterrupt):
        print("\nOperación cancelada.")
        return 130

    if not target.exists():
        print(f"Error: la ruta no existe: {target}", file=sys.stderr)
        return 2
    if not target.is_dir() and not target.is_symlink():
        print(f"Error: la ruta no es un directorio: {target}", file=sys.stderr)
        return 2

    inventory_status = run_inventory(target)
    if inventory_status == 2:
        return inventory_status

    print("\nLa prueba criptográfica, si está disponible, utilizará exclusivamente")
    print("un archivo temporal generado por este script; no tocará la carpeta objetivo.")
    try:
        answer = input("¿Ejecutar la prueba aislada de cifrado/descifrado? [s/N]: ").strip().casefold()
    except (EOFError, KeyboardInterrupt):
        print("\nPrueba criptográfica omitida.")
        return inventory_status

    if answer in {"s", "si", "sí", "y", "yes"}:
        crypto_status = isolated_crypto_demo()
        return crypto_status if crypto_status else inventory_status

    print("Prueba criptográfica omitida.")
    return inventory_status


if __name__ == "__main__":
    raise SystemExit(main())
