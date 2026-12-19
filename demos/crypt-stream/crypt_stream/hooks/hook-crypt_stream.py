"""Collect crypt-stream backends and preserve bundled libsodium paths."""

import importlib.util
from pathlib import Path

import crypt_stream

hiddenimports = [
    "crypt_stream.manager",
    "crypt_stream.exceptions",
    "crypt_stream.key",
    "crypt_stream.backends.selector",
    "crypt_stream.backends.ctypes_backend",
    "crypt_stream._native.bindings",
    "crypt_stream._native.loader",
]

# PyNaCl is optional. Include its backend and CFFI's native extension only
# when they are installed in the environment used to build the frozen app.
if importlib.util.find_spec("nacl") is not None:
    hiddenimports.append("crypt_stream.backend")
    if importlib.util.find_spec("_cffi_backend") is not None:
        hiddenimports.append("_cffi_backend")

# Preserve the relative package path. The native loader resolves binaries at
# crypt_stream/_native/lib/<platform>/, so flattening them into crypt_stream/
# would make --onefile and --onedir bundles fail at runtime.
package_dir = Path(crypt_stream.__file__).resolve().parent
native_dir = package_dir / "_native" / "lib"

binaries = []
if native_dir.is_dir():
    for binary in native_dir.rglob("*"):
        if not binary.is_file():
            continue
        name = binary.name.lower()
        if ".so" not in name and binary.suffix.lower() not in {".dll", ".dylib"}:
            continue
        destination = Path("crypt_stream") / binary.relative_to(package_dir).parent
        binaries.append((str(binary), destination.as_posix()))
