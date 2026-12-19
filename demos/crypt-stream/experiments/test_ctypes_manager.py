"""Integration tests for Manager with the experimental ctypes backend."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from crypt_stream import Manager


MODULE_PATH = Path(__file__).with_name("ctypes_backend.py")
SPEC = importlib.util.spec_from_file_location(
    "crypt_stream_ctypes_manager_experiment",
    MODULE_PATH,
)
assert SPEC is not None and SPEC.loader is not None
ctypes_backend_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ctypes_backend_module)
CtypesSecretStreamBackend = ctypes_backend_module.CtypesSecretStreamBackend


def test_package_and_ctypes_backend_import_without_pynacl():
    project_root = Path(__file__).resolve().parents[3]
    script = r"""
import builtins
import importlib.util
import sys
from pathlib import Path

original_import = builtins.__import__

def guarded_import(name, *args, **kwargs):
    if name == "nacl" or name.startswith("nacl."):
        raise AssertionError("PyNaCl import attempted: " + name)
    return original_import(name, *args, **kwargs)

builtins.__import__ = guarded_import

module_path = Path(sys.argv[1])
sys.path.insert(0, str(module_path.parents[1]))

import crypt_stream
from crypt_stream.exceptions import InvalidKeyError
from crypt_stream.manager import Manager

spec = importlib.util.spec_from_file_location(
    "ctypes_backend_without_pynacl",
    module_path,
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

assert Manager is not None
assert InvalidKeyError is not None
assert module.CtypesSecretStreamBackend is not None
assert not any(name == "nacl" or name.startswith("nacl.")
               for name in sys.modules)
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(MODULE_PATH.resolve()),
        ],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_manager_encrypts_and_decrypts_in_place_with_ctypes(tmp_path):
    try:
        ctypes_backend_module.get_libsodium()
    except RuntimeError as exc:
        pytest.skip(f"Experimental system libsodium is unavailable: {exc}")

    source = tmp_path / "document.bin"
    original = bytes(index % 251 for index in range(150_000))
    source.write_bytes(original)
    key = bytes(range(32))

    with Manager(key, backend_factory=CtypesSecretStreamBackend) as manager:
        assert manager.file.encrypt(source) == source
        encrypted = source.read_bytes()
        assert encrypted != original
        assert encrypted.startswith(b"FSCR\x01")

        assert manager.file.decrypt(source) == source
        assert source.read_bytes() == original


def test_manager_default_backend_is_resolved_lazily():
    from crypt_stream.backend import SecretStreamBackend

    manager = Manager(b"K" * 32)
    assert manager._backend_factory is None
    manager.close()
    assert SecretStreamBackend is not None
