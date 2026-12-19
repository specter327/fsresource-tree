"""Automatic selection between optional PyNaCl and bundled ctypes backends."""

from __future__ import annotations

from importlib import import_module
from typing import Callable


def select_backend() -> tuple[Callable[[], object], str]:
    """Return a backend factory and its stable diagnostic name.

    PyNaCl is preferred when importable. If it is absent or its native
    extension cannot be loaded, the bundled libsodium ctypes backend is used.
    Errors raised by later cryptographic operations are never handled here.
    """

    try:
        module = import_module("..backend", __package__)
        return module.SecretStreamBackend, "pynacl"
    except (ImportError, OSError):
        module = import_module(".ctypes_backend", __package__)
        return module.CtypesSecretStreamBackend, "ctypes"
