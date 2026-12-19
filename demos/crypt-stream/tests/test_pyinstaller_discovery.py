import runpy
import sys
from pathlib import Path
from types import ModuleType

import pytest

from crypt_stream._pyinstaller import get_hook_dirs


def test_pyinstaller_hook_directory_is_registered():
    hook_dirs = get_hook_dirs()

    assert len(hook_dirs) == 1
    hook_dir = Path(hook_dirs[0])
    assert hook_dir.is_dir()
    assert (hook_dir / "hook-crypt_stream.py").is_file()


@pytest.mark.parametrize("pynacl_available", [False, True])
def test_pyinstaller_hook_collects_backends_and_preserves_native_layout(
    tmp_path, monkeypatch, pynacl_available
):
    package_dir = tmp_path / "crypt_stream"
    native_dir = package_dir / "_native" / "lib" / "android-aarch64"
    native_dir.mkdir(parents=True)
    package_file = package_dir / "__init__.py"
    package_file.write_text("", encoding="utf-8")

    native_library = native_dir / "libsodium.so"
    native_library.write_bytes(b"native-library-placeholder")
    (native_dir / "BUILD-INFO.txt").write_text("metadata", encoding="utf-8")

    package = ModuleType("crypt_stream")
    package.__file__ = str(package_file)
    monkeypatch.setitem(sys.modules, "crypt_stream", package)

    import importlib.util

    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: object()
        if pynacl_available and name in {"nacl", "_cffi_backend"}
        else None,
    )

    hook_path = Path(get_hook_dirs()[0]) / "hook-crypt_stream.py"
    namespace = runpy.run_path(str(hook_path))

    expected_hiddenimports = {
        "crypt_stream.manager",
        "crypt_stream.exceptions",
        "crypt_stream.key",
        "crypt_stream.backends.selector",
        "crypt_stream.backends.ctypes_backend",
        "crypt_stream._native.bindings",
        "crypt_stream._native.loader",
    }
    assert expected_hiddenimports.issubset(set(namespace["hiddenimports"]))
    assert ("crypt_stream.backend" in namespace["hiddenimports"]) is pynacl_available
    assert ("_cffi_backend" in namespace["hiddenimports"]) is pynacl_available

    assert namespace["binaries"] == [
        (
            str(native_library),
            "crypt_stream/_native/lib/android-aarch64",
        )
    ]
