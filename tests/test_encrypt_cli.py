import hashlib

import pytest
from pathlib import Path

from demos.rware import explore_target, is_managed_key, main, parse_arguments, print_progress, resolve_target, sha256_file


def test_parse_arguments_accepts_target():
    arguments = parse_arguments(["--target", "/tmp/resources"])

    assert arguments.target == "/tmp/resources"


def test_parse_arguments_accepts_operation_and_key():
    arguments = parse_arguments([
        "--operation", "decrypt",
        "--key", "YWJj",
    ])

    assert arguments.operation == "decrypt"
    assert arguments.key == "YWJj"


def test_parse_arguments_leaves_target_optional():
    arguments = parse_arguments([])

    assert arguments.target is None
    assert arguments.operation is None
    assert arguments.logfile is None
    assert arguments.key is None


def test_parse_arguments_uses_sys_argv_by_default(monkeypatch):
    monkeypatch.setattr(
        "sys.argv",
        ["rware.py", "--target", "/tmp/resources", "--operation", "encrypt"],
    )

    arguments = parse_arguments()
    assert arguments.target == "/tmp/resources"
    assert arguments.operation == "encrypt"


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
    # pathlib uses HOME on POSIX and USERPROFILE on Windows.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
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
    with pytest.raises(ValueError, match="could not resolve target"):
        resolve_target(str(tmp_path / "missing"))


def test_resolve_target_rejects_regular_file(tmp_path):
    file_path = tmp_path / "resource.txt"
    file_path.write_text("data", encoding="utf-8")

    with pytest.raises(ValueError, match="target is not a directory"):
        resolve_target(str(file_path))


def test_resolve_target_rejects_empty_path():
    with pytest.raises(ValueError, match="target directory cannot be empty"):
        resolve_target("   ")


def test_explore_target_returns_absolute_file_and_directory_paths(tmp_path):
    target = tmp_path / "target"
    nested = target / "nested"
    nested.mkdir(parents=True)
    file_path = nested / "resource.txt"
    file_path.write_text("data", encoding="utf-8")
    root_file = target / "root.txt"
    root_file.write_text("root", encoding="utf-8")

    files, directories = explore_target(target)

    assert isinstance(files, list)
    assert isinstance(directories, list)
    assert set(files) == {file_path.resolve(), root_file.resolve()}
    assert set(directories) == {target.resolve(), nested.resolve()}
    assert all(path.is_absolute() for path in files + directories)


def test_explore_target_accepts_but_does_not_follow_directory_symlinks(tmp_path):
    target = tmp_path / "target"
    nested = target / "nested"
    nested.mkdir(parents=True)
    file_path = nested / "resource.txt"
    file_path.write_text("data", encoding="utf-8")
    link = target / "nested-link"

    try:
        link.symlink_to(nested, target_is_directory=True)
    except (NotImplementedError, OSError):
        pytest.skip("symbolic links are not available on this platform")

    files, directories = explore_target(target)

    assert files == [file_path.resolve()]
    assert set(directories) == {target.resolve(), nested.resolve()}
    assert link not in directories


def test_sha256_file_matches_hashlib(tmp_path):
    file_path = tmp_path / "resource.bin"
    content = b"SHA-256 integrity check" * 100
    file_path.write_bytes(content)

    assert sha256_file(file_path) == hashlib.sha256(content).hexdigest()


def test_is_managed_key_identifies_rware_key_files(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    key_directory = tmp_path / ".config" / "rware" / "keys"
    key_directory.mkdir(parents=True)
    key_file = key_directory / "generated.key"
    key_file.write_text("encoded-key", encoding="ascii")
    other_file = tmp_path / "resource.txt"
    other_file.write_text("data", encoding="utf-8")

    assert is_managed_key(key_file)
    assert not is_managed_key(other_file)



def test_print_progress_updates_in_place_and_uses_colors(monkeypatch):
    class Terminal:
        def __init__(self, interactive):
            self.interactive = interactive
            self.output = ""

        def isatty(self):
            return self.interactive

        def write(self, value):
            self.output += value

        def flush(self):
            pass

    terminal = Terminal(interactive=True)
    print_progress(1, 2, stream=terminal)
    print_progress(2, 2, stream=terminal)

    assert terminal.output.count("\r") == 2
    assert terminal.output.endswith("\n")
    assert "\033[" in terminal.output
    assert "50.00%" in terminal.output
    assert "100.00%" in terminal.output

    redirected = Terminal(interactive=False)
    print_progress(1, 2, stream=redirected)
    assert "\033[" not in redirected.output
    assert "\r" in redirected.output



def test_main_requests_target_and_operation_when_arguments_are_missing(
    monkeypatch, tmp_path, capsys
):
    values = iter([str(tmp_path), "encrypt"])
    monkeypatch.setattr("builtins.input", lambda _: next(values))

    assert main([]) == 0
    output = capsys.readouterr().out
    assert output == "RWARE COMPLETED: PROC 0/0 | OK 0 | ERR 0 | DATA 0.00 MB\n"


def test_main_uses_target_and_operation_arguments_without_prompting(
    monkeypatch, tmp_path, capsys
):
    def unexpected_prompt(_):
        pytest.fail("input() must not be called when arguments are supplied")

    monkeypatch.setattr("builtins.input", unexpected_prompt)

    assert main([
        "--target", str(tmp_path),
        "--operation", "encrypt",
    ]) == 0
    assert capsys.readouterr().out == "RWARE COMPLETED: PROC 0/0 | OK 0 | ERR 0 | DATA 0.00 MB\n"


def test_main_encrypts_and_decrypts_using_generated_base64_key(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("HOME", str(tmp_path))
    target = tmp_path / "target"
    target.mkdir()
    original = target / "resource.txt"
    original_content = b"resource content for encryption and decryption"
    original.write_bytes(original_content)

    assert main([
        "--target", str(target),
        "--operation", "encrypt",
    ]) == 0

    encrypted = target / "resource.txt.fscrypt"
    assert encrypted.is_file()
    assert not original.exists()

    output = capsys.readouterr().out
    key_line = next(
        line for line in output.splitlines()
        if line.startswith("Base64 key: ")
    )
    encoded_key = key_line.split(": ", 1)[1]

    assert main([
        "--target", str(target),
        "--operation", "decrypt",
        "--key", encoded_key,
    ]) == 0

    assert original.read_bytes() == original_content
    assert not encrypted.exists()


def test_main_rejects_empty_interactive_target(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: " ")

    with pytest.raises(SystemExit) as exc_info:
        main([])

    assert exc_info.value.code == 2



def test_main_appends_log_and_excludes_it_from_encryption_and_decryption(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("HOME", str(tmp_path))
    target = tmp_path / "target"
    target.mkdir()
    original = target / "resource.txt"
    original_content = b"resource content for operation logging"
    original.write_bytes(original_content)
    logfile = target / "operation.log"
    logfile.write_text("previous record\n", encoding="utf-8")

    assert main([
        "--target", str(target),
        "--operation", "encrypt",
        "--logfile", str(logfile),
    ]) == 0

    encrypted = target / "resource.txt.fscrypt"
    assert encrypted.is_file()
    assert original_content != encrypted.read_bytes()
    encrypt_log = logfile.read_text(encoding="utf-8")
    assert encrypt_log.startswith("previous record\n")
    assert "Operación: encrypt" in encrypt_log
    assert "Clave Base64: " in encrypt_log
    assert "FILE_SIZE_BYTES: " in encrypt_log
    assert "FILE_BYTES_PROCESSED: " in encrypt_log
    assert "FILE_DURATION_SECONDS: " in encrypt_log
    assert "PROGRESS_SNAPSHOT: " in encrypt_log
    assert "TOTAL_BYTES_PROCESSED: " in encrypt_log
    assert "TOTAL_MB_PENDING: 0.000000" in encrypt_log
    assert "OPERATION_STATUS: COMPLETED" in encrypt_log
    assert "SHA-256 antes del cifrado: " in encrypt_log
    assert "SHA-256 después del cifrado: " in encrypt_log
    original_hash = hashlib.sha256(original_content).hexdigest()
    assert f"SHA-256 antes del cifrado: {original_hash}" in encrypt_log
    encrypted_hash = hashlib.sha256(encrypted.read_bytes()).hexdigest()
    assert f"SHA-256 después del cifrado: {encrypted_hash}" in encrypt_log
    assert str(logfile.resolve()) not in encrypt_log.split("Archivo seleccionado: ")

    output = capsys.readouterr().out
    encoded_key = next(
        line.split(": ", 1)[1]
        for line in output.splitlines()
        if line.startswith("Base64 key: ")
    )

    assert main([
        "--target", str(target),
        "--operation", "decrypt",
        "--key", encoded_key,
        "--logfile", str(logfile),
    ]) == 0

    assert original.read_bytes() == original_content
    assert not encrypted.exists()
    decrypt_log = logfile.read_text(encoding="utf-8")
    assert decrypt_log.count("Inicio de operación") == 2
    assert "Operación: decrypt" in decrypt_log
    assert "SHA-256 antes del descifrado: " in decrypt_log
    assert "SHA-256 después del descifrado: " in decrypt_log
    assert f"SHA-256 antes del descifrado: {encrypted_hash}" in decrypt_log
    assert f"SHA-256 después del descifrado: {original_hash}" in decrypt_log
    assert "Archivos procesados correctamente: 1" in decrypt_log
    assert "Errores: 0" in decrypt_log
