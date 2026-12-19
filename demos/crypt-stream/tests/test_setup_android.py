import runpy
import sys
from pathlib import Path

import setuptools


SETUP_PY = Path(__file__).resolve().parents[1] / "setup.py"


def test_setup_does_not_install_pynacl_on_legacy_android(monkeypatch):
    captured = {}
    monkeypatch.setattr(setuptools, "setup", lambda **kwargs: captured.update(kwargs))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "getandroidapilevel", lambda: 35, raising=False)

    runpy.run_path(str(SETUP_PY), run_name="__main__")

    assert captured["install_requires"] == []


def test_setup_keeps_pynacl_dependency_on_desktop_linux(monkeypatch):
    captured = {}
    monkeypatch.setattr(setuptools, "setup", lambda **kwargs: captured.update(kwargs))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(sys, "getandroidapilevel", raising=False)

    runpy.run_path(str(SETUP_PY), run_name="__main__")

    assert captured["install_requires"] == ["PyNaCl>=1.5.0"]
