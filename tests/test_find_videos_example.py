from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def run_example(directory: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    script = Path(__file__).resolve().parents[1] / "examples" / "find_videos.py"
    return subprocess.run(
        [sys.executable, str(script), str(directory), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def test_find_videos_scans_recursively_and_filters_case_insensitive_extensions(
    tmp_path: Path,
) -> None:
    nested = tmp_path / "nested"
    nested.mkdir()
    videos = (
        tmp_path / "clip.mp4",
        nested / "movie.MKV",
        nested / "recording.webm",
    )
    for video in videos:
        video.write_bytes(b"")
    (nested / "notes.txt").write_text("not a video", encoding="utf-8")
    (nested / "image.mp4.txt").write_text("not a video", encoding="utf-8")

    completed = run_example(tmp_path)

    assert completed.returncode == 0, completed.stderr
    output = completed.stdout.splitlines()
    assert {Path(item).name for item in output} == {
        "clip.mp4",
        "movie.MKV",
        "recording.webm",
    }
    assert "videos=3" in completed.stderr
    assert "completed=True" in completed.stderr


def test_find_videos_accepts_custom_extensions_and_shallow_exploration(
    tmp_path: Path,
) -> None:
    nested = tmp_path / "nested"
    nested.mkdir()
    (tmp_path / "clip.avi").write_bytes(b"")
    (tmp_path / "clip.mp4").write_bytes(b"")
    (nested / "nested.mp4").write_bytes(b"")

    completed = run_example(tmp_path, "--extensions", ".AVI", "--shallow")

    assert completed.returncode == 0, completed.stderr
    assert [Path(item).name for item in completed.stdout.splitlines()] == ["clip.avi"]
    assert "videos=1" in completed.stderr


def test_find_videos_rejects_empty_extension_filter(tmp_path: Path) -> None:
    completed = run_example(tmp_path, "--extensions", ", ,")

    assert completed.returncode == 2
    assert "extension" in completed.stderr
