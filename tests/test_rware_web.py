import asyncio
import json
from pathlib import Path
from urllib.parse import quote, urlsplit

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

from demos import rware as web


def _request(method, target, *, token=True, host="127.0.0.1", body=None):
    parsed = urlsplit(target)
    raw_body = b"" if body is None else json.dumps(body).encode("utf-8")
    headers = [(b"host", host.encode("ascii"))]
    if token:
        headers.append((b"x-rware-token", web._TOKEN.encode("ascii")))
    if body is not None:
        headers.append((b"content-type", b"application/json"))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": parsed.path,
        "raw_path": parsed.path.encode("ascii"),
        "query_string": parsed.query.encode("ascii"),
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8000),
    }
    messages = []
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {
                "type": "http.request",
                "body": raw_body,
                "more_body": False,
            }
        await asyncio.Event().wait()

    async def send(message):
        messages.append(message)

    asyncio.run(web.app(scope, receive, send))
    response_start = next(item for item in messages if item["type"] == "http.response.start")
    response_body = b"".join(
        item.get("body", b"")
        for item in messages
        if item["type"] == "http.response.body"
    )
    return response_start["status"], response_body


@pytest.fixture(autouse=True)
def reset_web_state(monkeypatch):
    with web._STATE_LOCK:
        web._STATE.clear()
        web._STATE.update({
            "status": "IDLE",
            "processed": 0,
            "selected": 0,
            "identified": 0,
            "successful": 0,
            "failed": 0,
            "processed_bytes": 0,
            "failed_bytes": 0,
            "current_file": None,
            "current_file_size": None,
            "elapsed_seconds": 0.0,
            "operation": None,
            "target": None,
            "logfile": None,
            "key": None,
            "exit_code": None,
            "error": None,
        })
    monkeypatch.setattr(web, "_WORKER", None)


def test_index_serves_interface_without_webgui_label_and_embeds_session_token():
    status, body = _request("GET", "/")

    assert status == 200
    assert b"RWARE" in body
    assert b"WebGUI" not in body
    assert b"rware-operacion-" in body
    assert web._TOKEN.encode("ascii") in body


def test_api_requires_local_session_token():
    status, body = _request("GET", "/api/status", token=False)

    assert status == 403
    assert json.loads(body)["detail"] == "Invalid local session token"


def test_api_rejects_non_loopback_host():
    status, body = _request("GET", "/api/status", host="example.com")

    assert status == 403
    assert json.loads(body)["detail"] == "Local access only"


def test_status_endpoint_exposes_initial_snapshot():
    status, body = _request("GET", "/api/status")

    payload = json.loads(body)
    assert status == 200
    assert payload["status"] == "IDLE"
    assert payload["percentage"] == 0.0
    assert payload["pending_bytes"] == 0
    assert payload["eta_seconds"] is None
    assert payload["key"] is None


def test_browse_lists_only_child_directories(tmp_path):
    (tmp_path / "alpha").mkdir()
    (tmp_path / "Beta").mkdir()
    (tmp_path / "document.txt").write_text("not a directory", encoding="utf-8")

    status, body = _request("GET", f"/api/browse?path={quote(str(tmp_path), safe='/')}")

    payload = json.loads(body)
    assert status == 200
    assert payload["path"] == str(tmp_path.resolve())
    assert payload["home"] == str(Path.home())
    assert [entry["name"] for entry in payload["directories"]] == ["alpha", "Beta"]
    assert all(entry["type"] == "directory" for entry in payload["directories"])


def test_browse_rejects_nonexistent_path(tmp_path):
    missing = tmp_path / "missing"
    status, body = _request("GET", f"/api/browse?path={quote(str(missing), safe='/')}")

    assert status == 400
    assert "Invalid directory" in json.loads(body)["detail"]


def test_browse_rejects_file_path(tmp_path):
    file_path = tmp_path / "file.txt"
    file_path.write_text("data", encoding="utf-8")

    status, body = _request("GET", f"/api/browse?path={quote(str(file_path), safe='/')}")

    assert status == 400
    assert json.loads(body)["detail"] == "The selected path is not a directory"


def test_start_rejects_invalid_operation_without_starting_worker(tmp_path):
    status, body = _request(
        "POST",
        "/api/start",
        body={"target": str(tmp_path), "operation": "wipe"},
    )

    assert status == 400
    assert json.loads(body)["detail"] == "Operation must be encrypt or decrypt"
    assert web._WORKER is None


def test_start_requires_key_for_decryption(tmp_path):
    status, body = _request(
        "POST",
        "/api/start",
        body={"target": str(tmp_path), "operation": "decrypt"},
    )

    assert status == 400
    assert "Base64 key is required" in json.loads(body)["detail"]
    assert web._WORKER is None


def test_start_validates_request_shape():
    status, body = _request(
        "POST",
        "/api/start",
        body={"target": "", "operation": "encrypt"},
    )

    assert status == 422
    assert "Target must be a non-empty string" in json.loads(body)["detail"]



def test_start_rejects_empty_or_malformed_json_body():
    status, body = _request("POST", "/api/start")

    assert status == 400
    assert json.loads(body)["detail"] == "Request body must be valid JSON"


def test_start_rejects_concurrent_operation(monkeypatch, tmp_path):
    class RunningThread:
        def is_alive(self):
            return True

    monkeypatch.setattr(web, "_WORKER", RunningThread())
    monkeypatch.setattr(web, "resolve_target", lambda value: Path(value).resolve())

    status, body = _request(
        "POST",
        "/api/start",
        body={"target": str(tmp_path), "operation": "encrypt"},
    )

    assert status == 409
    assert json.loads(body)["detail"] == "An operation is already running"


def test_start_accepts_valid_request_without_running_encryption(monkeypatch, tmp_path):
    class FakeThread:
        def __init__(self, *, target, args, name, daemon):
            self.target = target
            self.args = args
            self.name = name
            self.daemon = daemon
            self.started = False

        def is_alive(self):
            return self.started

        def start(self):
            self.started = True

    monkeypatch.setattr(web.threading, "Thread", FakeThread)
    monkeypatch.setattr(web, "resolve_target", lambda value: Path(value).resolve())

    status, body = _request(
        "POST",
        "/api/start",
        body={
            "target": str(tmp_path),
            "operation": "encrypt",
            "logfile": str(tmp_path / "rware.log"),
        },
    )

    payload = json.loads(body)
    assert status == 200
    assert payload == {"status": "STARTING", "logfile": str(tmp_path / "rware.log")}
    assert web._WORKER.started is True
    request = web._WORKER.args[0]
    assert request.target == str(tmp_path.resolve())
    assert request.operation == "encrypt"
    assert request.logfile == str(tmp_path / "rware.log")


def test_start_generates_default_logfile_in_selected_directory(monkeypatch, tmp_path):
    class FakeThread:
        def __init__(self, *, target, args, name, daemon):
            self.args = args
            self.started = False

        def is_alive(self):
            return self.started

        def start(self):
            self.started = True

    log_directory = tmp_path / "logs"
    log_directory.mkdir()
    target = tmp_path / "target"
    target.mkdir()
    monkeypatch.setattr(web.threading, "Thread", FakeThread)
    monkeypatch.setattr(web, "resolve_target", lambda value: Path(value).resolve())

    status, body = _request(
        "POST",
        "/api/start",
        body={
            "target": str(target),
            "operation": "encrypt",
            "log_directory": str(log_directory),
        },
    )

    payload = json.loads(body)
    assert status == 200
    logfile = Path(payload["logfile"])
    assert logfile.parent == log_directory
    assert __import__("re").fullmatch(
        r"rware-operacion-\d{2}-\d{2}-\d{4}-[0-9a-f]{6}\.txt",
        logfile.name,
    )
    assert web._WORKER.args[0].logfile == str(logfile)


def test_progress_snapshot_exposes_encoded_key():
    web._publish_key("dGVzdC1rZXk=")

    assert web._snapshot()["key"] == "dGVzdC1rZXk="


def test_engine_event_publishes_complete_progress_statistics(tmp_path):
    from types import SimpleNamespace

    source = tmp_path / "document.txt"
    source.write_bytes(b"document payload")
    event = SimpleNamespace(
        event_type="file_completed",
        source=str(source),
        result=SimpleNamespace(
            bytes_processed=16,
            bytes_failed=0,
            bytes_skipped=0,
        ),
        statistics=SimpleNamespace(
            processed_files=1,
            total_files=2,
            successful_files=1,
            failed_files=0,
            skipped_files=0,
            processed_bytes=16,
            failed_bytes=0,
            skipped_bytes=0,
            total_bytes=32,
            pending_bytes=16,
            current_status="success",
            elapsed_time=0.5,
            eta_seconds=0.5,
            average_speed_mbps=0.000032,
        ),
    )

    web._publish_engine_event(event)
    state = web._snapshot()

    assert state["status"] == "PROCESSING"
    assert state["processed"] == 1
    assert state["selected"] == 2
    assert state["successful"] == 1
    assert state["failed"] == 0
    assert state["skipped"] == 0
    assert state["processed_bytes"] == 16
    assert state["pending_bytes"] == 16
    assert state["current_file"] == str(source)
    assert state["current_file_size"] == 16
    assert state["current_status"] == "success"
    assert state["eta_seconds"] == 0.5


def test_web_worker_consumes_engine_events_without_patching_progress_display(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace

    original_update = web.ProgressDisplay.update
    captured = {}

    def fake_main(argv, *, event_callback, key_callback, selection_callback, show_progress):
        captured["argv"] = argv
        captured["show_progress"] = show_progress
        key_callback("encoded-test-key")
        selection_callback(4, 1)
        event_callback(SimpleNamespace(
            event_type="file_started",
            source=str(tmp_path / "document.txt"),
            statistics=SimpleNamespace(
                processed_files=0,
                total_files=1,
                total_bytes=16,
                successful_files=0,
                failed_files=0,
                processed_bytes=0,
                failed_bytes=0,
                elapsed_time=0.25,
            ),
        ))
        event_callback(SimpleNamespace(
            event_type="file_completed",
            source=str(tmp_path / "document.txt"),
            statistics=SimpleNamespace(
                processed_files=1,
                total_files=1,
                total_bytes=16,
                successful_files=1,
                failed_files=0,
                processed_bytes=16,
                failed_bytes=0,
                elapsed_time=0.5,
            ),
        ))
        return 0

    monkeypatch.setattr(web, "run_operation", fake_main)
    web._run_operation(web.StartRequest(
        target=str(tmp_path),
        operation="encrypt",
        logfile=str(tmp_path / "rware.log"),
    ))

    state = web._snapshot()
    assert captured["show_progress"] is False
    assert captured["argv"] == [
        "--cli",
        "--target", str(tmp_path),
        "--operation", "encrypt",
        "--logfile", str(tmp_path / "rware.log"),
    ]
    assert state["status"] == "COMPLETED"
    assert state["processed"] == 1
    assert state["selected"] == 1
    assert state["identified"] == 4
    assert state["successful"] == 1
    assert state["processed_bytes"] == 16
    assert state["key"] == "encoded-test-key"
    assert web.ProgressDisplay.update is original_update


def test_interface_defaults_to_cli_and_modes_are_mutually_exclusive():
    assert web.parse_arguments([]).interface == "cli"
    assert web.parse_arguments(["--cli"]).interface == "cli"
    assert web.parse_arguments(["--web"]).interface == "web"

    with pytest.raises(SystemExit):
        web.parse_arguments(["--cli", "--web"])


def test_main_dispatches_web_interface_without_running_cli(monkeypatch):
    calls = []
    monkeypatch.setattr(web, "run_web_server", lambda: calls.append("web") or 0)
    monkeypatch.setattr(web, "run_operation", lambda argv: calls.append("cli") or 1)

    assert web.main(["--web"]) == 0
    assert calls == ["web"]
