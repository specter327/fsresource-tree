"""Local Starlette/Uvicorn WebGUI for the existing RWARE operation engine."""

from __future__ import annotations

import secrets
import socket
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
import uvicorn

try:
    from demos import rware
except ModuleNotFoundError:
    import rware


_STATE_LOCK = threading.Lock()
_STATE: dict[str, Any] = {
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
}
_TOKEN = secrets.token_urlsafe(32)
_WORKER: threading.Thread | None = None


@dataclass(frozen=True)
class StartRequest:
    target: str
    operation: str
    logfile: str | None = None
    key: str | None = None


def _snapshot() -> dict[str, Any]:
    with _STATE_LOCK:
        data = dict(_STATE)
    selected = data["selected"]
    processed = data["processed"]
    elapsed = data["elapsed_seconds"]
    total_bytes = data.get("total_bytes", 0)
    pending = max(0, total_bytes - data["processed_bytes"] - data["failed_bytes"])
    data.update(
        percentage=round(processed * 100 / selected, 2) if selected else 0.0,
        pending_bytes=pending,
        speed_mbps=(
            data["processed_bytes"] / 1_000_000 / elapsed if elapsed > 0 else 0.0
        ),
        eta_seconds=(
            elapsed / processed * (selected - processed) if processed else None
        ),
    )
    return data


def _publish_display(display: rware.ProgressDisplay) -> None:
    with _STATE_LOCK:
        _STATE.update(
            status=display.status,
            processed=display.processed,
            selected=display.selected,
            identified=display.identified,
            total_bytes=display.total_bytes,
            successful=display.successful,
            failed=display.failed,
            processed_bytes=display.processed_bytes,
            failed_bytes=display.failed_bytes,
            current_file=display.current_file,
            current_file_size=display.current_file_size,
            elapsed_seconds=display.elapsed,
        )


def _run_operation(request: StartRequest) -> None:
    global _WORKER
    original_update = rware.ProgressDisplay.update

    def update_and_publish(display: rware.ProgressDisplay, *args: Any, **kwargs: Any) -> None:
        original_update(display, *args, **kwargs)
        _publish_display(display)

    rware.ProgressDisplay.update = update_and_publish
    try:
        argv = ["--target", request.target, "--operation", request.operation]
        if request.logfile:
            argv.extend(["--logfile", request.logfile])
        if request.key:
            argv.extend(["--key", request.key])
        result = rware.main(argv)
        with _STATE_LOCK:
            _STATE["exit_code"] = result
            _STATE["status"] = "COMPLETED" if result == 0 else "COMPLETED_WITH_ERRORS"
    except BaseException as exc:
        with _STATE_LOCK:
            _STATE["status"] = "FAILED"
            _STATE["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        rware.ProgressDisplay.update = original_update
        with _STATE_LOCK:
            if _STATE["status"] == "PROCESSING":
                _STATE["status"] = "STOPPED"


class LocalOnlyMiddleware:
    """Restrict HTTP requests to loopback hosts and the active session token."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        host = headers.get(b"host", b"").decode("ascii", errors="ignore")
        host = host.split(":", 1)[0].strip("[]")
        if host not in {"127.0.0.1", "localhost"}:
            response = JSONResponse(
                status_code=403,
                content={"detail": "Local access only"},
            )
            await response(scope, receive, send)
            return

        token = headers.get(b"x-rware-token", b"").decode("ascii", errors="ignore")
        if scope.get("path") != "/" and token != _TOKEN:
            response = JSONResponse(
                status_code=403,
                content={"detail": "Invalid local session token"},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


app = Starlette(
    debug=False,
    exception_handlers={HTTPException: http_exception_handler},
)
app.add_middleware(LocalOnlyMiddleware)


async def index(request: Request) -> HTMLResponse:
    return HTMLResponse(_PAGE.replace("__TOKEN__", _TOKEN))


async def browse(request: Request) -> JSONResponse:
    path = request.query_params.get("path")
    if path is not None and len(path) > 4096:
        raise HTTPException(status_code=400, detail="Path exceeds 4096 characters")
    candidate = Path(path).expanduser() if path else Path.home()
    try:
        directory = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid directory: {exc}") from exc
    if not directory.is_dir():
        raise HTTPException(status_code=400, detail="The selected path is not a directory")
    entries = []
    try:
        children = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
        for child in children:
            try:
                if child.is_dir():
                    entries.append({"name": child.name, "path": str(child), "type": "directory"})
            except OSError:
                continue
        entries.sort(key=lambda item: item["name"].casefold())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Permission denied") from exc
    return JSONResponse({
        "path": str(directory),
        "parent": str(directory.parent) if directory.parent != directory else None,
        "directories": entries,
    })


async def status(request: Request) -> JSONResponse:
    return JSONResponse(_snapshot())


async def start(request: Request) -> JSONResponse:
    global _WORKER
    try:
        payload = await request.json()
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Request body must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object")
    target_value = payload.get("target")
    operation_value = payload.get("operation")
    logfile_value = payload.get("logfile")
    key_value = payload.get("key")
    if not isinstance(target_value, str) or not target_value.strip() or len(target_value) > 4096:
        raise HTTPException(status_code=422, detail="Target must be a non-empty string of at most 4096 characters")
    if not isinstance(operation_value, str) or not operation_value or len(operation_value) > 16:
        raise HTTPException(status_code=422, detail="Operation must be a string of at most 16 characters")
    if logfile_value is not None and (not isinstance(logfile_value, str) or len(logfile_value) > 4096):
        raise HTTPException(status_code=422, detail="Logfile must be null or a string of at most 4096 characters")
    if key_value is not None and (not isinstance(key_value, str) or len(key_value) > 512):
        raise HTTPException(status_code=422, detail="Key must be null or a string of at most 512 characters")
    request_data = StartRequest(
        target=target_value.strip(),
        operation=operation_value,
        logfile=logfile_value,
        key=key_value,
    )
    target = request_data.target
    try:
        resolved = rware.resolve_target(target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if request_data.operation not in {"encrypt", "decrypt"}:
        raise HTTPException(status_code=400, detail="Operation must be encrypt or decrypt")
    if request_data.operation == "decrypt" and not request_data.key:
        raise HTTPException(status_code=400, detail="A Base64 key is required for decryption")
    with _STATE_LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            raise HTTPException(status_code=409, detail="An operation is already running")
        _STATE.clear()
        _STATE.update({
            "status": "STARTING",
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
            "total_bytes": 0,
            "operation": request_data.operation,
            "target": str(resolved),
            "logfile": request_data.logfile,
            "exit_code": None,
            "error": None,
        })
        _WORKER = threading.Thread(
            target=_run_operation,
            args=(StartRequest(target=str(resolved), operation=request_data.operation, logfile=request_data.logfile, key=request_data.key),),
            name="rware-web-operation",
            daemon=True,
        )
        _WORKER.start()
    return JSONResponse({"status": "STARTING"})


app.add_route("/", index, methods=["GET"])
app.add_route("/api/browse", browse, methods=["GET"])
app.add_route("/api/status", status, methods=["GET"])
app.add_route("/api/start", start, methods=["POST"])


_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0b1020"><title>RWARE · WebGUI</title>
<style>
:root{color-scheme:dark;--bg:#090e1b;--panel:#111a2d;--panel2:#17233a;--line:#263550;--text:#edf3ff;--muted:#8fa2c2;--cyan:#57d6e8;--green:#4ade9a;--red:#fb7185;--amber:#fbbf24}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 15% 0%,#15294b 0,transparent 42%),var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1120px;margin:auto;padding:32px 22px 60px}.top{display:flex;align-items:center;justify-content:space-between;gap:18px;margin-bottom:26px}
.brand{display:flex;align-items:center;gap:13px}.mark{width:46px;height:46px;border-radius:14px;background:linear-gradient(145deg,#3dd5e8,#4779e8);display:grid;place-items:center;color:#07111f;font-weight:900;font-size:20px;box-shadow:0 8px 28px #3dd5e833}
h1{font-size:23px;letter-spacing:.02em;margin:0}.sub{color:var(--muted);font-size:13px}.pill{border:1px solid var(--line);border-radius:999px;padding:7px 12px;color:var(--cyan);font-size:12px;letter-spacing:.08em}
.layout{display:grid;grid-template-columns:minmax(280px,.9fr) minmax(0,1.4fr);gap:18px}.panel{background:linear-gradient(160deg,#141f34ed,#0f1728f2);border:1px solid var(--line);border-radius:18px;padding:21px;box-shadow:0 18px 45px #0003}
h2{font-size:15px;margin:0 0 18px;letter-spacing:.06em;text-transform:uppercase;color:#b8c9e5}.field{margin-bottom:15px}label{display:block;font-size:12px;color:var(--muted);margin-bottom:7px}
input,select{width:100%;background:#0a1222;border:1px solid #2b3b59;border-radius:10px;color:var(--text);padding:12px;font:inherit;outline:none}input:focus,select:focus{border-color:var(--cyan);box-shadow:0 0 0 3px #57d6e81c}
.pathrow{display:flex;gap:8px}.pathrow input{min-width:0}.btn{border:1px solid #334967;background:#1a2a43;color:var(--text);border-radius:10px;padding:10px 13px;cursor:pointer;font-weight:650;white-space:nowrap}.btn:hover{filter:brightness(1.2)}.primary{background:linear-gradient(120deg,#20b9cf,#477fe7);border:0;color:#061321;padding:13px 18px;width:100%;margin-top:5px}.btn:disabled{opacity:.45;cursor:not-allowed}
.browser{margin-top:12px;border:1px solid var(--line);border-radius:12px;background:#0a1220;overflow:hidden}.browserhead{display:flex;align-items:center;gap:8px;padding:9px;border-bottom:1px solid var(--line)}.browserpath{font-size:11px;color:var(--muted);overflow-wrap:anywhere;flex:1}.dirlist{max-height:190px;overflow:auto;padding:5px}.dir{display:flex;width:100%;text-align:left;border:0;background:transparent;color:#dbe8ff;padding:8px;border-radius:7px;cursor:pointer}.dir:hover{background:#1b2b45}.empty{padding:14px;color:var(--muted);font-size:12px}
.metrics{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.metric{background:#0b1425;border:1px solid #243550;border-radius:12px;padding:13px}.metric span{display:block;color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.06em}.metric strong{display:block;font-size:22px;margin-top:4px;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.progressbox{margin:18px 0}.progressmeta{display:flex;justify-content:space-between;color:var(--muted);font-size:12px;margin-bottom:8px}.track{height:11px;border-radius:99px;background:#26334a;overflow:hidden}.fill{height:100%;width:0;background:linear-gradient(90deg,#37c9dc,#5b8cff);border-radius:99px;transition:width .25s}
.statusline{display:flex;align-items:center;gap:9px;margin:0 0 15px;color:var(--muted);font-size:13px}.dot{width:8px;height:8px;border-radius:50%;background:var(--amber);box-shadow:0 0 12px currentColor}.dot.good{background:var(--green)}.dot.bad{background:var(--red)}
.current{margin-top:15px;padding:12px;background:#0a1220;border:1px solid var(--line);border-radius:10px}.current span{display:block;color:var(--muted);font-size:11px;margin-bottom:4px}.current strong{font-size:12px;overflow-wrap:anywhere;font-weight:500}
.note{color:var(--muted);font-size:11px;margin-top:12px}.wide{grid-column:1/-1}.hidden{display:none!important}
@media(max-width:760px){main{padding:20px 13px}.layout{grid-template-columns:1fr}.top{align-items:flex-start}.pill{font-size:10px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.panel{padding:16px}}
</style></head>
<body><main>
<header class="top"><div class="brand"><div class="mark">R</div><div><h1>RWARE <span style="color:var(--cyan)">/ WEBGUI</span></h1><div class="sub">Filesystem operation monitor · Local session</div></div></div><div class="pill">127.0.0.1 · PRIVATE</div></header>
<div class="layout">
<section class="panel"><h2>Operation setup</h2>
<form id="setup">
<div class="field"><label for="target">TARGET DIRECTORY</label><div class="pathrow"><input id="target" required placeholder="/absolute/path/to/folder"><button class="btn" type="button" id="browseBtn">Browse</button></div>
<div id="browser" class="browser hidden"><div class="browserhead"><button class="btn" type="button" id="upBtn">↑</button><div id="browserPath" class="browserpath"></div><button class="btn" type="button" id="chooseBtn">Select</button></div><div id="dirlist" class="dirlist"></div></div></div>
<div class="field"><label for="operation">OPERATION</label><select id="operation"><option value="encrypt">Encrypt</option><option value="decrypt">Decrypt</option></select></div>
<div class="field"><label for="key">BASE64 KEY <span style="opacity:.7">(optional for encryption)</span></label><input id="key" type="password" autocomplete="off" placeholder="Generated automatically when empty"></div>
<div class="field"><label for="logfile">LOG FILE <span style="opacity:.7">(optional)</span></label><input id="logfile" placeholder="/absolute/path/to/rware.log"></div>
<button class="btn primary" id="startBtn" type="submit">Start operation</button>
<div class="note">The operation uses the existing RWARE engine. Destination collisions and all existing validation rules remain enforced.</div></form></section>
<section class="panel"><h2>Live telemetry</h2><div class="statusline"><i id="dot" class="dot"></i><span id="status">IDLE · Waiting for configuration</span></div>
<div class="progressbox"><div class="progressmeta"><span>FILE PROGRESS</span><strong id="percent">0.00%</strong></div><div class="track"><div id="fill" class="fill"></div></div></div>
<div class="metrics">
<div class="metric"><span>Processed</span><strong id="processed">0 / 0</strong></div><div class="metric"><span>Successful</span><strong id="success">0</strong></div>
<div class="metric"><span>Errors</span><strong id="failed">0</strong></div><div class="metric"><span>Throughput</span><strong id="speed">0.00 MB/s</strong></div>
<div class="metric"><span>Data completed</span><strong id="done">0.00 MB</strong></div><div class="metric"><span>Data pending</span><strong id="pending">0.00 MB</strong></div>
<div class="metric"><span>Elapsed</span><strong id="elapsed">00:00:00</strong></div><div class="metric"><span>ETA</span><strong id="eta">—</strong></div></div>
<div class="current"><span>CURRENT FILE</span><strong id="current">—</strong></div><div class="current"><span>TARGET</span><strong id="targetView">—</strong></div><div class="current"><span>LOG FILE</span><strong id="logView">DISABLED</strong></div>
</section></div></main>
<script>
const TOKEN="__TOKEN__",headers={"X-RWARE-TOKEN":TOKEN};
const $=id=>document.getElementById(id);let browserPath=null,selectedPath=null,running=false;
async function api(url,options={}){const response=await fetch(url,{...options,headers:{...headers,...(options.headers||{})}});const data=await response.json();if(!response.ok)throw Error(data.detail||"Request failed");return data}
function human(bytes){return (Number(bytes||0)/1e6).toFixed(2)+" MB"}
function duration(seconds){if(seconds===null||seconds===undefined)return "—";let n=Math.max(0,Math.floor(seconds)),h=Math.floor(n/3600),m=Math.floor(n%3600/60),s=n%60;return [h,m,s].map(x=>String(x).padStart(2,"0")).join(":")}
async function browse(path){try{const data=await api("/api/browse"+(path?"?path="+encodeURIComponent(path):""));browserPath=data.path;selectedPath=data.path;$("browserPath").textContent=data.path;$("upBtn").disabled=!data.parent;$("upBtn").onclick=()=>browse(data.parent);$("dirlist").innerHTML="";if(!data.directories.length)$("dirlist").innerHTML='<div class="empty">No subdirectories</div>';for(const item of data.directories){const b=document.createElement("button");b.className="dir";b.type="button";b.textContent="▸  "+item.name;b.onclick=()=>browse(item.path);$("dirlist").append(b)}$("browser").classList.remove("hidden")}catch(error){alert(error.message)}}
$("browseBtn").onclick=()=>browse(browserPath||undefined);$("chooseBtn").onclick=()=>{$("target").value=selectedPath;$("browser").classList.add("hidden")};
$("setup").onsubmit=async event=>{event.preventDefault();if(running)return;const payload={target:$("target").value.trim(),operation:$("operation").value,key:$("key").value||null,logfile:$("logfile").value.trim()||null};try{await api("/api/start",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});running=true;$("startBtn").disabled=true;$("status").textContent="STARTING · Operation submitted"}catch(error){alert(error.message)}};
async function refresh(){try{const d=await api("/api/status");$("status").textContent=d.status+(d.operation?" · "+d.operation.toUpperCase():"");$("dot").className="dot"+(["COMPLETED"].includes(d.status)?" good":["FAILED","COMPLETED_WITH_ERRORS"].includes(d.status)?" bad":"");$("percent").textContent=(d.percentage||0).toFixed(2)+"%";$("fill").style.width=(d.percentage||0)+"%";$("processed").textContent=d.processed+" / "+d.selected;$("success").textContent=d.successful;$("failed").textContent=d.failed;$("speed").textContent=(d.speed_mbps||0).toFixed(2)+" MB/s";$("done").textContent=human(d.processed_bytes);$("pending").textContent=human(d.pending_bytes);$("elapsed").textContent=duration(d.elapsed_seconds);$("eta").textContent=duration(d.eta_seconds);$("current").textContent=d.current_file||"—";$("targetView").textContent=d.target||"—";$("logView").textContent=d.logfile||"DISABLED";if(["COMPLETED","COMPLETED_WITH_ERRORS","FAILED","STOPPED"].includes(d.status)){running=false;$("startBtn").disabled=false;if(d.error)$("status").textContent+=" · "+d.error}}catch(error){$("status").textContent="CONNECTION ERROR · "+error.message}}
setInterval(refresh,700);refresh();
</script></body></html>"""


def run_web_server() -> int:
    """Run Uvicorn on an OS-assigned loopback port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server_socket:
        server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server_socket.bind(("127.0.0.1", 0))
        server_socket.listen(128)
        port = server_socket.getsockname()[1]
        server_socket.setblocking(False)
        print(f"WebGUI interface server deployed on: http://127.0.0.1:{port}/", flush=True)
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = uvicorn.Server(config)
        try:
            server.run(sockets=[server_socket])
        except KeyboardInterrupt:
            server.should_exit = True
    return 0
