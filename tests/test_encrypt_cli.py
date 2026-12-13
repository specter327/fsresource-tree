import pytest

from demos.encrypt import parse_arguments, resolve_target


def test_parse_arguments_accepts_target():
    arguments = parse_arguments(["--target", "/tmp/resources"])

    assert arguments.target == "/tmp/resources"


def test_parse_arguments_leaves_target_optional():
    arguments = parse_arguments([])

    assert arguments.target is None


def test_parse_arguments_rejects_unknown_arguments():
    with pytest.raises(SystemExit) as exc_info:
        parse_arguments(["--unknown"])

    assert exc_info.value.code == 2


def test_resolve_target_returns_absolute_directory(tmp_path):
    target = resolve_target(str(tmp_path))

    assert target == tmp_path.resolve()
    assert target.is_absolute()
    assert target.is_dir()


def test_resolve_target_expands_home_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    target_dir = tmp_path / "resources"
    target_dir.mkdir()

    assert resolve_target("~/resources") == target_dir.resolve()


def test_resolve_target_resolves_symbolic_link(tmp_path):
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link = tmp_path / "linked"

    try:
        link.symlink_to(real_dir, target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("symbolic links are not available on this platform")

    assert resolve_target(str(link)) == real_dir.resolve()


def test_resolve_target_rejects_missing_path(tmp_path):
    with pytest.raises(ValueError, match="no se pudo resolver"):
        resolve_target(str(tmp_path / "missing"))


def test_resolve_target_rejects_regular_file(tmp_path):
    file_path = tmp_path / "resource.txt"
    file_path.write_text("data", encoding="utf-8")

    with pytest.raises(ValueError, match="no es un directorio"):
        resolve_target(str(file_path))


def test_resolve_target_rejects_empty_path():
    with pytest.raises(ValueError, match="no puede estar vacía"):
        resolve_target("   ")
