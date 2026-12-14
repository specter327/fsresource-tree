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
import getpass
import sys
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


def explore_target(directory: Path) -> typing.Tuple[list[Path], list[Path]]:
    resource = resource_from_path(directory)
    if not isinstance(resource, Directory):
        raise TypeError("el objetivo no es un directorio")

    try:
        resource.scan(
            recursive=True,
            symlink_policy="accept",
            on_error="skip",
            special_entry_policy="skip",
        )

        files = []
        directories = [Path(directory).resolve()]

        stack = [(resource, Path(directory).resolve())]
        while stack:
            current, current_path = stack.pop()
            for child in current.children:
                if isinstance(child, Directory):
                    child_path = current_path / child.name
                    directories.append(child_path)
                    stack.append((child, child_path))
                elif isinstance(child, File):
                    files.append(current_path / child.filename())

        return files, directories
    finally:
        resource.close_provider()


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

    operation = arguments.operation
    if operation is None:
        try:
            operation = request_operation()
        except ValueError as exc:
            parser.error(str(exc))

    print(f"Directorio objetivo: {target}")
    print(f"Operacion: {operation}")

    try:
        files, directories = explore_target(target)
    except (OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))

    print(f"Archivos objetivo: {len(files)}")
    print(f"Directorios objetivo: {len(directories)}")

    print("="*10)
    print("Archivos:")
    for file in files:
        print(file)

    print("="*10)
    print("Directorios:")
    for directory in directories:
        print(directory)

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
    else:
        resources = [
            file for file in files
            if file.name.endswith(ENCRYPTED_EXTENSION)
        ]
        destinations = [
            file.with_name(file.name[:-len(ENCRYPTED_EXTENSION)])
            for file in resources
        ]

    print(f"Archivos seleccionados: {len(resources)}")
    if not resources:
        print("No hay archivos para procesar.")
        return 0

    for destination in destinations:
        if os.path.lexists(destination):
            parser.error(f"el destino ya existe: {destination}")

    try:
        secret_key = resolve_key(operation, arguments.key)
        if operation == "encrypt" and arguments.key is None:
            encoded_key = crypt_stream.key.encode(secret_key)
            key_path = store_generated_key(encoded_key)
            print(f"Clave generada y almacenada en: {key_path}")
            print("Conserva este archivo; es necesario para recuperar los recursos.")
    except (OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))

    manager = crypt_stream.Manager(key=secret_key)
    errors = []

    try:
        for file, destiny_file in zip(resources, destinations):
            try:
                if operation == "encrypt":
                    print("Encriptando:", file)
                    manager.file.encrypt(file)
                else:
                    print("Desencriptando:", file)
                    manager.file.decrypt(file)

                os.rename(file, destiny_file)
                print("Nuevo archivo:", destiny_file)
            except Exception as exc:
                errors.append((file, exc))
                print(f"Error procesando {file}: {exc}", file=sys.stderr)
    finally:
        manager.close()

    print(f"Archivos procesados: {len(resources) - len(errors)}")
    print(f"Errores: {len(errors)}")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
