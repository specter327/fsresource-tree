"""Interfaz de alto nivel para cifrar y descifrar archivos."""

import hashlib
import os
import stat
import tempfile
import time

from .exceptions import InvalidKeyError
from contextlib import contextmanager
from pathlib import Path

from .backend import SecretStreamBackend
from . import key as key_utils


# ============================================================
# BLOQUEO MULTIPLATAFORMA
# ============================================================

if os.name == "nt":
    import msvcrt as _msvcrt
    _fcntl = None
else:
    import fcntl as _fcntl
    _msvcrt = None


_IS_WINDOWS = os.name == "nt"


@contextmanager
def _exclusive_file_lock(lock_path: Path):
    """Adquiere un bloqueo exclusivo entre procesos."""

    flags = os.O_CREAT | os.O_RDWR
    flags |= getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)

    fd = os.open(lock_path, flags, 0o600)
    locked = False

    try:
        info = os.fstat(fd)

        if not stat.S_ISREG(info.st_mode):
            raise ValueError(
                "El archivo de bloqueo no es un archivo normal"
            )

        if info.st_size == 0:
            os.write(fd, b"\0")
            os.fsync(fd)

        if _IS_WINDOWS:
            while True:
                os.lseek(fd, 0, os.SEEK_SET)

                try:
                    _msvcrt.locking(
                        fd,
                        _msvcrt.LK_NBLCK,
                        1,
                    )
                    locked = True
                    break
                except OSError:
                    time.sleep(0.1)
        else:
            _fcntl.flock(fd, _fcntl.LOCK_EX)
            locked = True

        yield

    finally:
        try:
            if locked:
                if _IS_WINDOWS:
                    os.lseek(fd, 0, os.SEEK_SET)
                    _msvcrt.locking(
                        fd,
                        _msvcrt.LK_UNLCK,
                        1,
                    )
                else:
                    _fcntl.flock(fd, _fcntl.LOCK_UN)
        finally:
            os.close(fd)


# ============================================================
# FILE MANAGER
# ============================================================

class FileManager:
    """Gestiona el cifrado y descifrado de archivos."""

    def __init__(self, manager):
        self._manager = manager

    def encrypt(self, path: str | Path) -> Path:
        """Cifra el archivo y sustituye su contenido original."""

        return self._manager._transform_in_place(
            path,
            encrypt=True,
        )

    def decrypt(self, path: str | Path) -> Path:
        """Descifra el archivo y sustituye su contenido original."""

        return self._manager._transform_in_place(
            path,
            encrypt=False,
        )


# ============================================================
# MANAGER
# ============================================================

class Manager:
    """Gestiona las operaciones criptográficas."""

    def __init__(self, key: bytes | str):
        if isinstance(key, str):
            key_bytes = key_utils.decode(key)
        elif isinstance(key, bytes):
            key_bytes = key
        else:
            raise TypeError(
                "La clave debe ser de tipo bytes o str en Base64"
            )

        if len(key_bytes) != 32:
            raise InvalidKeyError(
                "La clave debe tener exactamente 32 bytes"
            )

        self._key = bytearray(key_bytes)
        self.file = FileManager(self)
        self._closed = False

    # ========================================================
    # TRANSFORMACIÓN IN-PLACE
    # ========================================================

    def _transform_in_place(
        self,
        path: str | Path,
        *,
        encrypt: bool,
    ) -> Path:
        """
        Transforma un archivo de forma segura.

        El original solo se sustituye después de completar
        correctamente la transformación.
        """

        self._ensure_open()

        target = Path(path)
        # Termux compatibility: keep lock files in private storage.
        lock_dir = (
            Path.home()
            / ".cache"
            / "crypt-stream"
            / "locks"
        )
        lock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(lock_dir, 0o700)

        # Resolve the parent directory without following the final target.
        lock_identity = target.parent.resolve(strict=True) / target.name
        lock_id = hashlib.sha256(
            os.fsencode(str(lock_identity))
        ).hexdigest()
        lock_path = lock_dir / f"{lock_id}.lock"

        with _exclusive_file_lock(lock_path):

            info = target.lstat()

            if not stat.S_ISREG(info.st_mode):
                raise ValueError(
                    "La ruta debe apuntar a un archivo normal, "
                    "no a un enlace simbólico"
                )

            def _stable_signature(info):
                return (
                    info.st_dev,
                    info.st_ino,
                    info.st_size,
                    info.st_mtime_ns,
                    stat.S_IMODE(info.st_mode),
                )

            def _content_digest(path):
                digest = hashlib.sha256()

                with path.open("rb") as stream:
                    before = os.fstat(stream.fileno())

                    for chunk in iter(
                        lambda: stream.read(1024 * 1024),
                        b"",
                    ):
                        digest.update(chunk)

                    after = os.fstat(stream.fileno())

                if _stable_signature(before) != _stable_signature(after):
                    raise RuntimeError(
                        "El archivo cambió mientras se calculaba "
                        "su hash. Operación cancelada."
                    )

                return digest.digest(), _stable_signature(after)

            original_signature = _stable_signature(info)

            original_digest, digest_signature = _content_digest(target)

            if digest_signature != original_signature:
                raise RuntimeError(
                    "El archivo cambió antes de iniciar la transformación."
                )

            original_mode = stat.S_IMODE(info.st_mode)

            with tempfile.TemporaryDirectory(
                dir=target.parent,
                prefix=f".{target.name}.",
            ) as temp_dir:

                transformed_path = (
                    Path(temp_dir) / "transformed.tmp"
                )

                backend = SecretStreamBackend()
                key = bytes(self._key)

                if encrypt:
                    backend.encrypt_file(
                        target,
                        transformed_path,
                        key,
                    )
                else:
                    backend.decrypt_file(
                        target,
                        transformed_path,
                        key,
                    )

                current_info = target.lstat()

                if not stat.S_ISREG(current_info.st_mode):
                    raise RuntimeError(
                        "El archivo original ha dejado de ser "
                        "un archivo normal"
                    )

                current_signature = _stable_signature(current_info)

                if current_signature != original_signature:
                    raise RuntimeError(
                        "La identidad o los metadatos estructurales "
                        "del archivo original han cambiado durante "
                        "la operación. No se ha sustituido."
                    )

                current_digest, digest_signature = _content_digest(target)

                if digest_signature != original_signature:
                    raise RuntimeError(
                        "El archivo cambió durante la verificación "
                        "de integridad. No se ha sustituido."
                    )

                if current_digest != original_digest:
                    raise RuntimeError(
                        "El contenido original ha cambiado durante "
                        "la transformación. No se ha sustituido."
                    )

                os.chmod(
                    transformed_path,
                    original_mode,
                )

                os.replace(
                    transformed_path,
                    target,
                )

            return target

    # ========================================================
    # CIERRE Y GESTIÓN DE CLAVES
    # ========================================================

    def close(self) -> None:
        """Cierra el gestor e invalida su copia mutable de la clave."""

        if self._closed:
            return

        for i in range(len(self._key)):
            self._key[i] = 0

        self._closed = True

    def _ensure_open(self) -> None:
        """Comprueba que el gestor continúa abierto."""

        if self._closed:
            raise RuntimeError(
                "El gestor criptográfico está cerrado"
            )

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
