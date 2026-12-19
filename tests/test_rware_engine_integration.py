from pathlib import Path

from demos import engine as engine_module
from demos import rware


class FakeFileManager:
    def encrypt(self, path):
        path = Path(path)
        path.write_bytes(b"encrypted:" + path.read_bytes())

    def decrypt(self, path):
        path = Path(path)
        data = path.read_bytes()
        if not data.startswith(b"encrypted:"):
            raise ValueError("invalid fake ciphertext")
        path.write_bytes(data[len(b"encrypted:"):])


class FakeManager:
    def __init__(self, key):
        self.file = FakeFileManager()

    def close(self):
        pass


def test_rware_delegates_encrypt_and_decrypt_to_assurance_engine(
    tmp_path, monkeypatch
):
    target = tmp_path / "target"
    target.mkdir()
    source = target / "document.txt"
    original = b"document payload"
    source.write_bytes(original)
    logfile = tmp_path / "rware.log"
    encoded_key = engine_module.fscryptography.key.encode(b"k" * 32)

    monkeypatch.setattr(
        engine_module.fscryptography,
        "Manager",
        FakeManager,
    )
    monkeypatch.setattr(
        rware,
        "explore_target_details",
        lambda directory: (
            sorted(Path(directory).iterdir()), [target], None, None
        ),
    )
    monkeypatch.setattr(rware, "log_scan_result", lambda *args: None)

    observation = {
        "status": "available",
        "value": True,
        "error_type": None,
        "error_message": None,
        "observed_at": "2026-12-18T00:00:00+00:00",
    }

    def inspect(path):
        return {
            "existence": observation,
            "readable": observation,
            "writable": observation,
            "executable": observation,
        }

    monkeypatch.setattr(rware, "inspect_resource_access", inspect)

    engine_events = []
    published_keys = []
    encrypt_status = rware.run_operation(
        [
            "--target", str(target),
            "--operation", "encrypt",
            "--key", encoded_key,
            "--logfile", str(logfile),
        ],
        event_callback=engine_events.append,
        key_callback=published_keys.append,
    )

    encrypted = target / "document.txt.fscrypt"
    assert encrypt_status == 0
    assert [event.event_type for event in engine_events] == [
        "file_started", "file_completed"
    ]
    assert published_keys == [encoded_key]
    assert not source.exists()
    assert encrypted.read_bytes() == b"encrypted:" + original

    decrypt_status = rware.run_operation([
        "--target", str(target),
        "--operation", "decrypt",
        "--key", encoded_key,
        "--logfile", str(logfile),
    ])

    assert decrypt_status == 0
    assert not encrypted.exists()
    assert source.read_bytes() == original

    output = logfile.read_text(encoding="utf-8")
    assert "ENGINE_SELECTED_FILES: 1" in output
    assert "HASH_ORIGINAL: " in output
    assert "HASH_FINAL: " in output
    assert "DESTINATION_STATUS: PUBLISHED" in output
    assert "PARTIAL_EFFECTS: ('content_transformed_in_place', 'destination_published')" in output
