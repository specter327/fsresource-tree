import io
from pathlib import Path
from types import SimpleNamespace

from demos import rware


class TTYBuffer(io.StringIO):
    def isatty(self):
        return True


def test_format_duration_keeps_hours_above_one_day():
    assert rware.format_duration(3661) == "01:01:01"
    assert rware.format_duration(90061) == "25:01:01"
    assert rware.format_duration(-1) == "00:00:00"


def test_progress_color_thresholds():
    assert rware.progress_color(0) == "31;1"
    assert rware.progress_color(25) == "31;1"
    assert rware.progress_color(25.01) == "33;1"
    assert rware.progress_color(50) == "33;1"
    assert rware.progress_color(50.01) == "32;1"
    assert rware.progress_color(100) == "32;1"


def test_non_tty_updates_are_silent_and_finish_emits_summary(tmp_path):
    stream = io.StringIO()
    display = rware.ProgressDisplay(
        identified=5,
        selected=3,
        total_bytes=1024,
        encoded_key="dGVzdA==",
        operation="encrypt",
        target=tmp_path,
        logfile=tmp_path / "rware.log",
        stream=stream,
    )

    display.update(1, 1, 0, 512, 0, tmp_path / "one.txt", 512, 1.0)
    assert stream.getvalue() == ""

    display.finish("COMPLETED")
    output = stream.getvalue()
    assert "RWARE COMPLETED" in output
    assert "PROC 1/3" in output
    assert "OK 1" in output
    assert "ERR 0" in output


def test_tty_dashboard_redraws_in_place_and_restores_cursor(monkeypatch, tmp_path):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(
        rware,
        "_get_terminal_size",
        lambda fallback: SimpleNamespace(columns=90, lines=30),
    )
    stream = TTYBuffer()
    current_file = tmp_path / "document-ñ-😀.pdf"
    display = rware.ProgressDisplay(
        identified=4,
        selected=2,
        total_bytes=2048,
        encoded_key="dGVzdC1rZXk=",
        operation="decrypt",
        target=tmp_path,
        logfile=tmp_path / "rware.log",
        stream=stream,
    )

    display.update(1, 1, 0, 1024, 0, current_file, 1024, 60.0)
    first_render = stream.getvalue()
    display.update(2, 2, 0, 2048, 0, current_file, 1024, 120.0)
    display.finish("COMPLETED")

    output = stream.getvalue()
    assert "\x1b[?25l" in output
    assert "\x1b[17A" in output
    assert "\x1b[2J\x1b[H" in output
    assert "\x1b[?25h" in output
    assert output.count("\x1b[?25l") == 1
    assert "\x1b[33;1m" in first_render
    assert "\x1b[32;1m" in output
    assert "CUR FILE" in output
    assert "KEY (B64)" in output
    assert "OP: DECRYPT" in output
    assert "TARGET:" in output
    assert "ETA: 00:01:00" in first_render
    assert "EST TOTAL: 00:02:00" in first_render
    assert not display._cursor_hidden


def test_dashboard_rows_fit_current_terminal_width(monkeypatch, tmp_path):
    monkeypatch.setattr(
        rware,
        "_get_terminal_size",
        lambda fallback: SimpleNamespace(columns=72, lines=24),
    )
    display = rware.ProgressDisplay(
        identified=20,
        selected=10,
        total_bytes=1000000,
        encoded_key="dGVzdA==",
        operation="encrypt",
        target=tmp_path / "target",
        logfile=tmp_path / "rware.log",
        stream=TTYBuffer(),
    )
    rows = display._render()

    assert rows
    assert all(rware._visible_width(row) == 72 for row in rows)

def test_tty_dashboard_clears_viewport_when_terminal_geometry_changes(monkeypatch, tmp_path):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    geometry = {"columns": 90, "lines": 30}
    monkeypatch.setattr(
        rware,
        "_get_terminal_size",
        lambda fallback: SimpleNamespace(**geometry),
    )
    stream = TTYBuffer()
    display = rware.ProgressDisplay(
        identified=4,
        selected=2,
        total_bytes=2048,
        encoded_key="dGVzdC1rZXk=",
        operation="encrypt",
        target=tmp_path,
        logfile=tmp_path / "rware.log",
        stream=stream,
    )

    display.update(1, 1, 0, 1024, 0, tmp_path / "one.txt", 1024, 1.0)
    geometry.update(columns=48, lines=14)
    display.update(2, 2, 0, 2048, 0, tmp_path / "two.txt", 1024, 2.0)
    output = stream.getvalue()

    assert "\x1b[2J\x1b[H" in output
    assert display._last_terminal_size == (48, 14)
    assert display._last_line_count == 17
    assert "\x1b[97;44;1m" in output
    assert "\x1b[32;1m" in output
    assert "\x1b[31;1m" in output

    display.close()




def test_web_flag_is_parsed_without_changing_cli_defaults():
    arguments = rware.parse_arguments(["--web"])

    assert arguments.interface == "web"
    assert rware.parse_arguments([]).interface == "cli"
    assert arguments.target is None
    assert arguments.operation is None
    assert arguments.logfile is None
    assert arguments.key is None

def test_terminal_geometry_patch_does_not_mutate_shared_shutil(monkeypatch):
    original = rware.shutil.get_terminal_size
    monkeypatch.setattr(
        rware,
        "_get_terminal_size",
        lambda fallback=(80, 24): SimpleNamespace(columns=72, lines=24),
    )

    assert rware._get_terminal_size().columns == 72
    assert rware.shutil.get_terminal_size is original

