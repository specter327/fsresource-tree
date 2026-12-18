from pathlib import Path

import pytest

from demos import rware


def test_encrypt_selects_only_unmarked_files_and_builds_marker_suffixes(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(rware, "is_managed_key", lambda file: False)
    plain = tmp_path / "document.txt"
    already_encrypted = tmp_path / "archive.zip.fscrypt"
    marker_in_middle = tmp_path / "report.fscrypt.txt"
    uppercase_marker = tmp_path / "image.FSCRYPT"

    resources, destinations = rware.select_resources(
        [plain, already_encrypted, marker_in_middle, uppercase_marker],
        "encrypt",
    )

    assert resources == [plain, marker_in_middle, uppercase_marker]
    assert destinations == [
        tmp_path / "document.txt.fscrypt",
        tmp_path / "report.fscrypt.txt.fscrypt",
        tmp_path / "image.FSCRYPT.fscrypt",
    ]


def test_encrypt_selection_is_idempotent_after_first_selection(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(rware, "is_managed_key", lambda file: False)
    original = tmp_path / "document.txt"

    first_resources, first_destinations = rware.select_resources(
        [original], "encrypt"
    )
    second_resources, second_destinations = rware.select_resources(
        first_destinations, "encrypt"
    )

    assert first_resources == [original]
    assert first_destinations == [tmp_path / "document.txt.fscrypt"]
    assert second_resources == []
    assert second_destinations == []


def test_decrypt_selects_only_marked_files_and_removes_one_suffix(tmp_path):
    plain = tmp_path / "document.txt"
    encrypted = tmp_path / "document.txt.fscrypt"
    double_marked = tmp_path / "document.txt.fscrypt.fscrypt"
    marker_in_middle = tmp_path / "report.fscrypt.txt"

    resources, destinations = rware.select_resources(
        [plain, encrypted, double_marked, marker_in_middle],
        "decrypt",
    )

    assert resources == [encrypted, double_marked]
    assert destinations == [
        plain,
        tmp_path / "document.txt.fscrypt",
    ]


def test_decrypt_selection_is_idempotent_after_first_selection(tmp_path):
    encrypted = tmp_path / "document.txt.fscrypt"

    first_resources, first_destinations = rware.select_resources(
        [encrypted], "decrypt"
    )
    second_resources, second_destinations = rware.select_resources(
        first_destinations, "decrypt"
    )

    assert first_resources == [encrypted]
    assert first_destinations == [tmp_path / "document.txt"]
    assert second_resources == []
    assert second_destinations == []


def test_encrypt_excludes_managed_key_files(tmp_path, monkeypatch):
    managed_key = tmp_path / "managed.key"
    ordinary_file = tmp_path / "document.txt"
    monkeypatch.setattr(
        rware,
        "is_managed_key",
        lambda file: file == managed_key,
    )

    resources, destinations = rware.select_resources(
        [managed_key, ordinary_file], "encrypt"
    )

    assert resources == [ordinary_file]
    assert destinations == [tmp_path / "document.txt.fscrypt"]



def test_encrypt_skips_only_candidates_with_existing_destinations(tmp_path, monkeypatch):
    monkeypatch.setattr(rware, "is_managed_key", lambda file: False)
    collision = tmp_path / "existing.txt"
    collision_destination = tmp_path / "existing.txt.fscrypt"
    available = tmp_path / "new.txt"
    collision.write_text("source", encoding="utf-8")
    collision_destination.write_text("preserve", encoding="utf-8")
    available.write_text("new", encoding="utf-8")

    resources, destinations = rware.select_resources(
        [collision, available], "encrypt"
    )

    assert resources == [available]
    assert destinations == [tmp_path / "new.txt.fscrypt"]
    assert collision.read_text(encoding="utf-8") == "source"
    assert collision_destination.read_text(encoding="utf-8") == "preserve"


def test_decrypt_skips_only_candidates_with_existing_destinations(tmp_path):
    collision = tmp_path / "existing.txt.fscrypt"
    collision_destination = tmp_path / "existing.txt"
    available = tmp_path / "new.txt.fscrypt"
    collision.write_text("encrypted", encoding="utf-8")
    collision_destination.write_text("preserve", encoding="utf-8")
    available.write_text("encrypted", encoding="utf-8")

    resources, destinations = rware.select_resources(
        [collision, available], "decrypt"
    )

    assert resources == [available]
    assert destinations == [tmp_path / "new.txt"]
    assert collision.read_text(encoding="utf-8") == "encrypted"
    assert collision_destination.read_text(encoding="utf-8") == "preserve"



def test_selection_log_reports_destination_conflicts_as_excluded(tmp_path, monkeypatch):
    monkeypatch.setattr(rware, "is_managed_key", lambda file: False)
    source = tmp_path / "existing.txt"
    destination = tmp_path / "existing.txt.fscrypt"
    logfile = tmp_path / "rware.log"
    source.write_text("source", encoding="utf-8")
    destination.write_text("preserve", encoding="utf-8")
    logfile.write_text("", encoding="utf-8")

    resources, destinations = rware.select_resources([source], "encrypt")
    rware.log_selection_result(
        logfile, [source], resources, destinations, "encrypt", logfile
    )

    output = logfile.read_text(encoding="utf-8")
    assert "TOTAL_FILES_SELECTED: 0" in output
    assert "TOTAL_FILES_EXCLUDED: 1" in output
    assert (
        f"PATH={source} | TYPE=FILE | DECISION=EXCLUDED | "
        f"REASON=destination_exists | DESTINATION=UNAVAILABLE"
    ) in output
    assert destination.read_text(encoding="utf-8") == "preserve"


def test_select_resources_rejects_unknown_operation(tmp_path):
    with pytest.raises(ValueError, match="operación no válida"):
        rware.select_resources([tmp_path / "document.txt"], "unknown")
