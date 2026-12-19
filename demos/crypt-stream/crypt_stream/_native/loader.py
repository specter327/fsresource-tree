"""Resolve the libsodium binary bundled with the crypt_stream distribution."""

from __future__ import annotations

import platform
import struct
import sys
from importlib.resources import files
from pathlib import Path


class NativeLibraryUnavailableError(RuntimeError):
    """Raised when this installation has no bundled library for this platform."""


def _platform_library() -> tuple[str, str]:
    system = sys.platform
    machine = platform.machine().lower()

    if system == "android":
        if machine in {"aarch64", "arm64"} and struct.calcsize("P") == 8:
            return "android-aarch64", "libsodium.so"
        raise NativeLibraryUnavailableError(
            f"Android architecture is not supported: {machine}"
        )

    if system.startswith("linux"):
        if machine in {"x86_64", "amd64"}:
            return "linux-x86_64", "libsodium.so"
        if machine in {"aarch64", "arm64"}:
            return "linux-aarch64", "libsodium.so"
        raise NativeLibraryUnavailableError(
            f"Linux architecture is not supported: {machine}"
        )

    if system == "win32":
        if machine in {"amd64", "x86_64"}:
            return "windows-x86_64", "libsodium.dll"
        if machine in {"arm64", "aarch64"}:
            return "windows-arm64", "libsodium.dll"
        raise NativeLibraryUnavailableError(
            f"Windows architecture is not supported: {machine}"
        )

    if system == "darwin":
        if machine in {"x86_64", "amd64"}:
            return "macos-x86_64", "libsodium.dylib"
        if machine in {"arm64", "aarch64"}:
            return "macos-arm64", "libsodium.dylib"
        raise NativeLibraryUnavailableError(
            f"macOS architecture is not supported: {machine}"
        )

    raise NativeLibraryUnavailableError(
        f"Operating system is not supported: {system}"
    )


def get_library_path() -> Path:
    """Return the packaged libsodium path for the current platform."""

    platform_dir, filename = _platform_library()
    resource = (
        files("crypt_stream")
        .joinpath("_native", "lib", platform_dir, filename)
    )

    try:
        path = Path(str(resource))
    except TypeError as exc:
        raise NativeLibraryUnavailableError(
            "The bundled libsodium resource has no filesystem path"
        ) from exc

    if not path.is_file():
        raise NativeLibraryUnavailableError(
            f"The crypt-stream distribution does not contain {platform_dir}/{filename}"
        )

    return path
