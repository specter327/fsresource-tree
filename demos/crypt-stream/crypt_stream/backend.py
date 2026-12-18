"""Backend de cifrado streaming usando XChaCha20-Poly1305 SecretStream."""

from __future__ import annotations

import ctypes
import errno
import os
import tempfile
from pathlib import Path

from nacl.exceptions import RuntimeError as NaClRuntimeError
from nacl.bindings import (
    crypto_secretstream_xchacha20poly1305_ABYTES,
    crypto_secretstream_xchacha20poly1305_HEADERBYTES,
    crypto_secretstream_xchacha20poly1305_KEYBYTES,
    crypto_secretstream_xchacha20poly1305_TAG_FINAL,
    crypto_secretstream_xchacha20poly1305_TAG_MESSAGE,
    crypto_secretstream_xchacha20poly1305_init_push,
    crypto_secretstream_xchacha20poly1305_push,
    crypto_secretstream_xchacha20poly1305_init_pull,
    crypto_secretstream_xchacha20poly1305_pull,
    crypto_secretstream_xchacha20poly1305_state,
)

from .exceptions import (
    AuthenticationError,
    CleanupError,
    DestinationExistsError,
    InvalidFileError,
    InvalidKeyError,
    OperationError,
    PublishError,
    SourceAccessError,
    TemporaryResourceError,
    TransformationIOError,
    TruncatedFileError,
    UnsupportedFileVersionError,
    UnsupportedOperationError,
)


def _publish_no_overwrite(
    temp_path: Path,
    output: Path,
    *,
    operation: str,
    source: Path,
) -> None:
    """Publica un temporal sin reemplazar un destino existente."""

    if hasattr(os, "link"):
        try:
            os.link(temp_path, output)
            return
        except FileExistsError as exc:
            raise DestinationExistsError(
                f"El archivo de destino ya existe: {output}",
                operation=operation,
                stage="publish_destination",
                source=source,
                destination=output,
                errno=exc.errno,
                partial_effects=("temporary_output_created",),
            ) from exc
        except OSError as exc:
            raise PublishError(
                f"No se pudo publicar el resultado en {output}: {exc}",
                operation=operation,
                stage="publish_destination",
                source=source,
                destination=output,
                errno=exc.errno,
                partial_effects=("temporary_output_created",),
            ) from exc

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        renameat2 = libc.renameat2
    except (OSError, AttributeError) as exc:
        raise UnsupportedOperationError(
            "No existe una operación atómica disponible para publicar "
            "el archivo sin sobrescribir.",
            operation=operation,
            stage="resolve_publish_primitive",
            source=source,
            destination=output,
        ) from exc

    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int

    at_fdcwd = -100
    rename_noreplace = 1

    result = renameat2(
        at_fdcwd,
        os.fsencode(temp_path),
        at_fdcwd,
        os.fsencode(output),
        rename_noreplace,
    )

    if result == 0:
        return

    error_number = ctypes.get_errno()

    if error_number == errno.EEXIST:
        raise DestinationExistsError(
            f"El archivo de destino ya existe: {output}",
            operation=operation,
            stage="publish_destination",
            source=source,
            destination=output,
            errno=error_number,
            partial_effects=("temporary_output_created",),
        )

    unsupported_errors = {
        getattr(errno, name)
        for name in ("ENOSYS", "EINVAL", "EOPNOTSUPP", "ENOTSUP")
        if hasattr(errno, name)
    }
    if error_number in unsupported_errors:
        raise UnsupportedOperationError(
            "El sistema de archivos o el kernel no soporta la publicación "
            "atómica sin sobrescritura requerida.",
            operation=operation,
            stage="publish_destination",
            source=source,
            destination=output,
            errno=error_number,
            partial_effects=("temporary_output_created",),
        )

    cause = OSError(
        error_number,
        os.strerror(error_number),
        str(temp_path),
        str(output),
    )
    raise PublishError(
        f"No se pudo publicar el resultado en {output}: {cause}",
        operation=operation,
        stage="publish_destination",
        source=source,
        destination=output,
        errno=error_number,
        partial_effects=("temporary_output_created",),
    ) from cause


class SecretStreamBackend:
    ALGORITHM = "XChaCha20-Poly1305-SecretStream"
    KEY_SIZE = crypto_secretstream_xchacha20poly1305_KEYBYTES
    HEADER_SIZE = crypto_secretstream_xchacha20poly1305_HEADERBYTES
    TAG_SIZE = crypto_secretstream_xchacha20poly1305_ABYTES

    CHUNK_SIZE = 64 * 1024

    MAGIC = b"FSCR"
    VERSION = 1

    FILE_PREFIX = MAGIC + bytes([VERSION])
    FILE_PREFIX_SIZE = len(FILE_PREFIX)

    def __init__(self) -> None:
        self._stream = None
        self._finalized = False

    def init_encrypt(self, key: bytes) -> bytes:
        if not isinstance(key, bytes) or len(key) != self.KEY_SIZE:
            raise InvalidKeyError(
                f"La clave debe tener exactamente {self.KEY_SIZE} bytes"
            )

        state = crypto_secretstream_xchacha20poly1305_state()
        header = crypto_secretstream_xchacha20poly1305_init_push(state, key)

        self._stream = state
        self._finalized = False

        return header

    def init_decrypt(self, key: bytes, header: bytes) -> None:
        if not isinstance(key, bytes) or len(key) != self.KEY_SIZE:
            raise InvalidKeyError(
                f"La clave debe tener exactamente {self.KEY_SIZE} bytes"
            )
        if len(header) != self.HEADER_SIZE:
            raise InvalidFileError("Tamaño de cabecera incorrecto")

        state = crypto_secretstream_xchacha20poly1305_state()
        crypto_secretstream_xchacha20poly1305_init_pull(state, header, key)

        self._stream = state
        self._finalized = False

    def encrypt_segment(
        self,
        plaintext: bytes,
        ad: bytes = b"",
        *,
        final: bool = False,
    ) -> bytes:
        if self._stream is None:
            raise RuntimeError("Backend no inicializado")
        if self._finalized:
            raise RuntimeError("El stream ya ha finalizado")

        tag = (
            crypto_secretstream_xchacha20poly1305_TAG_FINAL
            if final
            else crypto_secretstream_xchacha20poly1305_TAG_MESSAGE
        )
        ciphertext = crypto_secretstream_xchacha20poly1305_push(
            self._stream,
            plaintext,
            ad=ad,
            tag=tag,
        )

        if final:
            self._finalized = True

        return ciphertext

    def decrypt_segment(
        self,
        ciphertext: bytes,
        ad: bytes = b"",
    ) -> tuple[bytes, bool]:
        if self._stream is None:
            raise RuntimeError("Backend no inicializado")
        if self._finalized:
            raise RuntimeError("El stream ya ha finalizado")

        try:
            plaintext, tag = crypto_secretstream_xchacha20poly1305_pull(
                self._stream,
                ciphertext,
                ad=ad,
            )
        except NaClRuntimeError as exc:
            raise AuthenticationError(
                "Ha fallado la autenticación del segmento cifrado"
            ) from exc

        is_final = tag == crypto_secretstream_xchacha20poly1305_TAG_FINAL
        if is_final:
            self._finalized = True

        return plaintext, is_final

    @staticmethod
    def _finish_operation(
        backend: "SecretStreamBackend",
        temp_path: Path | None,
        *,
        operation: str,
        source: Path,
        destination: Path,
        primary_error: BaseException | None,
        destination_published: bool,
    ) -> None:
        cleanup_errors: list[Exception] = []

        try:
            backend.close()
        except Exception as exc:
            cleanup_errors.append(exc)

        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except Exception as exc:
                cleanup_errors.append(exc)

        if not cleanup_errors:
            return

        cleanup_error = cleanup_errors[0]
        if isinstance(primary_error, OperationError):
            if primary_error.cleanup_error is None:
                primary_error.cleanup_error = cleanup_error
            if len(cleanup_errors) > 1:
                primary_error.cleanup_errors = tuple(cleanup_errors)
            if hasattr(primary_error, "add_note"):
                for additional_error in cleanup_errors[1:]:
                    primary_error.add_note(
                        f"También falló la limpieza: {additional_error!r}"
                    )
            return

        if primary_error is not None:
            try:
                primary_error.cleanup_error = cleanup_error
                if len(cleanup_errors) > 1:
                    primary_error.cleanup_errors = tuple(cleanup_errors)
            except (AttributeError, TypeError):
                pass
            if hasattr(primary_error, "add_note"):
                for cleanup_exc in cleanup_errors:
                    primary_error.add_note(
                        f"También falló la limpieza: {cleanup_exc!r}"
                    )
            return

        raise CleanupError(
            f"La operación {operation} terminó, pero falló la limpieza.",
            operation=operation,
            stage="cleanup",
            source=source,
            destination=destination,
            cleanup_error=cleanup_error,
            partial_effects=(
                ("destination_published",) if destination_published else ()
            ) + (
                ("temporary_output_remaining",)
                if temp_path is not None and temp_path.exists()
                else ()
            ),
        ) from cleanup_error

    def _transform_file(
        self,
        input_path: str | Path,
        output_path: str | Path,
        key: bytes,
        *,
        encrypt: bool,
    ) -> None:
        operation = "encrypt" if encrypt else "decrypt"
        source = Path(input_path)
        output = Path(output_path)
        temp_path: Path | None = None
        primary_error: BaseException | None = None
        destination_published = False
        stage = "validate_paths"

        try:
            if source.resolve() == output.resolve():
                raise ValueError("El origen y el destino deben ser distintos")

            stage = "open_source"
            with source.open("rb") as src:
                if encrypt:
                    stage = "create_temporary"
                else:
                    stage = "read_file_prefix"
                    prefix = src.read(self.FILE_PREFIX_SIZE)

                    if len(prefix) != self.FILE_PREFIX_SIZE:
                        raise TruncatedFileError(
                            "El archivo cifrado está incompleto: falta el prefijo."
                        )
                    if prefix[:len(self.MAGIC)] != self.MAGIC:
                        raise InvalidFileError(
                            "Formato de archivo no reconocido"
                        )
                    if prefix[len(self.MAGIC):] != bytes([self.VERSION]):
                        raise UnsupportedFileVersionError(
                            "Versión de archivo no compatible"
                        )

                    stage = "read_header"
                    header = src.read(self.HEADER_SIZE)
                    if len(header) != self.HEADER_SIZE:
                        raise TruncatedFileError(
                            "El archivo cifrado no contiene una cabecera completa."
                        )

                    self.init_decrypt(key, header)

                stage = "create_temporary"
                fd, temp_name = tempfile.mkstemp(
                    dir=output.parent,
                    prefix=f".{output.name}.",
                    suffix=".tmp",
                )
                temp_path = Path(temp_name)

                stage = "open_temporary"
                with os.fdopen(fd, "wb") as dst:
                    if encrypt:
                        stage = "initialize_encryption"
                        header = self.init_encrypt(key)

                        stage = "write_prefix"
                        dst.write(self.FILE_PREFIX)
                        stage = "write_header"
                        dst.write(header)

                        stage = "read_source"
                        current = src.read(self.CHUNK_SIZE)

                        if not current:
                            stage = "write_final_segment"
                            dst.write(
                                self.encrypt_segment(
                                    b"",
                                    ad=self.FILE_PREFIX,
                                    final=True,
                                )
                            )
                        else:
                            while True:
                                stage = "read_source"
                                next_chunk = src.read(self.CHUNK_SIZE)
                                is_final = not next_chunk

                                stage = "encrypt_segment"
                                ciphertext = self.encrypt_segment(
                                    current,
                                    ad=self.FILE_PREFIX,
                                    final=is_final,
                                )

                                stage = "write_segment"
                                dst.write(ciphertext)

                                if is_final:
                                    break
                                current = next_chunk
                    else:
                        max_ciphertext_size = self.CHUNK_SIZE + self.TAG_SIZE

                        while True:
                            stage = "read_encrypted_segment"
                            ciphertext = src.read(max_ciphertext_size)
                            if not ciphertext:
                                raise TruncatedFileError(
                                    "El archivo no contiene TAG_FINAL."
                                )

                            stage = "authenticate_segment"
                            plaintext, is_final = self.decrypt_segment(
                                ciphertext,
                                ad=self.FILE_PREFIX,
                            )

                            stage = "write_plaintext"
                            dst.write(plaintext)

                            if is_final:
                                stage = "verify_end_of_file"
                                if src.read(1):
                                    raise InvalidFileError(
                                        "Hay datos después de TAG_FINAL"
                                    )
                                break

            stage = "publish_destination"
            _publish_no_overwrite(
                temp_path,
                output,
                operation=operation,
                source=source,
            )
            destination_published = True

        except OperationError as exc:
            if exc.operation is None:
                exc.operation = operation
            if exc.stage is None:
                exc.stage = stage
            if exc.path is None and stage in {"open_source", "read_file_prefix", "read_header", "read_encrypted_segment", "authenticate_segment"}:
                exc.path = source
            if exc.source is None:
                exc.source = source
            if exc.destination is None:
                exc.destination = output
            primary_error = exc
            raise
        except OSError as exc:
            if stage == "open_source":
                error_type = SourceAccessError
            elif stage in {"create_temporary", "open_temporary"}:
                error_type = TemporaryResourceError
            else:
                error_type = TransformationIOError

            primary_error = error_type(
                f"Falló {stage} durante {operation} de {source}: {exc}",
                operation=operation,
                stage=stage,
                path=source if stage == "open_source" else temp_path,
                source=source,
                destination=output,
                errno=exc.errno,
                partial_effects=("temporary_output_created",)
                if temp_path is not None
                else (),
            )
            raise primary_error from exc
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            self._finish_operation(
                self,
                temp_path,
                operation=operation,
                source=source,
                destination=output,
                primary_error=primary_error,
                destination_published=destination_published,
            )

    def encrypt_file(
        self,
        input_path: str | Path,
        output_path: str | Path,
        key: bytes,
    ) -> None:
        self._transform_file(
            input_path,
            output_path,
            key,
            encrypt=True,
        )

    def decrypt_file(
        self,
        input_path: str | Path,
        output_path: str | Path,
        key: bytes,
    ) -> None:
        self._transform_file(
            input_path,
            output_path,
            key,
            encrypt=False,
        )

    def close(self) -> None:
        self._stream = None
        self._finalized = False

    def __enter__(self) -> "SecretStreamBackend":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
