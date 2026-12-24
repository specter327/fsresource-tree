import pytest

from fsresourcetree import Directory, File, FilesystemProvider


@pytest.mark.parametrize("name", ["../outside.txt", "..", "/etc/passwd", "nested/../../outside"])
def test_provider_rejects_resource_paths_outside_configured_root(tmp_path, name):
    physical_root = tmp_path / "root"
    physical_root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("must remain outside", encoding="utf-8")

    root = Directory("root")
    candidate = File(name, parent=root)

    with FilesystemProvider(physical_root, resource_root=root) as provider:
        with pytest.raises((ValueError, OSError)):
            provider.resolve(candidate)

    assert outside.read_text(encoding="utf-8") == "must remain outside"
    assert not (physical_root / "outside.txt").exists()


def test_provider_rejects_absolute_resource_name_even_when_target_exists(tmp_path):
    physical_root = tmp_path / "root"
    physical_root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")

    root = Directory("root")
    candidate = File(str(outside), parent=root)

    with FilesystemProvider(physical_root, resource_root=root) as provider:
        with pytest.raises((ValueError, OSError)):
            provider.resolve(candidate)

    assert outside.read_text(encoding="utf-8") == "outside"
