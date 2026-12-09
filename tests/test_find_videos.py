from __future__ import annotations

from pathlib import Path
import subprocess
import sys


SCRIPT = Path(__file__).resolve().parents[1] / "examples" / "find_videos.py"


def run_example(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def test_find_videos_recursively_filters_case_insensitive_extensions(tmp_path) -> None:
    nested = tmp_path / "nested"
    nested.mkdir()
    (tmp_path / "movie.MP4").touch()
    (tmp_path / "readme.txt").touch()
    (nested / "clip.mKv").touch()

    result = run_example(str(tmp_path))

    assert result.returncode == 0, result.stderr
    assert "movie.MP4" in result.stdout
    assert "clip.mKv" in result.stdout
    assert str(tmp_path / "movie.MP4") in result.stdout
    assert str(nested / "clip.mKv") in result.stdout
    assert "readme.txt" not in result.stdout
    assert "videos=2" in result.stderr
    assert "completed=True" in result.stderr


def test_find_videos_custom_extensions_and_shallow_exploration(tmp_path) -> None:
    nested = tmp_path / "nested"
    nested.mkdir()
    (tmp_path / "movie.mp4").touch()
    (tmp_path / "clip.webm").touch()
    (nested / "archive.mkv").touch()

    result = run_example(
        str(tmp_path),
        "--extensions",
        ".WEBM,mp4",
        "--shallow",
    )

    assert result.returncode == 0, result.stderr
    assert "movie.mp4" in result.stdout
    assert "clip.webm" in result.stdout
    assert "archive.mkv" not in result.stdout
    assert "videos=2" in result.stderr


def test_find_videos_rejects_empty_extension_items(tmp_path) -> None:
    result = run_example(str(tmp_path), "--extensions", "mp4,,mkv")

    assert result.returncode == 2
    assert "non-empty" in result.stderr
    assert "Traceback" not in result.stderr


def test_find_videos_rejects_empty_extension_filter(tmp_path) -> None:
    result = run_example(str(tmp_path), "--extensions", "")

    assert result.returncode == 2
    assert "non-empty" in result.stderr
    assert "Traceback" not in result.stderr


def test_find_videos_can_explicitly_follow_a_symbolic_link_root(tmp_path) -> None:
    target = tmp_path / "shared"
    target.mkdir()
    (target / "recording.mp4").touch()
    link = tmp_path / "shared-link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (NotImplementedError, OSError) as error:
        import pytest
        pytest.skip(f"symbolic-link creation is unavailable: {error}")

    result = run_example(str(link), "--follow-root-symlink")

    assert result.returncode == 0, result.stderr
    assert "recording.mp4" in result.stdout
    assert "videos=1" in result.stderr
