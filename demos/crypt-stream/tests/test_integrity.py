from __future__ import annotations

import pytest


KEY = bytes(range(32))
WRONG_KEY = bytes(reversed(range(32)))
PAYLOAD = bytes(range(256)) * 1024


@pytest.fixture(params=["pynacl", "ctypes"])
def backend_factory(request):
    if request.param == "pynacl":
        pytest.importorskip("nacl")
        from crypt_stream.backend import SecretStreamBackend

        return SecretStreamBackend

    from crypt_stream._native.loader import (
        NativeLibraryUnavailableError,
        get_library_path,
    )

    try:
        available = get_library_path().is_file()
    except NativeLibraryUnavailableError:
        available = False

    if not available:
        pytest.skip("Bundled libsodium binary is unavailable on this platform")

    from crypt_stream.backends.ctypes_backend import CtypesSecretStreamBackend

    return CtypesSecretStreamBackend


@pytest.mark.parametrize(
    ("case", "key"),
    [
        ("wrong-key", WRONG_KEY),
        ("invalid-magic", KEY),
        ("invalid-version", KEY),
        ("truncated-prefix", KEY),
        ("truncated-header", KEY),
        ("tampered-header", KEY),
        ("tampered-ciphertext", KEY),
        ("truncated-final-segment", KEY),
        ("missing-final-segment", KEY),
        ("data-after-final", KEY),
    ],
)
def test_decrypt_rejects_invalid_stream_without_publishing(
    tmp_path,
    backend_factory,
    case,
    key,
):
    backend = backend_factory()
    source = tmp_path / "source.bin"
    encrypted = tmp_path / "valid.fscr"
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    output = output_dir / "restored.bin"

    source.write_bytes(PAYLOAD)
    backend.encrypt_file(source, encrypted, KEY)
    valid = encrypted.read_bytes()

    prefix_size = backend.FILE_PREFIX_SIZE
    header_size = backend.HEADER_SIZE
    chunk_size = backend.CHUNK_SIZE
    tag_size = backend.TAG_SIZE

    mutations = {
        "wrong-key": valid,
        "invalid-magic": b"X" + valid[1:],
        "invalid-version": valid[:4] + b"\\x02" + valid[5:],
        "truncated-prefix": valid[:3],
        "truncated-header": valid[:prefix_size + 8],
        "tampered-header": (
            valid[:prefix_size + 3]
            + bytes([valid[prefix_size + 3] ^ 1])
            + valid[prefix_size + 4:]
        ),
        "tampered-ciphertext": (
            valid[:prefix_size + header_size + 10]
            + bytes([valid[prefix_size + header_size + 10] ^ 1])
            + valid[prefix_size + header_size + 11:]
        ),
        "truncated-final-segment": valid[:-1],
        "missing-final-segment": (
            valid[:prefix_size + header_size + chunk_size + tag_size]
        ),
        "data-after-final": valid + b"\\x00",
    }

    encrypted.write_bytes(mutations[case])

    with pytest.raises(Exception):
        backend_factory().decrypt_file(encrypted, output, key)

    assert not output.exists()
    assert list(output_dir.iterdir()) == []
