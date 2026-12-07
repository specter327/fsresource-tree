"""Termux-specific capability contract for POSIX ownership mutation."""

import os

import pytest

from fsresourcetree import Directory, UnsupportedOperationError
from fsresourcetree.providers import FilesystemProvider


def test_termux_runtime_never_advertises_set_ownership(tmp_path, monkeypatch):
    monkeypatch.setenv("TERMUX_VERSION", "test")
    root_path = tmp_path / "sandbox"
    root_path.mkdir()
    root = Directory("root")
    provider = FilesystemProvider(root_path, resource_root=root)
    try:
        assert provider.capabilities.platform == "termux"
        assert "set_ownership" not in provider.capabilities.operations
        with pytest.raises(UnsupportedOperationError):
            root.set_ownership(None, os.getgid())
    finally:
        provider.close()
