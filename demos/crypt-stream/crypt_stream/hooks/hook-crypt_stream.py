"""Collect crypt-stream's Python backends and bundled libsodium binaries."""

from PyInstaller.utils.hooks import collect_dynamic_libs

hiddenimports = [
    "crypt_stream.manager",
    "crypt_stream.backend",
    "crypt_stream.exceptions",
    "crypt_stream.key",
]

# Native libraries are shipped below crypt_stream/_native/lib/. Collect them
# as binaries so PyInstaller applies its platform-specific binary handling.
binaries = collect_dynamic_libs("crypt_stream")
