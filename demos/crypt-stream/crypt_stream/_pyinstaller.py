"""PyInstaller hook discovery for crypt-stream."""

from pathlib import Path


def get_hook_dirs() -> list[str]:
    """Return the directory containing crypt-stream's PyInstaller hooks."""

    return [str(Path(__file__).with_name("hooks"))]
