"""Excepciones públicas de crypt_stream."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable


class CryptStreamError(Exception):
    """Excepción base de la biblioteca."""


class InvalidKeyError(CryptStreamError, ValueError):
    """La clave criptográfica no es válida."""


class InvalidFileError(CryptStreamError):
    """El archivo no tiene un formato válido o está corrupto."""


class UnsupportedFileVersionError(InvalidFileError):
    """La versión del formato del archivo no está soportada."""


class TruncatedFileError(InvalidFileError):
    """El archivo está incompleto o truncado."""


class AuthenticationError(InvalidFileError):
    """Ha fallado la autenticación criptográfica."""


class OperationError(CryptStreamError):
    """
    Error durante una operación del sistema de archivos.

    Los atributos proporcionan contexto estructurado para que el
    consumidor pueda interpretar el fallo sin depender del mensaje
    textual de la excepción.
    """

    def __init__(
        self,
        message: str,
        *,
        operation: str | None = None,
        stage: str | None = None,
        path: str | Path | None = None,
        source: str | Path | None = None,
        destination: str | Path | None = None,
        errno: int | None = None,
        partial_effects: Iterable[str] = (),
        cleanup_error: Exception | None = None,
    ) -> None:
        super().__init__(message)

        self.operation = operation
        self.stage = stage
        self.path = path
        self.source = source
        self.destination = destination
        self.errno = errno
        self.partial_effects = tuple(partial_effects)
        self.cleanup_error = cleanup_error

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}("
            f"{str(self)!r}, "
            f"operation={self.operation!r}, "
            f"stage={self.stage!r}, "
            f"path={self.path!r}, "
            f"source={self.source!r}, "
            f"destination={self.destination!r}, "
            f"errno={self.errno!r}, "
            f"partial_effects={self.partial_effects!r}, "
            f"cleanup_error={self.cleanup_error!r})"
        )


class SourceAccessError(OperationError):
    """No se pudo acceder al recurso de origen."""


class TemporaryResourceError(OperationError):
    """Falló la creación o preparación de un recurso temporal."""


class TransformationIOError(OperationError):
    """Falló una operación de entrada/salida durante la transformación."""


class PublishError(OperationError):
    """No se pudo publicar el resultado de una transformación."""


class UnsupportedOperationError(OperationError):
    """El sistema no dispone de la operación requerida."""


class LockError(OperationError):
    """Falló la preparación, adquisición o liberación de un bloqueo."""


class VerificationError(OperationError):
    """Falló la verificación de identidad o integridad de un recurso."""


class ReplaceError(OperationError):
    """No se pudo sustituir el recurso original."""


class CleanupError(OperationError):
    """Falló la limpieza de un recurso temporal o auxiliar."""


class DestinationExistsError(OperationError, FileExistsError):
    """
    El destino ya existe y no puede sobrescribirse.

    Conserva la compatibilidad con código que captura FileExistsError.
    """
