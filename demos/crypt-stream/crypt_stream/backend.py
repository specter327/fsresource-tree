"""Backend de cifrado streaming usando XChaCha20-Poly1305 SecretStream."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
import ctypes
import errno

from nacl.exceptions import RuntimeError as NaClRuntimeError

from .exceptions import (
    AuthenticationError,
    DestinationExistsError,
    InvalidFileError,
    InvalidKeyError,
)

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




def _publish_no_overwrite(temp_path: Path, output: Path) -> None:
    """Publica un temporal sin reemplazar un destino existente."""

    if hasattr(os, "link"):
        try:
            os.link(temp_path, output)
            return
        except FileExistsError as exc:
            raise DestinationExistsError(
                f"El archivo de destino ya existe: {output}"
            ) from exc

    # Alternativa para plataformas donde Python no expone os.link.
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        renameat2 = libc.renameat2
    except (OSError, AttributeError) as exc:
        raise NotImplementedError(
            "No existe una operación atómica disponible "
            "para publicar el archivo sin sobrescribir."
        ) from exc

    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int

    AT_FDCWD = -100
    RENAME_NOREPLACE = 1

    result = renameat2(
        AT_FDCWD,
        os.fsencode(temp_path),
        AT_FDCWD,
        os.fsencode(output),
        RENAME_NOREPLACE,
    )

    if result == 0:
        return

    error = ctypes.get_errno()

    if error == errno.EEXIST:
        raise DestinationExistsError(
            f"El archivo de destino ya existe: {output}"
        )

    raise OSError(
        error,
        os.strerror(error),
        str(temp_path),
        str(output),
    )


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

    # ─── Inicialización ─────────────────────────────

    def init_encrypt(self, key: bytes) -> bytes:
        if not isinstance(key, bytes) or len(key) != self.KEY_SIZE:
            raise InvalidKeyError(
                f"La clave debe tener exactamente {self.KEY_SIZE} bytes"
    )
        state = crypto_secretstream_xchacha20poly1305_state()
        header = crypto_secretstream_xchacha20poly1305_init_push(
            state, key
        )

        self._stream = state
        self._finalized = False

        return header

    def init_decrypt(self, key: bytes, header: bytes) -> None:
        if len(header) != self.HEADER_SIZE:
            raise InvalidFileError("Tamaño de cabecera incorrecto")

        state = crypto_secretstream_xchacha20poly1305_state()

        crypto_secretstream_xchacha20poly1305_init_pull(
            state, header, key
        )

        self._stream = state
        self._finalized = False

    # ─── Cifrado de segmentos ───────────────────────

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

    # ─── Descifrado de segmentos ────────────────────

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
         )  from exc

        is_final = (
            tag == crypto_secretstream_xchacha20poly1305_TAG_FINAL
        )

        if is_final:
            self._finalized = True

        return plaintext, is_final

    # ─── Cifrado de archivos ────────────────────────

    def encrypt_file(
        self,
        input_path: str | Path,
        output_path: str | Path,
        key: bytes,
    ) -> None:

        source = Path(input_path)
        output = Path(output_path)

        if source.resolve() == output.resolve():
            raise ValueError("El origen y el destino deben ser distintos")

        temp_path = None

        try:
            with source.open("rb") as src:

                fd, temp_name = tempfile.mkstemp(
                    dir=output.parent,
                    prefix=f".{output.name}.",
                    suffix=".tmp",
                )

                temp_path = Path(temp_name)

                with os.fdopen(fd, "wb") as dst:

                    header = self.init_encrypt(key)

                    dst.write(self.FILE_PREFIX)
                    dst.write(header)

                    current = src.read(self.CHUNK_SIZE)

                    if not current:
                        dst.write(
                            self.encrypt_segment(
                                b"",
                                ad=self.FILE_PREFIX,
                                final=True,
                            )
                        )

                    else:
                        while True:
                            next_chunk = src.read(self.CHUNK_SIZE)
                            is_final = not next_chunk

                            ciphertext = self.encrypt_segment(
                                current,
                                ad=self.FILE_PREFIX,
                                final=is_final,
                            )

                            dst.write(ciphertext)

                            if is_final:
                                break

                            current = next_chunk

            _publish_no_overwrite(temp_path, output)

        finally:
            self.close()

            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    # ─── Descifrado de archivos ─────────────────────

    def decrypt_file(
        self,
        input_path: str | Path,
        output_path: str | Path,
        key: bytes,
    ) -> None:

        source = Path(input_path)
        output = Path(output_path)

        if source.resolve() == output.resolve():
            raise ValueError("El origen y el destino deben ser distintos")

        temp_path = None

        try:
            with source.open("rb") as src:

                prefix = src.read(self.FILE_PREFIX_SIZE)

                if len(prefix) != self.FILE_PREFIX_SIZE:
                    raise InvalidFileError("Archivo cifrado incompleto")

                if prefix[:len(self.MAGIC)] != self.MAGIC:
                    raise InvalidFileError("Formato de archivo no reconocido")

                if prefix[len(self.MAGIC):] != bytes([self.VERSION]):
                    raise InvalidFileError("Versión de archivo no compatible")

                header = src.read(self.HEADER_SIZE)

                if len(header) != self.HEADER_SIZE:
                    raise InvalidFileError("Archivo cifrado sin cabecera válida")

                self.init_decrypt(key, header)

                fd, temp_name = tempfile.mkstemp(
                    dir=output.parent,
                    prefix=f".{output.name}.",
                    suffix=".tmp",
                )

                temp_path = Path(temp_name)

                with os.fdopen(fd, "wb") as dst:

                    max_ciphertext_size = (
                        self.CHUNK_SIZE + self.TAG_SIZE
                    )

                    while True:
                        ciphertext = src.read(max_ciphertext_size)

                        if not ciphertext:
                            raise InvalidFileError(
                                "El archivo no contiene TAG_FINAL"
                            )

                        plaintext, is_final = self.decrypt_segment(
                            ciphertext,
                            ad=self.FILE_PREFIX,
                        )

                        dst.write(plaintext)

                        if is_final:
                            if src.read(1):
                                raise InvalidFileError(
                                    "Hay datos después de TAG_FINAL"
                                )

                            break

            _publish_no_overwrite(temp_path, output)

        finally:
            self.close()

            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    # ─── Limpieza ──────────────────────────────────

    def close(self) -> None:
        self._stream = None
        self._finalized = False

    def __enter__(self) -> "SecretStreamBackend":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
