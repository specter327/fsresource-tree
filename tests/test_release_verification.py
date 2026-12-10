from pathlib import Path
import runpy

import fsresourcetree as fs


def test_distribution_verifier_uses_the_single_dynamic_version_source():
    verifier = runpy.run_path(
        str(Path(__file__).parents[1] / "scripts" / "verify_distribution.py")
    )
    assert verifier["source_version"]() == fs.__version__



def test_distribution_verifier_rejects_duplicate_version_declarations(tmp_path, monkeypatch):
    package = tmp_path / "fsresourcetree"
    package.mkdir()
    (package / "__init__.py").write_text(
        '__version__ = "0.4.0"\\n__version__ = "0.4.1"\\n',
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\\ndynamic = ["version"]\\n'
        '[tool.setuptools.dynamic.version]\\nattr = "fsresourcetree.__version__"\\n',
        encoding="utf-8",
    )
    verifier = runpy.run_path(
        str(Path(__file__).parents[1] / "scripts" / "verify_distribution.py")
    )
    monkeypatch.chdir(tmp_path)
    import pytest

    with pytest.raises(SystemExit, match="exactly one package version declaration"):
        verifier["source_version"]()
