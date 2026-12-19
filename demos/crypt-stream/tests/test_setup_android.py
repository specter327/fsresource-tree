import runpy
import platform
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace


SETUP_PY = Path(__file__).resolve().parents[1] / "setup.py"


def _stub_build_tools(monkeypatch, captured):
    setuptools = ModuleType("setuptools")
    setuptools.setup = lambda **kwargs: captured.update(kwargs)
    monkeypatch.setitem(sys.modules, "setuptools", setuptools)

    wheel = ModuleType("wheel")
    bdist_wheel_module = ModuleType("wheel.bdist_wheel")

    class StubBdistWheel:
        def __init__(self, distribution=None):
            self.distribution = distribution
            self.root_is_pure = True

        def finalize_options(self):
            pass

        def get_tag(self):
            return "py3", "none", "android_24_arm64_v8a"

    bdist_wheel_module.bdist_wheel = StubBdistWheel
    wheel.bdist_wheel = bdist_wheel_module
    monkeypatch.setitem(sys.modules, "wheel", wheel)
    monkeypatch.setitem(sys.modules, "wheel.bdist_wheel", bdist_wheel_module)


def test_setup_builds_platform_specific_wheel_on_legacy_android(monkeypatch):
    captured = {}
    _stub_build_tools(monkeypatch, captured)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "getandroidapilevel", lambda: 35, raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Linux")

    runpy.run_path(str(SETUP_PY), run_name="__main__")

    assert captured["install_requires"] == []
    wheel_class = captured["cmdclass"]["bdist_wheel"]
    wheel_builder = wheel_class(None)
    wheel_builder.finalize_options()
    assert wheel_builder.root_is_pure is False
    assert wheel_builder.get_tag() == ("py3", "none", "android_24_arm64_v8a")


def test_setup_builds_platform_specific_wheel_when_platform_reports_android(monkeypatch):
    captured = {}
    _stub_build_tools(monkeypatch, captured)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(sys, "getandroidapilevel", raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Android")

    runpy.run_path(str(SETUP_PY), run_name="__main__")

    assert captured["install_requires"] == []
    assert "bdist_wheel" in captured["cmdclass"]


def test_setup_keeps_pynacl_dependency_on_desktop_linux(monkeypatch):
    captured = {}
    _stub_build_tools(monkeypatch, captured)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(sys, "getandroidapilevel", raising=False)
    monkeypatch.setattr(platform, "system", lambda: "Linux")

    runpy.run_path(str(SETUP_PY), run_name="__main__")

    assert captured["install_requires"] == ["PyNaCl>=1.5.0"]
    assert captured["cmdclass"] == {}
