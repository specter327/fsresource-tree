"""Interfaz de alto nivel para cifrar y descifrar archivos."""

import errno
import hashlib
import os
import shutil
import stat
import tempfile
import time

from contextlib import contextmanager
from pathlib import Path

from .exceptions import (
    CleanupError,
    InvalidKeyError,
    LockError,
    OperationError,
    ReplaceError,
    SourceAccessError,
    TemporaryResourceError,
    TransformationIOError,
    VerificationError,
)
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


def _attach_cleanup_error(primary_error, cleanup_error) -> None:
    if isinstance(primary_error, OperationError):
        if primary_error.cleanup_error is None:
            primary_error.cleanup_error = cleanup_error
        if hasattr(primary_error, "add_note"):
            primary_error.add_note(
                f"También falló la limpieza: {cleanup_error!r}"
            )
        return

    try:
        primary_error.cleanup_error = cleanup_error
    except (AttributeError, TypeError):
        pass

    if hasattr(primary_error, "add_note"):
        primary_error.add_note(
            f"También falló la limpieza: {cleanup_error!r}"
        )


@contextmanager
def _exclusive_file_lock(
    lock_path: Path,
    *,
    target: Path,
    operation: str,
    partial_effects: list[str] | None = None,
):
    """Adquiere un bloqueo exclusivo entre procesos."""

    flags = os.O_CREAT | os.O_RDWR
    flags |= getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)

    fd = None
    locked = False
    primary_error = None

    try:
        try:
            fd = os.open(lock_path, flags, 0o600)
        except OSError as exc:
            raise LockError(
                f"No se pudo abrir el archivo de bloqueo {lock_path}: {exc}",
                operation=operation,
                stage="open_lock_file",
                path=lock_path,
                source=target,
                errno=exc.errno,
            ) from exc

        try:
            info = os.fstat(fd)
        except OSError as exc:
            raise LockError(
                f"No se pudo inspeccionar el archivo de bloqueo: {exc}",
                operation=operation,
                stage="inspect_lock_file",
                path=lock_path,
                source=target,
                errno=exc.errno,
            ) from exc

        if not stat.S_ISREG(info.st_mode):
            raise LockError(
                "El archivo de bloqueo no es un archivo normal.",
                operation=operation,
                stage="inspect_lock_file",
                path=lock_path,
                source=target,
            )

        if info.st_size == 0:
            try:
                written = os.write(fd, b"\0")
                if written != 1:
                    raise OSError(
                        errno.EIO,
                        "No se pudo inicializar el archivo de bloqueo",
                    )
                os.fsync(fd)
            except OSError as exc:
                raise LockError(
                    f"No se pudo inicializar el archivo de bloqueo: {exc}",
                    operation=operation,
                    stage="initialize_lock_file",
                    path=lock_path,
                    source=target,
                    errno=exc.errno,
                ) from exc

        if _IS_WINDOWS:
            contention_errors = {
                getattr(errno, name)
                for name in ("EACCES", "EAGAIN", "EDEADLK")
                if hasattr(errno, name)
            }

            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError as exc:
                    if exc.errno not in contention_errors:
                        raise LockError(
                            f"Falló la adquisición del bloqueo: {exc}",
                            operation=operation,
                            stage="acquire_lock",
                            path=lock_path,
                            source=target,
                            errno=exc.errno,
                        ) from exc
                    time.sleep(0.1)
        else:
            try:
                _fcntl.flock(fd, _fcntl.LOCK_EX)
                locked = True
            except OSError as exc:
                raise LockError(
                    f"Falló la adquisición del bloqueo: {exc}",
                    operation=operation,
                    stage="acquire_lock",
                    path=lock_path,
                    source=target,
                    errno=exc.errno,
                ) from exc

        try:
            yield
        except BaseException as exc:
            primary_error = exc
            raise

    except BaseException as exc:
        if primary_error is None:
            primary_error = exc
        raise

    finally:
        cleanup_errors = []

        if fd is not None and locked:
            try:
                if _IS_WINDOWS:
                    os.lseek(fd, 0, os.SEEK_SET)
                    _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
                else:
                    _fcntl.flock(fd, _fcntl.LOCK_UN)
            except OSError as exc:
                cleanup_errors.append(("release_lock", exc))

        if fd is not None:
            try:
                os.close(fd)
            except OSError as exc:
                cleanup_errors.append(("close_lock_file", exc))

        if cleanup_errors:
            stage, cleanup_error = cleanup_errors[0]

            if primary_error is not None:
                _attach_cleanup_error(primary_error, cleanup_error)
                if hasattr(primary_error, "add_note"):
                    for extra_stage, extra_error in cleanup_errors[1:]:
                        primary_error.add_note(
                            f"También falló {extra_stage}: {extra_error!r}"
                        )
            else:
                raise LockError(
                    f"Falló la limpieza del bloqueo ({stage}): {cleanup_error}",
                    operation=operation,
                    stage=stage,
                    path=lock_path,
                    source=target,
                    errno=cleanup_error.errno,
                    cleanup_error=cleanup_error,
                    partial_effects=tuple(partial_effects or ()),
                ) from cleanup_error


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

    def __init__(
        self,
        key: bytes | str,
        *,
        backend_factory=None,
    ):
        if isinstance(key, str):
            try:
                key_bytes = key_utils.decode(key)
            except ValueError as exc:
                raise InvalidKeyError(str(exc)) from exc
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

        if backend_factory is not None and not callable(backend_factory):
            raise TypeError("backend_factory debe ser invocable")

        self._key = bytearray(key_bytes)
        self._backend_factory = backend_factory
        self._backend_name = "custom" if backend_factory is not None else None
        self.file = FileManager(self)
        self._closed = False

    @property
    def backend_name(self) -> str | None:
        """Nombre del backend seleccionado; None antes de la primera operación."""

        return self._backend_name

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

        operation = "encrypt" if encrypt else "decrypt"
        target = Path(path)

        lock_dir = (
            Path.home()
            / ".cache"
            / "crypt-stream"
            / "locks"
        )

        try:
            lock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(lock_dir, 0o700)
        except OSError as exc:
            raise TemporaryResourceError(
                f"No se pudo preparar el directorio privado de bloqueos: {exc}",
                operation=operation,
                stage="prepare_lock_directory",
                path=lock_dir,
                source=target,
                errno=exc.errno,
            ) from exc

        try:
            lock_identity = target.parent.resolve(strict=True) / target.name
        except OSError as exc:
            raise SourceAccessError(
                f"No se pudo resolver el directorio del recurso: {exc}",
                operation=operation,
                stage="resolve_source_parent",
                path=target,
                source=target,
                errno=exc.errno,
            ) from exc

        lock_id = hashlib.sha256(
            os.fsencode(str(lock_identity))
        ).hexdigest()
        lock_path = lock_dir / f"{lock_id}.lock"

        operation_effects = []

        with _exclusive_file_lock(
            lock_path,
            target=target,
            operation=operation,
            partial_effects=operation_effects,
        ):
            try:
                info = target.lstat()
            except OSError as exc:
                raise SourceAccessError(
                    f"No se pudo inspeccionar el recurso de origen: {exc}",
                    operation=operation,
                    stage="inspect_source",
                    path=target,
                    source=target,
                    errno=exc.errno,
                ) from exc

            if not stat.S_ISREG(info.st_mode):
                raise ValueError(
                    "La ruta debe apuntar a un archivo normal, "
                    "no a un enlace simbólico"
                )

            def _stable_signature(file_info):
                return (
                    file_info.st_dev,
                    file_info.st_ino,
                    file_info.st_size,
                    file_info.st_mtime_ns,
                    stat.S_IMODE(file_info.st_mode),
                )

            def _content_digest(resource_path, stage):
                digest = hashlib.sha256()

                try:
                    with resource_path.open("rb") as stream:
                        before = os.fstat(stream.fileno())

                        for chunk in iter(
                            lambda: stream.read(1024 * 1024),
                            b"",
                        ):
                            digest.update(chunk)

                        after = os.fstat(stream.fileno())
                except OSError as exc:
                    raise SourceAccessError(
                        f"No se pudo leer el recurso para verificarlo: {exc}",
                        operation=operation,
                        stage=stage,
                        path=resource_path,
                        source=target,
                        errno=exc.errno,
                    ) from exc

                before_signature = _stable_signature(before)
                after_signature = _stable_signature(after)

                if before_signature != after_signature:
                    raise VerificationError(
                        "El archivo cambió mientras se calculaba su hash.",
                        operation=operation,
                        stage="verify_content_stability",
                        path=resource_path,
                        source=target,
                    )

                return digest.digest(), after_signature

            original_signature = _stable_signature(info)

            original_digest, digest_signature = _content_digest(
                target,
                "hash_original_before",
            )

            if digest_signature != original_signature:
                raise VerificationError(
                    "El archivo cambió antes de iniciar la transformación.",
                    operation=operation,
                    stage="verify_original_before",
                    path=target,
                    source=target,
                )

            original_mode = stat.S_IMODE(info.st_mode)
            temp_dir = None
            primary_error = None
            original_replaced = False

            try:
                try:
                    temp_dir = Path(
                        tempfile.mkdtemp(
                            dir=target.parent,
                            prefix=f".{target.name}.",
                        )
                    )
                except OSError as exc:
                    raise TemporaryResourceError(
                        f"No se pudo crear el directorio temporal: {exc}",
                        operation=operation,
                        stage="create_transformation_directory",
                        path=target.parent,
                        source=target,
                        errno=exc.errno,
                    ) from exc

                transformed_path = temp_dir / "transformed.tmp"
                if self._backend_factory is None:
                    from .backends.selector import select_backend

                    backend_factory, backend_name = select_backend()
                    self._backend_name = backend_name
                else:
                    backend_factory = self._backend_factory
                    self._backend_name = "custom"

                backend = backend_factory()
                secret = bytes(self._key)

                if encrypt:
                    backend.encrypt_file(
                        target,
                        transformed_path,
                        secret,
                    )
                else:
                    backend.decrypt_file(
                        target,
                        transformed_path,
                        secret,
                    )

                try:
                    current_info = target.lstat()
                except OSError as exc:
                    raise SourceAccessError(
                        f"No se pudo volver a inspeccionar el original: {exc}",
                        operation=operation,
                        stage="inspect_source_after_transform",
                        path=target,
                        source=target,
                        errno=exc.errno,
                        partial_effects=("transformed_temporary_created",),
                    ) from exc

                if not stat.S_ISREG(current_info.st_mode):
                    raise VerificationError(
                        "El archivo original ha dejado de ser un archivo normal.",
                        operation=operation,
                        stage="verify_original_type",
                        path=target,
                        source=target,
                        partial_effects=("transformed_temporary_created",),
                    )

                current_signature = _stable_signature(current_info)

                if current_signature != original_signature:
                    raise VerificationError(
                        "La identidad o los metadatos estructurales del "
                        "archivo original cambiaron durante la operación.",
                        operation=operation,
                        stage="verify_original_identity",
                        path=target,
                        source=target,
                        partial_effects=("transformed_temporary_created",),
                    )

                current_digest, digest_signature = _content_digest(
                    target,
                    "hash_original_after",
                )

                if digest_signature != original_signature:
                    raise VerificationError(
                        "El archivo cambió durante la verificación de integridad.",
                        operation=operation,
                        stage="verify_original_stability",
                        path=target,
                        source=target,
                        partial_effects=("transformed_temporary_created",),
                    )

                if current_digest != original_digest:
                    raise VerificationError(
                        "El contenido original cambió durante la transformación.",
                        operation=operation,
                        stage="verify_original_content",
                        path=target,
                        source=target,
                        partial_effects=("transformed_temporary_created",),
                    )

                try:
                    os.chmod(transformed_path, original_mode)
                except OSError as exc:
                    raise TransformationIOError(
                        f"No se pudieron preservar los permisos originales: {exc}",
                        operation=operation,
                        stage="set_transformed_permissions",
                        path=transformed_path,
                        source=target,
                        errno=exc.errno,
                        partial_effects=("transformed_temporary_created",),
                    ) from exc

                try:
                    os.replace(transformed_path, target)
                    original_replaced = True
                    operation_effects.append("original_replaced")
                except OSError as exc:
                    raise ReplaceError(
                        f"No se pudo sustituir el archivo original: {exc}",
                        operation=operation,
                        stage="replace_original",
                        path=target,
                        source=target,
                        destination=target,
                        errno=exc.errno,
                        partial_effects=("transformed_temporary_created",),
                    ) from exc

            except BaseException as exc:
                primary_error = exc
                raise

            finally:
                if temp_dir is not None:
                    try:
                        shutil.rmtree(temp_dir)
                    except OSError as cleanup_exc:
                        if primary_error is not None:
                            _attach_cleanup_error(primary_error, cleanup_exc)
                        else:
                            raise CleanupError(
                                "La transformación terminó, pero no se pudo "
                                "eliminar el directorio temporal.",
                                operation=operation,
                                stage="cleanup_transformation_directory",
                                path=temp_dir,
                                source=target,
                                destination=target if original_replaced else None,
                                errno=cleanup_exc.errno,
                                cleanup_error=cleanup_exc,
                                partial_effects=("original_replaced",)
                                if original_replaced
                                else ("transformed_temporary_remaining",),
                            ) from cleanup_exc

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
