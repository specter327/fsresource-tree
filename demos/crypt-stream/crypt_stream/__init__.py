"""Biblioteca para cifrar y descifrar archivos mediante streaming."""

from importlib import import_module

from . import key

__all__ = [
    "key",
    "SecretStreamBackend",
    "Manager",
    "CryptStreamError",
    "InvalidKeyError",
    "InvalidFileError",
    "UnsupportedFileVersionError",
    "TruncatedFileError",
    "AuthenticationError",
    "OperationError",
    "SourceAccessError",
    "TemporaryResourceError",
    "TransformationIOError",
    "PublishError",
    "UnsupportedOperationError",
    "LockError",
    "VerificationError",
    "ReplaceError",
    "CleanupError",
    "DestinationExistsError",
]

_EXCEPTION_EXPORTS = {
    "CryptStreamError",
    "InvalidKeyError",
    "InvalidFileError",
    "UnsupportedFileVersionError",
    "TruncatedFileError",
    "AuthenticationError",
    "OperationError",
    "SourceAccessError",
    "TemporaryResourceError",
    "TransformationIOError",
    "PublishError",
    "UnsupportedOperationError",
    "LockError",
    "VerificationError",
    "ReplaceError",
    "CleanupError",
    "DestinationExistsError",
}

__version__ = "0.1.0.post1"


def __getattr__(name: str):
    """Carga las implementaciones criptográficas solo cuando se solicitan."""

    if name == "SecretStreamBackend":
        from .backends.selector import select_backend

        value = select_backend()[0]
    elif name == "Manager":
        value = import_module(".manager", __name__).Manager
    elif name in _EXCEPTION_EXPORTS:
        value = getattr(import_module(".exceptions", __name__), name)
    else:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}"
        )

    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
