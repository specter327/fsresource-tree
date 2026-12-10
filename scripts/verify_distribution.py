"""Install each built filesystem artifact with the pinned core in isolation."""

from __future__ import annotations

import argparse
import glob
import os
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib
import venv


def python_in(environment: Path) -> Path:
    executable = "python.exe" if os.name == "nt" else "python"
    scripts = "Scripts" if os.name == "nt" else "bin"
    return environment / scripts / executable


def source_version() -> str:
    source = Path("fsresourcetree/__init__.py").read_text(encoding="utf-8")
    matches = re.findall(r'^__version__ = "([^"]+)"
    metadata = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    if "version" not in metadata.get("project", {}).get("dynamic", []):
        raise SystemExit("pyproject.toml must declare a dynamic version")
    version_source = (
        metadata.get("tool", {})
        .get("setuptools", {})
        .get("dynamic", {})
        .get("version", {})
        .get("attr")
    )
    if version_source != "fsresourcetree.__version__":
        raise SystemExit(
            "pyproject.toml version source must be fsresourcetree.__version__"
        )
    return matches[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--core-wheel", required=True)
    args = parser.parse_args()
    expected_version = source_version()

    artifacts = sorted(glob.glob("dist/*.whl") + glob.glob("dist/*.tar.gz"))
    if len(artifacts) != 2:
        raise SystemExit(f"expected exactly one wheel and one sdist, got: {artifacts}")
    if sum(path.endswith(".whl") for path in artifacts) != 1:
        raise SystemExit(f"expected exactly one wheel, got: {artifacts}")
    if sum(path.endswith(".tar.gz") for path in artifacts) != 1:
        raise SystemExit(f"expected exactly one sdist, got: {artifacts}")

    for artifact in artifacts:
        with tempfile.TemporaryDirectory(prefix="fsresource-distribution-smoke-") as temporary:
            root = Path(temporary)
            environment = root / "venv"
            venv.EnvBuilder(with_pip=True).create(environment)
            python = python_in(environment)
            subprocess.check_call([str(python), "-m", "pip", "install", args.core_wheel])
            subprocess.check_call([str(python), "-m", "pip", "install", "--no-deps", artifact])
            code = (
                "from importlib import metadata; import fsresourcetree as package; "
                f"assert metadata.version('fsresource-tree') == {expected_version!r}; "
                "from fsresourcetree import Directory, File, FSResourceTree, SpecialEntry, SpecialEntryKind, MountBoundary, filesystem_to_dict; "
                "root = Directory('root'); File('sample', extension='txt', parent=root); "
                "tree = FSResourceTree(roots=[root]); "
                "assert isinstance(FSResourceTree.from_dict(tree.to_dict()), FSResourceTree); "
                "assert package.__file__ is not None and ('site-packages' in package.__file__ or 'dist-packages' in package.__file__); "
                "print(package.__file__)"
            )
            result = subprocess.run(
                [str(python), "-c", code],
                cwd=root,
                check=True,
                text=True,
                capture_output=True,
            )
            print(f"PASS {Path(artifact).name}: {result.stdout.strip()}")


if __name__ == "__main__":
    main()
, source, re.MULTILINE)
    if len(matches) != 1:
        raise SystemExit(
            f"expected exactly one package version declaration, found {len(matches)}"
        )

    metadata = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    if "version" not in metadata.get("project", {}).get("dynamic", []):
        raise SystemExit("pyproject.toml must declare a dynamic version")
    version_source = (
        metadata.get("tool", {})
        .get("setuptools", {})
        .get("dynamic", {})
        .get("version", {})
        .get("attr")
    )
    if version_source != "fsresourcetree.__version__":
        raise SystemExit(
            "pyproject.toml version source must be fsresourcetree.__version__"
        )
    return match.group(1)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--core-wheel", required=True)
    args = parser.parse_args()
    expected_version = source_version()

    artifacts = sorted(glob.glob("dist/*.whl") + glob.glob("dist/*.tar.gz"))
    if len(artifacts) != 2:
        raise SystemExit(f"expected exactly one wheel and one sdist, got: {artifacts}")
    if sum(path.endswith(".whl") for path in artifacts) != 1:
        raise SystemExit(f"expected exactly one wheel, got: {artifacts}")
    if sum(path.endswith(".tar.gz") for path in artifacts) != 1:
        raise SystemExit(f"expected exactly one sdist, got: {artifacts}")

    for artifact in artifacts:
        with tempfile.TemporaryDirectory(prefix="fsresource-distribution-smoke-") as temporary:
            root = Path(temporary)
            environment = root / "venv"
            venv.EnvBuilder(with_pip=True).create(environment)
            python = python_in(environment)
            subprocess.check_call([str(python), "-m", "pip", "install", args.core_wheel])
            subprocess.check_call([str(python), "-m", "pip", "install", "--no-deps", artifact])
            code = (
                "from importlib import metadata; import fsresourcetree as package; "
                f"assert metadata.version('fsresource-tree') == {expected_version!r}; "
                "from fsresourcetree import Directory, File, FSResourceTree, SpecialEntry, SpecialEntryKind, MountBoundary, filesystem_to_dict; "
                "root = Directory('root'); File('sample', extension='txt', parent=root); "
                "tree = FSResourceTree(roots=[root]); "
                "assert isinstance(FSResourceTree.from_dict(tree.to_dict()), FSResourceTree); "
                "assert package.__file__ is not None and ('site-packages' in package.__file__ or 'dist-packages' in package.__file__); "
                "print(package.__file__)"
            )
            result = subprocess.run(
                [str(python), "-c", code],
                cwd=root,
                check=True,
                text=True,
                capture_output=True,
            )
            print(f"PASS {Path(artifact).name}: {result.stdout.strip()}")


if __name__ == "__main__":
    main()
