from pathlib import Path

from demos.encryptresources_batch import (
    discover_regular_files,
    is_within,
    paths_overlap,
)


def test_discover_regular_files_recursively_and_preserve_unicode_names(tmp_path):
    source = tmp_path / "source"
    nested = source / "nested"
    nested.mkdir(parents=True)
    first = source / "empty.txt"
    second = nested / "archivo con espacios ñ.bin"
    first.write_bytes(b"")
    second.write_bytes(b"\x00\x01payload")

    files, errors = discover_regular_files(source)

    assert errors == []
    assert files == [first, second]


def test_discover_regular_files_does_not_follow_symbolic_links(tmp_path):
    source = tmp_path / "source"
    outside = tmp_path / "outside"
    source.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("outside", encoding="utf-8")
    (source / "inside.txt").write_text("inside", encoding="utf-8")

    try:
        (source / "linked-file").symlink_to(outside / "secret.txt")
        (source / "linked-directory").symlink_to(outside, target_is_directory=True)
    except (NotImplementedError, OSError):
        return

    files, errors = discover_regular_files(source)

    assert errors == []
    assert files == [source / "inside.txt"]


def test_paths_overlap_detects_equal_and_nested_paths(tmp_path):
    root = tmp_path / "root"
    child = root / "child"
    sibling = tmp_path / "sibling"

    assert paths_overlap(root, root)
    assert paths_overlap(child, root)
    assert paths_overlap(root, child)
    assert not paths_overlap(root, sibling)


def test_is_within_is_path_component_aware(tmp_path):
    root = tmp_path / "data"
    sibling = tmp_path / "database"

    assert is_within(root / "file.txt", root)
    assert not is_within(sibling, root)
