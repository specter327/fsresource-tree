import platform
import sys

import pytest

from crypt_stream._native.loader import (
    NativeLibraryUnavailableError,
    _platform_library,
)


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("linux", "x86_64", ("linux-x86_64", "libsodium.so")),
        ("linux", "aarch64", ("linux-aarch64", "libsodium.so")),
        ("android", "aarch64", ("android-aarch64", "libsodium.so")),
        ("win32", "amd64", ("windows-x86_64", "libsodium.dll")),
        ("win32", "arm64", ("windows-arm64", "libsodium.dll")),
        ("darwin", "x86_64", ("macos-x86_64", "libsodium.dylib")),
        ("darwin", "arm64", ("macos-arm64", "libsodium.dylib")),
    ],
)
def test_platform_library_mapping(monkeypatch, system, machine, expected):
    monkeypatch.delattr(sys, "getandroidapilevel", raising=False)
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(platform, "system", lambda: system.capitalize())
    monkeypatch.setattr(platform, "machine", lambda: machine)

    assert _platform_library() == expected


def test_android_is_detected_when_sys_platform_reports_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "getandroidapilevel", lambda: 35, raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "aarch64")

    assert _platform_library() == ("android-aarch64", "libsodium.so")


def test_unsupported_platform_is_rejected(monkeypatch):
    monkeypatch.delattr(sys, "getandroidapilevel", raising=False)
    monkeypatch.setattr(sys, "platform", "freebsd")
    monkeypatch.setattr(platform, "system", lambda: "FreeBSD")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")

    with pytest.raises(NativeLibraryUnavailableError):
        _platform_library()
