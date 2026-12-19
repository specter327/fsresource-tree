import asyncio
from pathlib import Path

import pytest

from demos import engine as engine_module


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
        self.closed = False

    def close(self):
        self.closed = True


@pytest.fixture
def fake_manager(monkeypatch):
    monkeypatch.setattr(engine_module.fscryptography, "Manager", FakeManager)


def make_engine():
    return engine_module.AssuranceEngine(key=b"k" * 32)


def test_recognize_recursively_populates_absolute_paths(tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()
    first = tmp_path / "first.txt"
    second = nested / "second.txt"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")

    engine = make_engine()
    files, directories = asyncio.run(engine.recognize(str(tmp_path)))

    assert files == [str(first), str(second)] or files == [str(second), str(first)]
    assert set(directories) == {str(tmp_path), str(nested)}
    assert engine.recognized_resources == (files, directories)
    engine.close()


def test_recognize_rejects_non_directory(tmp_path):
    file = tmp_path / "file.txt"
    file.write_text("content", encoding="utf-8")
    engine = make_engine()

    with pytest.raises(NotADirectoryError):
        asyncio.run(engine.recognize(str(file)))

    engine.close()


def test_encrypt_selection_is_idempotent_and_independent_of_recognition(tmp_path):
    plain = tmp_path / "plain.txt"
    marked = tmp_path / "already.txt.fscrypt"
    collision = tmp_path / "collision.txt"
    collision_destination = tmp_path / "collision.txt.fscrypt"
    for path in (plain, marked, collision, collision_destination):
        path.write_text("content", encoding="utf-8")

    engine = make_engine()
    selected = engine.select_targets(
        [str(plain), str(marked), str(collision), str(plain)],
        engine.OPERATIONS.ENCRYPT,
    )

    assert selected == [str(plain)]
    assert engine.selected_files is selected
    assert engine.recognized_files == []
    assert engine.operation is engine.OPERATIONS.ENCRYPT
    engine.close()


def test_decrypt_selection_skips_marker_only_filename(tmp_path):
    marker_only = tmp_path / ".fscrypt"
    marker_only.write_text("content", encoding="utf-8")
    engine = make_engine()

    selected = engine.select_targets(
        [str(marker_only)],
        engine.OPERATIONS.DECRYPT,
    )

    assert selected == []
    engine.close()


def test_decrypt_selection_requires_marker_and_free_destination(tmp_path):
    plain = tmp_path / "document.txt"
    encrypted = tmp_path / "document.txt.fscrypt"
    collision = tmp_path / "collision.txt.fscrypt"
    collision_destination = tmp_path / "collision.txt"
    for path in (encrypted, collision, collision_destination):
        path.write_text("content", encoding="utf-8")

    engine = make_engine()
    selected = engine.select_targets(
        [str(plain), str(encrypted), str(collision)],
        engine.OPERATIONS.DECRYPT,
    )

    assert selected == [str(encrypted)]
    assert engine._destinations[str(encrypted)] == str(plain)
    engine.close()


def test_insure_and_uninsure_transform_and_publish_files(
    tmp_path, fake_manager
):
    source = tmp_path / "document.txt"
    original = b"document payload"
    source.write_bytes(original)
    engine = make_engine()

    engine.select_targets([str(source)], engine.OPERATIONS.ENCRYPT)
    encrypted_stats = asyncio.run(engine.insure())
    encrypted = tmp_path / "document.txt.fscrypt"

    assert not source.exists()
    assert encrypted.read_bytes() == b"encrypted:" + original
    assert encrypted_stats.status == "completed"
    assert encrypted_stats.successful_files == 1
    assert encrypted_stats.processed_files == 1
    assert encrypted_stats.failed_files == 0
    assert encrypted_stats.results[0].status == "success"

    engine.select_targets([str(encrypted)], engine.OPERATIONS.DECRYPT)
    decrypted_stats = asyncio.run(engine.uninsure())

    assert not encrypted.exists()
    assert source.read_bytes() == original
    assert decrypted_stats.status == "completed"
    assert decrypted_stats.successful_files == 1
    engine.close()


def test_engine_emits_file_lifecycle_events_with_results(
    tmp_path, fake_manager
):
    source = tmp_path / "document.txt"
    source.write_bytes(b"document payload")
    engine = make_engine()
    events = []
    engine.add_event_listener(events.append)

    engine.select_targets([str(source)], engine.OPERATIONS.ENCRYPT)
    stats = asyncio.run(engine.insure())

    assert [event.event_type for event in events] == [
        "file_started",
        "file_completed",
    ]
    started, completed = events
    destination = str(tmp_path / "document.txt.fscrypt")

    assert started.operation == "encrypt"
    assert started.source == str(source)
    assert started.destination == destination
    assert started.result is None
    assert started.statistics.current_status == "processing"
    assert started.statistics.pending_bytes == len(b"document payload")

    result = completed.result
    assert result == stats.results[0]
    assert result is not stats.results[0]
    result.status = "mutated_by_listener"
    assert stats.results[0].status == "success"
    assert result.status == "mutated_by_listener"
    assert result.source == str(source)
    assert result.destination == destination
    assert len(result.sha256_before) == 64
    assert len(result.sha256_after) == 64
    assert "content_transformed_in_place" in result.partial_effects
    assert "destination_published" in result.partial_effects
    assert completed.statistics.current_status == "success"
    assert completed.statistics.processed_files == 1
    engine.close()


def test_event_listener_failures_do_not_interrupt_processing(
    tmp_path, fake_manager
):
    source = tmp_path / "document.txt"
    source.write_bytes(b"document payload")
    engine = make_engine()

    def broken_listener(event):
        raise RuntimeError("presentation failure")

    engine.add_event_listener(broken_listener)
    engine.select_targets([str(source)], engine.OPERATIONS.ENCRYPT)
    stats = asyncio.run(engine.insure())

    assert stats.successful_files == 1
    assert (tmp_path / "document.txt.fscrypt").exists()
    engine.close()


def test_batch_continues_after_individual_file_failure(
    tmp_path, fake_manager, monkeypatch
):
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("first", encoding="utf-8")
    second.write_text("second", encoding="utf-8")

    original_encrypt = FakeFileManager.encrypt

    def encrypt_with_one_failure(self, path):
        if Path(path).name == "first.txt":
            raise OSError("simulated failure")
        original_encrypt(self, path)

    monkeypatch.setattr(FakeFileManager, "encrypt", encrypt_with_one_failure)
    engine = make_engine()
    engine.select_targets(
        [str(first), str(second)],
        engine.OPERATIONS.ENCRYPT,
    )

    stats = asyncio.run(engine.insure())

    assert stats.processed_files == 2
    assert stats.successful_files == 1
    assert stats.failed_files == 1
    assert stats.status == "completed_with_errors"
    assert first.read_text(encoding="utf-8") == "first"
    assert (tmp_path / "second.txt.fscrypt").exists()
    engine.close()


def test_destination_created_after_selection_is_not_overwritten(
    tmp_path, fake_manager, monkeypatch
):
    source = tmp_path / "document.txt"
    destination = tmp_path / "document.txt.fscrypt"
    source.write_bytes(b"original")
    engine = make_engine()
    engine.select_targets([str(source)], engine.OPERATIONS.ENCRYPT)

    original_encrypt = FakeFileManager.encrypt

    def encrypt_then_create_collision(self, path):
        original_encrypt(self, path)
        destination.write_bytes(b"preserve")

    monkeypatch.setattr(
        FakeFileManager,
        "encrypt",
        encrypt_then_create_collision,
    )

    stats = asyncio.run(engine.insure())

    assert stats.failed_files == 1
    assert stats.status == "completed_with_errors"
    assert destination.read_bytes() == b"preserve"
    # A failed no-overwrite publication triggers a best-effort inverse transform.
    assert source.read_bytes() == b"original"
    assert "source_restored_after_publish_failure" in stats.results[0].partial_effects
    engine.close()


def test_execution_rejects_mismatched_operation(tmp_path):
    source = tmp_path / "document.txt"
    source.write_text("content", encoding="utf-8")
    engine = make_engine()
    engine.select_targets([str(source)], engine.OPERATIONS.ENCRYPT)

    with pytest.raises(RuntimeError, match="selected operation is not decrypt"):
        asyncio.run(engine.uninsure())

    engine.close()


def test_invalid_key_and_concurrency_are_rejected():
    with pytest.raises(ValueError, match="exactly 32 bytes"):
        engine_module.AssuranceEngine(key=b"short")
    with pytest.raises(ValueError, match="greater than zero"):
        engine_module.AssuranceEngine(key=b"k" * 32, max_concurrency=0)
