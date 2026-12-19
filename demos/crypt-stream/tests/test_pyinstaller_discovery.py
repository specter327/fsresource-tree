from pathlib import Path

from crypt_stream._pyinstaller import get_hook_dirs


def test_pyinstaller_hook_directory_is_registered():
    hook_dirs = get_hook_dirs()

    assert len(hook_dirs) == 1
    hook_dir = Path(hook_dirs[0])
    assert hook_dir.is_dir()
    assert (hook_dir / "hook-crypt_stream.py").is_file()
