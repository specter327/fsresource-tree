"""Experimental ctypes bindings for libsodium SecretStream.

This module intentionally remains outside the crypt_stream package API until
its behavior and native-library distribution have been validated.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
from pathlib import Path
from typing import Any


class SodiumUnavailableError(RuntimeError):
    """Raised when a usable libsodium shared library cannot be loaded."""


class SodiumOperationError(RuntimeError):
    """Raised when a libsodium operation reports failure."""


KEYBYTES = 32
TAG_MESSAGE = 0
TAG_PUSH = 1
TAG_REKEY = 2
TAG_FINAL = 3


_U8 = ctypes.c_ubyte
_U8_P = ctypes.POINTER(_U8)
_U64 = ctypes.c_ulonglong
_U64_P = ctypes.POINTER(_U64)


def _byte_pointer(data: bytes) -> tuple[Any, _U8_P]:
    if not data:
        return None, ctypes.cast(None, _U8_P)
    buffer = ctypes.create_string_buffer(data, len(data))
    return buffer, ctypes.cast(buffer, _U8_P)


class SecretStreamState:
    """Opaque, correctly sized native SecretStream state buffer."""

    __slots__ = ("_buffer",)

    def __init__(self, size: int):
        self._buffer = ctypes.create_string_buffer(size)

    @property
    def pointer(self) -> _U8_P:
        return ctypes.cast(self._buffer, _U8_P)


class Libsodium:
    """Small typed wrapper around libsodium's SecretStream C API."""

    def __init__(self, library: str | os.PathLike[str] | None = None):
        candidates: list[str] = []

        if library is not None:
            candidates.append(os.fspath(library))
        else:
            discovered = ctypes.util.find_library("sodium")
            if discovered:
                candidates.append(discovered)
            candidates.extend(("libsodium.so", "libsodium.so.23"))

        load_errors: list[str] = []
        self._lib = None

        for candidate in candidates:
            try:
                self._lib = ctypes.CDLL(candidate)
                break
            except OSError as exc:
                load_errors.append(f"{candidate}: {exc}")

        if self._lib is None:
            details = "; ".join(load_errors) or "no library candidate found"
            raise SodiumUnavailableError(
                f"Unable to load libsodium ({details})"
            )

        self._bind()
        if self._lib.sodium_init() < 0:
            raise SodiumUnavailableError("sodium_init() failed")

        self.header_bytes = int(
            self._lib.crypto_secretstream_xchacha20poly1305_headerbytes()
        )
        self.tag_bytes = int(
            self._lib.crypto_secretstream_xchacha20poly1305_abytes()
        )
        self.state_bytes = int(
            self._lib.crypto_secretstream_xchacha20poly1305_statebytes()
        )

        native_key_bytes = int(
            self._lib.crypto_secretstream_xchacha20poly1305_keybytes()
        )
        if native_key_bytes != KEYBYTES:
            raise SodiumUnavailableError(
                f"Unexpected SecretStream key size: {native_key_bytes}"
            )

    def _bind(self) -> None:
        lib = self._lib

        lib.sodium_init.argtypes = []
        lib.sodium_init.restype = ctypes.c_int

        for name in (
            "crypto_secretstream_xchacha20poly1305_keybytes",
            "crypto_secretstream_xchacha20poly1305_headerbytes",
            "crypto_secretstream_xchacha20poly1305_abytes",
            "crypto_secretstream_xchacha20poly1305_statebytes",
        ):
            function = getattr(lib, name)
            function.argtypes = []
            function.restype = ctypes.c_size_t

        lib.crypto_secretstream_xchacha20poly1305_init_push.argtypes = [
            _U8_P, _U8_P, _U8_P
        ]
        lib.crypto_secretstream_xchacha20poly1305_init_push.restype = ctypes.c_int

        lib.crypto_secretstream_xchacha20poly1305_init_pull.argtypes = [
            _U8_P, _U8_P, _U8_P
        ]
        lib.crypto_secretstream_xchacha20poly1305_init_pull.restype = ctypes.c_int

        lib.crypto_secretstream_xchacha20poly1305_push.argtypes = [
            _U8_P, _U8_P, _U64_P, _U8_P, _U64, _U8_P, _U64, ctypes.c_ubyte
        ]
        lib.crypto_secretstream_xchacha20poly1305_push.restype = ctypes.c_int

        lib.crypto_secretstream_xchacha20poly1305_pull.argtypes = [
            _U8_P, _U8_P, _U64_P, _U8_P, _U8_P, _U64, _U8_P, _U64
        ]
        lib.crypto_secretstream_xchacha20poly1305_pull.restype = ctypes.c_int

    def new_state(self) -> SecretStreamState:
        return SecretStreamState(self.state_bytes)

    def init_push(self, state: SecretStreamState, key: bytes) -> bytes:
        if len(key) != KEYBYTES:
            raise ValueError("SecretStream key must be exactly 32 bytes")

        key_buffer, key_pointer = _byte_pointer(key)
        header = ctypes.create_string_buffer(self.header_bytes)
        result = self._lib.crypto_secretstream_xchacha20poly1305_init_push(
            state.pointer,
            ctypes.cast(header, _U8_P),
            key_pointer,
        )
        _ = key_buffer
        if result != 0:
            raise SodiumOperationError("SecretStream init_push() failed")
        return header.raw

    def init_pull(
        self,
        state: SecretStreamState,
        header: bytes,
        key: bytes,
    ) -> None:
        if len(key) != KEYBYTES:
            raise ValueError("SecretStream key must be exactly 32 bytes")
        if len(header) != self.header_bytes:
            raise ValueError("Invalid SecretStream header size")

        header_buffer, header_pointer = _byte_pointer(header)
        key_buffer, key_pointer = _byte_pointer(key)
        result = self._lib.crypto_secretstream_xchacha20poly1305_init_pull(
            state.pointer,
            header_pointer,
            key_pointer,
        )
        _ = (header_buffer, key_buffer)
        if result != 0:
            raise SodiumOperationError("SecretStream init_pull() failed")

    def push(
        self,
        state: SecretStreamState,
        message: bytes,
        ad: bytes = b"",
        tag: int = TAG_MESSAGE,
    ) -> bytes:
        message_buffer, message_pointer = _byte_pointer(message)
        ad_buffer, ad_pointer = _byte_pointer(ad)
        output = ctypes.create_string_buffer(len(message) + self.tag_bytes)
        output_length = _U64()

        result = self._lib.crypto_secretstream_xchacha20poly1305_push(
            state.pointer,
            ctypes.cast(output, _U8_P),
            ctypes.byref(output_length),
            message_pointer,
            len(message),
            ad_pointer,
            len(ad),
            tag,
        )
        _ = (message_buffer, ad_buffer)
        if result != 0:
            raise SodiumOperationError("SecretStream push() failed")
        return output.raw[: output_length.value]

    def pull(
        self,
        state: SecretStreamState,
        ciphertext: bytes,
        ad: bytes = b"",
    ) -> tuple[bytes, int]:
        ciphertext_buffer, ciphertext_pointer = _byte_pointer(ciphertext)
        ad_buffer, ad_pointer = _byte_pointer(ad)
        output = ctypes.create_string_buffer(max(1, len(ciphertext)))
        output_length = _U64()
        tag = ctypes.c_ubyte()

        result = self._lib.crypto_secretstream_xchacha20poly1305_pull(
            state.pointer,
            ctypes.cast(output, _U8_P),
            ctypes.byref(output_length),
            ctypes.byref(tag),
            ciphertext_pointer,
            len(ciphertext),
            ad_pointer,
            len(ad),
        )
        _ = (ciphertext_buffer, ad_buffer)
        if result != 0:
            raise SodiumOperationError(
                "SecretStream pull() failed: authentication failed or input invalid"
            )
        return output.raw[: output_length.value], int(tag.value)


_default: Libsodium | None = None


def get_libsodium() -> Libsodium:
    global _default
    if _default is None:
        _default = Libsodium()
    return _default
