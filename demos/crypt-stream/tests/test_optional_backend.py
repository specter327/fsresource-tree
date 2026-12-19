import subprocess
import sys


def test_public_imports_do_not_require_pynacl():
    script = r"""
import builtins
import sys

original_import = builtins.__import__

def guarded_import(name, *args, **kwargs):
    if name == "nacl" or name.startswith("nacl."):
        raise ModuleNotFoundError("PyNaCl deliberately blocked", name="nacl")
    return original_import(name, *args, **kwargs)

builtins.__import__ = guarded_import

from crypt_stream import Manager, SecretStreamBackend
from crypt_stream.backends.selector import select_backend

factory, name = select_backend()

assert Manager is not None
assert SecretStreamBackend is factory
assert name == "ctypes"
assert not any(module == "nacl" or module.startswith("nacl.")
               for module in sys.modules)
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
