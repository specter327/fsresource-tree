from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def run(command: list[str], *, cwd: Path) -> None:
    print("+", subprocess.list2cmdline(command), flush=True)
    result = subprocess.run(
        command,
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    if result.returncode:
        raise SystemExit(
            f"Command failed with exit code {result.returncode}: "
            f"{subprocess.list2cmdline(command)}"
        )


def main() -> None:
    smoke_dir = Path(__file__).resolve().parent
    project_root = smoke_dir.parents[2]
    app = smoke_dir / "app.py"
    executable_suffix = ".exe" if os.name == "nt" else ""

    with tempfile.TemporaryDirectory(prefix="crypt-stream-pyinstaller-build-") as raw:
        root = Path(raw)

        for mode in ("onedir", "onefile"):
            name = f"crypt_stream_smoke_{mode}"
            dist_path = root / f"dist-{mode}"
            work_path = root / f"work-{mode}"
            spec_path = root / f"spec-{mode}"

            command = [
                sys.executable,
                "-m",
                "PyInstaller",
                "--clean",
                "--noconfirm",
                f"--{mode}",
                "--name",
                name,
                "--distpath",
                str(dist_path),
                "--workpath",
                str(work_path),
                "--specpath",
                str(spec_path),
                str(app),
            ]
            run(command, cwd=project_root)

            if mode == "onedir":
                executable = dist_path / name / f"{name}{executable_suffix}"
            else:
                executable = dist_path / f"{name}{executable_suffix}"

            if not executable.is_file():
                raise SystemExit(f"Expected frozen executable was not created: {executable}")

            run([str(executable)], cwd=project_root)

    print("ALL_PYINSTALLER_SMOKE_TESTS_PASSED")


if __name__ == "__main__":
    main()
