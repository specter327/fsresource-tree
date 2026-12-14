"""Generación y serialización de claves criptográficas."""

import base64
import binascii
import secrets


KEY_SIZE = 32


def generate() -> bytes:
    """Genera una clave criptográfica aleatoria de 32 bytes."""
    return secrets.token_bytes(KEY_SIZE)


def encode(secret_key: bytes) -> str:
    """Codifica una clave binaria en Base64."""
    if not isinstance(secret_key, bytes):
        raise TypeError("La clave debe ser de tipo bytes")

    if len(secret_key) != KEY_SIZE:
        raise ValueError("La clave debe tener exactamente 32 bytes")

    return base64.b64encode(secret_key).decode("ascii")


def decode(encoded_key: str) -> bytes:
    """Decodifica una clave Base64 y devuelve 32 bytes."""
    if not isinstance(encoded_key, str):
        raise TypeError("La clave codificada debe ser de tipo str")

    try:
        secret_key = base64.b64decode(encoded_key, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("La clave no contiene un Base64 válido") from None

    if len(secret_key) != KEY_SIZE:
        raise ValueError("La clave decodificada debe tener exactamente 32 bytes")

    return secret_key