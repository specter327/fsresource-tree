
"""Excepciones públicas de crypt_stream."""


class CryptStreamError(Exception):
    """Excepción base de la biblioteca."""


class InvalidKeyError(CryptStreamError, ValueError):
    """La clave criptográfica no es válida."""


class InvalidFileError(CryptStreamError):
    """El archivo no tiene un formato válido o está corrupto."""


class AuthenticationError(InvalidFileError):
    """Ha fallado la autenticación criptográfica."""


class DestinationExistsError(CryptStreamError, FileExistsError):
    """El archivo de destino ya existe."""
