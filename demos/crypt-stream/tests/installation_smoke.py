from pathlib import Path
import tempfile

import crypt_stream
from crypt_stream import Manager, key


package_file = Path(crypt_stream.__file__).resolve()
source_root = Path(__file__).resolve().parents[1]

assert source_root not in package_file.parents, (
    f"Imported crypt_stream from the source checkout: {package_file}"
)

secret = key.generate()
assert isinstance(secret, bytes)
assert len(secret) == 32

original = b"crypt-stream clean-install smoke test\\x00\\xff" * 4096

with tempfile.TemporaryDirectory(prefix="crypt-stream-install-") as directory:
    target = Path(directory) / "payload.bin"
    target.write_bytes(original)

    with Manager(secret) as manager:
        manager.file.encrypt(target)
        assert manager.backend_name == "pynacl", manager.backend_name
        encrypted = target.read_bytes()
        assert encrypted != original

        manager.file.decrypt(target)
        assert manager.backend_name == "pynacl", manager.backend_name

    assert target.read_bytes() == original

print(f"PASS: installed package imported from {package_file}")
print("PASS: key generation, encryption and decryption via PyNaCl")
