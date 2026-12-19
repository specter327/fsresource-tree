from __future__ import annotations

import subprocess
import sys

import pytest

from crypt_stream._native.loader import (
    NativeLibraryUnavailableError,
    get_library_path,
)


try:
    _NATIVE_LIBRARY_AVAILABLE = get_library_path().is_file()
except NativeLibraryUnavailableError:
    _NATIVE_LIBRARY_AVAILABLE = False


pytestmark = pytest.mark.skipif(
    not _NATIVE_LIBRARY_AVAILABLE,
    reason="Bundled libsodium binary has not been built for this platform",
)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"x",
        b"a" * (64 * 1024),
        b"b" * (64 * 1024 + 1),
        bytes(range(256)) * 1024,
    ],
)
def test_ctypes_backend_round_trip(tmp_path, payload):
    from crypt_stream.backends.ctypes_backend import CtypesSecretStreamBackend

    source = tmp_path / "source.bin"
    encrypted = tmp_path / "source.bin.fscr"
    restored = tmp_path / "restored.bin"
    key = bytes(range(32))

    source.write_bytes(payload)

    CtypesSecretStreamBackend().encrypt_file(source, encrypted, key)
    CtypesSecretStreamBackend().decrypt_file(encrypted, restored, key)

    assert restored.read_bytes() == payload


def test_manager_uses_ctypes_without_pynacl(tmp_path):
    source = tmp_path / "manager-source.bin"
    original = b"Manager integration through the bundled native backend."
    source.write_bytes(original)

    script = r"""
import builtins
import pathlib
import sys

original_import = builtins.__import__

def guarded_import(name, *args, **kwargs):
    if name == "nacl" or name.startswith("nacl."):
        raise ModuleNotFoundError("PyNaCl deliberately blocked", name="nacl")
    return original_import(name, *args, **kwargs)

builtins.__import__ = guarded_import

from crypt_stream import Manager

path = pathlib.Path(sys.argv[1])
key = bytes(range(32))

with Manager(key) as manager:
    manager.file.encrypt(path)
    assert manager.backend_name == "ctypes"
    manager.file.decrypt(path)
    assert manager.backend_name == "ctypes"

assert path.read_bytes() == b"Manager integration through the bundled native backend."
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(source)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert source.read_bytes() == original
