import asyncio
import json
from pathlib import Path
from urllib.parse import quote, urlsplit

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

from demos import rware_web as web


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
        return {"type": "http.disconnect"}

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
            "exit_code": None,
            "error": None,
        })
    monkeypatch.setattr(web, "_WORKER", None)


def test_index_serves_webgui_and_embeds_session_token():
    status, body = _request("GET", "/")

    assert status == 200
    assert b"RWARE" in body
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


def test_browse_lists_only_child_directories(tmp_path):
    (tmp_path / "alpha").mkdir()
    (tmp_path / "Beta").mkdir()
    (tmp_path / "document.txt").write_text("not a directory", encoding="utf-8")

    status, body = _request("GET", f"/api/browse?path={quote(str(tmp_path), safe=\"/\")}")

    payload = json.loads(body)
    assert status == 200
    assert payload["path"] == str(tmp_path.resolve())
    assert [entry["name"] for entry in payload["directories"]] == ["alpha", "Beta"]
    assert all(entry["type"] == "directory" for entry in payload["directories"])


def test_browse_rejects_nonexistent_path(tmp_path):
    missing = tmp_path / "missing"
    status, body = _request("GET", f"/api/browse?path={quote(str(missing), safe=\"/\")}")

    assert status == 400
    assert "Invalid directory" in json.loads(body)["detail"]


def test_browse_rejects_file_path(tmp_path):
    file_path = tmp_path / "file.txt"
    file_path.write_text("data", encoding="utf-8")

    status, body = _request("GET", f"/api/browse?path={quote(str(file_path), safe=\"/\")}")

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
    monkeypatch.setattr(web.rware, "resolve_target", lambda value: Path(value).resolve())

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
    monkeypatch.setattr(web.rware, "resolve_target", lambda value: Path(value).resolve())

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
    assert payload == {"status": "STARTING"}
    assert web._WORKER.started is True
    request = web._WORKER.args[0]
    assert request.target == str(tmp_path.resolve())
    assert request.operation == "encrypt"
    assert request.logfile == str(tmp_path / "rware.log")
