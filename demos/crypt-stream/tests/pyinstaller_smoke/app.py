from pathlib import Path
from tempfile import TemporaryDirectory

# Import the desktop backend directly so a PyInstaller packaging defect cannot
# be hidden by the runtime selector's intentional ctypes fallback.
from crypt_stream import backend as pynacl_backend  # noqa: F401
from crypt_stream import Manager


def main() -> None:
    payload = (
        b"crypt-stream PyInstaller integration smoke test.\\n"
        + bytes(range(256)) * 1024
    )
    key = bytes(range(32))

    with TemporaryDirectory(prefix="crypt-stream-pyinstaller-") as directory:
        target = Path(directory) / "payload.bin"
        target.write_bytes(payload)

        with Manager(key) as manager:
            backend = manager.backend_name
            if backend != "pynacl":
                raise RuntimeError(
                    f"Expected the PyNaCl backend in this cross-platform "
                    f"packaging test, got {backend!r}"
                )

            manager.file.encrypt(target)
            manager.file.decrypt(target)

        restored = target.read_bytes()
        if restored != payload:
            raise AssertionError("Decrypted payload does not match the original")

    print("PYINSTALLER_SMOKE_OK backend=pynacl")


if __name__ == "__main__":
    main()
