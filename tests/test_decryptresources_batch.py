from pathlib import Path
import json

import pytest

from demos.decryptresources_batch import (
    load_batch_manifest,
    safe_relative_path,
)


def test_safe_relative_path_preserves_nested_unicode_names():
    assert safe_relative_path("nested/archivo con espacios ñ.bin") == Path(
        "nested/archivo con espacios ñ.bin"
    )


@pytest.mark.parametrize(
    "value",
    ["", "../outside.txt", "nested/../../outside.txt", "/absolute.txt", r"nested\\file.txt"],
)
def test_safe_relative_path_rejects_unsafe_paths(value):
    with pytest.raises(ValueError):
        safe_relative_path(value)


def test_load_batch_manifest_returns_only_verified_records(tmp_path):
    manifest = tmp_path / "encryptresources.manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "format": "fsresource-tree-encryption-batch-v1",
                "results": [
                    {
                        "status": "verified",
                        "verified": True,
                        "source_relative_path": "nested/file.txt",
                        "encrypted_relative_path": "nested/file.txt.enc",
                        "source_size": 4,
                        "source_sha256": "a" * 64,
                        "encrypted_sha256": "b" * 64,
                    },
                    {"status": "error", "source_relative_path": "ignored.txt"},
                ],
            }
        ),
        encoding="utf-8",
    )

    payload, records = load_batch_manifest(manifest)

    assert payload["format"] == "fsresource-tree-encryption-batch-v1"
    assert len(records) == 1
    assert records[0]["source_relative_path"] == "nested/file.txt"


def test_load_batch_manifest_rejects_unknown_format(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"format": "unknown", "results": []}), encoding="utf-8")

    with pytest.raises(ValueError, match="Formato"):
        load_batch_manifest(manifest)


def test_load_batch_manifest_rejects_symlink(tmp_path):
    target = tmp_path / "target.json"
    target.write_text(json.dumps({"format": "fsresource-tree-encryption-batch-v1", "results": []}))
    link = tmp_path / "manifest.json"
    try:
        link.symlink_to(target)
    except (NotImplementedError, OSError):
        pytest.skip("Symbolic links are unavailable on this platform")

    with pytest.raises(ValueError, match="enlace simbólico"):
        load_batch_manifest(link)


def test_load_batch_manifest_normalizes_uppercase_sha256(tmp_path):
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
                        "source_sha256": "A" * 64,
                        "encrypted_sha256": "B" * 64,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    _, records = load_batch_manifest(manifest)

    assert records[0]["source_sha256"] == "a" * 64
    assert records[0]["encrypted_sha256"] == "b" * 64
