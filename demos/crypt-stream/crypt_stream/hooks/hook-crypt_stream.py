"""Collect crypt-stream's selected backend and bundled libsodium binaries."""

import importlib.util

from PyInstaller.utils.hooks import collect_dynamic_libs

hiddenimports = [
    "crypt_stream.manager",
    "crypt_stream.exceptions",
    "crypt_stream.key",
    "crypt_stream.backends.selector",
    "crypt_stream.backends.ctypes_backend",
    "crypt_stream._native.bindings",
    "crypt_stream._native.loader",
]

# PyNaCl is optional. Include its backend only when it is installed in the
# environment used to build the frozen application.
if importlib.util.find_spec("nacl") is not None:
    hiddenimports.append("crypt_stream.backend")

# Bundled libsodium binaries live below crypt_stream/_native/lib/.
binaries = collect_dynamic_libs("crypt_stream")
