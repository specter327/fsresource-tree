import runpy
import platform
import sys
from pathlib import Path
from types import SimpleNamespace


SETUP_PY = Path(__file__).resolve().parents[1] / "setup.py"


def _stub_setuptools(monkeypatch, captured):
    monkeypatch.setitem(
        sys.modules,
        "setuptools",
        SimpleNamespace(setup=lambda **kwargs: captured.update(kwargs)),
    )


def test_setup_does_not_install_pynacl_on_legacy_android(monkeypatch):
    captured = {}
    _stub_setuptools(monkeypatch, captured)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "getandroidapilevel", lambda: 35, raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Linux")

    runpy.run_path(str(SETUP_PY), run_name="__main__")

    assert captured["install_requires"] == []


def test_setup_detects_android_platform_system(monkeypatch):
    captured = {}
    _stub_setuptools(monkeypatch, captured)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(sys, "getandroidapilevel", raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Android")

    runpy.run_path(str(SETUP_PY), run_name="__main__")

    assert captured["install_requires"] == []


def test_setup_keeps_pynacl_dependency_on_desktop_linux(monkeypatch):
    captured = {}
    _stub_setuptools(monkeypatch, captured)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(sys, "getandroidapilevel", raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Linux")

    runpy.run_path(str(SETUP_PY), run_name="__main__")

    assert captured["install_requires"] == ["PyNaCl>=1.5.0"]
