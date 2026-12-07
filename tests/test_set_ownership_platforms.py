"""Platform gating for descriptor-bound ownership mutation."""

import os
import sys

import pytest

from fsresourcetree import Directory, UnsupportedOperationError
from fsresourcetree.providers import FilesystemProvider


@pytest.mark.skipif(
    sys.platform not in {"linux", "android"},
    reason="Termux provider gating is relevant only to Linux/Android runtimes",
)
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
