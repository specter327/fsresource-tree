"""Biblioteca para cifrar y descifrar archivos mediante streaming."""

from . import key
from .backend import SecretStreamBackend
from .manager import Manager

from .exceptions import (
    CryptStreamError,
    InvalidKeyError,
    InvalidFileError,
    AuthenticationError,
    DestinationExistsError,
)

__all__ = [
    "key",
    "SecretStreamBackend",
    "Manager",
    "CryptStreamError",
    "InvalidKeyError",
    "InvalidFileError",
    "AuthenticationError",
    "DestinationExistsError",
]

__version__ = "0.1.0.post1"
