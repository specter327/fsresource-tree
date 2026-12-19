"""Resolve the libsodium binary bundled with the crypt_stream distribution."""

from __future__ import annotations

import platform
import struct
import sys
from contextlib import ExitStack
from functools import lru_cache
from importlib.resources import as_file, files
from pathlib import Path


class NativeLibraryUnavailableError(RuntimeError):
    """Raised when this installation has no bundled library for this platform."""


_RESOURCE_STACK = ExitStack()


def _is_android() -> bool:
    """Detect Android across CPython versions.

    CPython 3.10-3.12 may report sys.platform == "linux" on Android.
    Android builds expose sys.getandroidapilevel(), which is a more reliable
    discriminator than sys.platform alone.
    """

    return (
        sys.platform == "android"
        or callable(getattr(sys, "getandroidapilevel", None))
        or platform.system().lower() == "android"
    )


def _platform_library() -> tuple[str, str]:
    system = sys.platform
    machine = platform.machine().lower()

    if _is_android():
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


@lru_cache(maxsize=1)
def get_library_path() -> Path:
    """Return a filesystem path to the packaged libsodium binary.

    The resource context is kept alive for the process lifetime. This matters
    when the package is imported from a ZIP archive: as_file extracts the
    native library to a temporary file that must remain present while ctypes
    loads it.
    """

    platform_dir, filename = _platform_library()
    resource = (
        files("crypt_stream")
        .joinpath("_native", "lib", platform_dir, filename)
    )

    try:
        path = Path(_RESOURCE_STACK.enter_context(as_file(resource)))
    except (FileNotFoundError, OSError, TypeError) as exc:
        raise NativeLibraryUnavailableError(
            f"The crypt-stream distribution does not contain "
            f"{platform_dir}/{filename}"
        ) from exc

    if not path.is_file():
        raise NativeLibraryUnavailableError(
            f"The crypt-stream distribution does not contain {platform_dir}/{filename}"
        )

    return path
