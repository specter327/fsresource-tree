from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest

import crypt_stream._native.loader as loader


@pytest.fixture
def isolated_resource_stack(monkeypatch):
    stack = ExitStack()
    loader.get_library_path.cache_clear()
    monkeypatch.setattr(loader, "_RESOURCE_STACK", stack)
    yield stack
    stack.close()
    loader.get_library_path.cache_clear()


def test_get_library_path_keeps_extracted_resource_alive(
    tmp_path, monkeypatch, isolated_resource_stack
):
    extracted = tmp_path / "libsodium.so"
    extracted.write_bytes(b"native-library-placeholder")

    @contextmanager
    def fake_as_file(resource):
        yield extracted
        extracted.unlink(missing_ok=True)

    monkeypatch.setattr(loader, "_platform_library", lambda: (
        "android-aarch64", "libsodium.so"
    ))
    monkeypatch.setattr(loader, "files", lambda package: tmp_path)
    monkeypatch.setattr(loader, "as_file", fake_as_file)

    path = loader.get_library_path()

    assert path == extracted
    assert path.is_file()

    isolated_resource_stack.close()

    assert not path.exists()


def test_get_library_path_rejects_missing_resource(
    tmp_path, monkeypatch, isolated_resource_stack
):
    @contextmanager
    def fake_as_file(resource):
        yield Path("/path/that/does/not/exist/libsodium.so")

    monkeypatch.setattr(loader, "_platform_library", lambda: (
        "android-aarch64", "libsodium.so"
    ))
    monkeypatch.setattr(loader, "files", lambda package: object())
    monkeypatch.setattr(loader, "as_file", fake_as_file)

    with pytest.raises(loader.NativeLibraryUnavailableError):
        loader.get_library_path()


def test_android_requires_64_bit_process(monkeypatch):
    monkeypatch.setattr(loader.sys, "platform", "android")
    monkeypatch.setattr(loader.platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(loader.struct, "calcsize", lambda name: 4)

    with pytest.raises(loader.NativeLibraryUnavailableError):
        loader._platform_library()
