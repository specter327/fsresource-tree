from __future__ import annotations

import hashlib
import json
import sys
import types
from pathlib import Path

import pytest

from demos.decryptresources_batch import load_batch_manifest, restore_batch


class FakeManager:
    """Deterministic test double; this is not production cryptography."""

    def __init__(self, key):
        self.key = key
        self.closed = False

    def decrypt(self, source, destination):
        payload = Path(source).read_bytes()
        prefix = b"TEST-ENC\\0" + self.key.encode("utf-8") + b"\\0"
        if not payload.startswith(prefix):
            raise ValueError("authentication failed")
        Path(destination).write_bytes(payload[len(prefix):])

    def close(self):
        self.closed = True


def install_fake_fscryptography(monkeypatch):
    module = types.ModuleType("fscryptography")
    module.key = types.SimpleNamespace(decode=lambda value: value)
    module.Manager = FakeManager
    monkeypatch.setitem(sys.modules, "fscryptography", module)


def make_case(tmp_path, monkeypatch, files):
    install_fake_fscryptography(monkeypatch)
    encrypted_root = tmp_path / "encrypted"
    destination = tmp_path / "restored"
    encrypted_root.mkdir()
    destination.mkdir()
    key_path = tmp_path / "key.txt"
    key_path.write_text("correct-key", encoding="ascii")
    key_path.chmod(0o600)

    records = []
    for relative, plaintext, encrypted_key in files:
        encrypted_relative = relative + ".enc"
        encrypted_path = encrypted_root / encrypted_relative
        encrypted_path.parent.mkdir(parents=True, exist_ok=True)
        encrypted_payload = (
            b"TEST-ENC\\0" + encrypted_key.encode("utf-8") + b"\\0" + plaintext
        )
        encrypted_path.write_bytes(encrypted_payload)
        records.append(
            {
                "status": "verified",
                "verified": True,
                "source_relative_path": relative,
                "encrypted_relative_path": encrypted_relative,
                "source_size": len(plaintext),
                "source_sha256": hashlib.sha256(plaintext).hexdigest(),
                "encrypted_sha256": hashlib.sha256(encrypted_payload).hexdigest(),
            }
        )

    manifest_path = encrypted_root / "encryptresources.manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "format": "fsresource-tree-encryption-batch-v1",
                "results": records,
            }
        ),
        encoding="utf-8",
    )
    return manifest_path, key_path, destination, encrypted_root


def test_restore_batch_rejects_non_hex_sha256_in_manifest(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "format": "fsresource-tree-encryption-batch-v1",
                "results": [
                    {
                        "status": "verified",
                        "verified": True,
                        "source_relative_path": "file.txt",
                        "encrypted_relative_path": "file.txt.enc",
                        "source_size": 1,
                        "source_sha256": "g" * 64,
                        "encrypted_sha256": "a" * 64,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="SHA-256 original"):
        load_batch_manifest(manifest)


def test_restore_batch_wrong_key_fails_without_creating_output(
    tmp_path, monkeypatch
):
    manifest, key, destination, encrypted_root = make_case(
        tmp_path, monkeypatch, [("secret.txt", b"payload", "correct-key")]
    )
    key.write_text("wrong-key", encoding="ascii")
    monkeypatch.setattr("builtins.input", lambda _: "RESTAURAR 1")

    result = restore_batch(manifest, key, destination)

    assert result == 1
    assert not (destination / "secret.txt").exists()
    report = json.loads(
        (destination / "encryptresources.restore.manifest.json").read_text()
    )
    assert report["restored"] == 0
    assert report["errors"] == 1
    assert "authentication failed" in report["results"][0]["error"]
    assert (encrypted_root / "secret.txt.enc").exists()


def test_restore_batch_detects_tampered_encrypted_file(tmp_path, monkeypatch):
    manifest, key, destination, encrypted_root = make_case(
        tmp_path, monkeypatch, [("secret.txt", b"payload", "correct-key")]
    )
    encrypted = encrypted_root / "secret.txt.enc"
    encrypted.write_bytes(encrypted.read_bytes() + b"tampered")
    monkeypatch.setattr("builtins.input", lambda _: "RESTAURAR 1")

    result = restore_batch(manifest, key, destination)

    assert result == 1
    assert not (destination / "secret.txt").exists()
    report = json.loads(
        (destination / "encryptresources.restore.manifest.json").read_text()
    )
    assert report["restored"] == 0
    assert report["errors"] == 1
    assert "SHA-256" in report["results"][0]["error"]


def test_restore_batch_refuses_existing_destination_before_confirmation(
    tmp_path, monkeypatch
):
    manifest, key, destination, _ = make_case(
        tmp_path, monkeypatch, [("nested/file.txt", b"payload", "correct-key")]
    )
    existing = destination / "nested" / "file.txt"
    existing.parent.mkdir()
    existing.write_bytes(b"do not overwrite")

    def unexpected_prompt(_):
        pytest.fail("Confirmation must not be requested for a collision")

    monkeypatch.setattr("builtins.input", unexpected_prompt)

    with pytest.raises(FileExistsError, match="no se sobrescribirá"):
        restore_batch(manifest, key, destination)

    assert existing.read_bytes() == b"do not overwrite"


def test_restore_batch_reports_partial_success_and_preserves_encrypted_inputs(
    tmp_path, monkeypatch
):
    manifest, key, destination, encrypted_root = make_case(
        tmp_path,
        monkeypatch,
        [
            ("good.txt", b"good-data", "correct-key"),
            ("bad.txt", b"bad-data", "wrong-key-in-payload"),
        ],
    )
    monkeypatch.setattr("builtins.input", lambda _: "RESTAURAR 2")

    result = restore_batch(manifest, key, destination)

    assert result == 1
    assert (destination / "good.txt").read_bytes() == b"good-data"
    assert not (destination / "bad.txt").exists()
    report = json.loads(
        (destination / "encryptresources.restore.manifest.json").read_text()
    )
    assert report["restored"] == 1
    assert report["errors"] == 1
    assert [item["status"] for item in report["results"]] == ["restored", "error"]
    assert (encrypted_root / "good.txt.enc").exists()
    assert (encrypted_root / "bad.txt.enc").exists()


def test_restore_batch_cancellation_does_not_write_outputs(tmp_path, monkeypatch):
    manifest, key, destination, encrypted_root = make_case(
        tmp_path, monkeypatch, [("file.txt", b"payload", "correct-key")]
    )
    monkeypatch.setattr("builtins.input", lambda _: "NO")

    result = restore_batch(manifest, key, destination)

    assert result == 0
    assert not (destination / "file.txt").exists()
    assert not (destination / "encryptresources.restore.manifest.json").exists()
    assert (encrypted_root / "file.txt.enc").exists()
