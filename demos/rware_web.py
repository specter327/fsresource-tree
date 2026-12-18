"""Local Starlette/Uvicorn interface for the existing RWARE operation engine."""

from __future__ import annotations

import datetime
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
    "skipped": 0,
    "processed_bytes": 0,
    "failed_bytes": 0,
    "skipped_bytes": 0,
    "pending_bytes": 0,
    "current_file": None,
    "current_file_size": None,
    "current_status": None,
    "elapsed_seconds": 0.0,
    "eta_seconds": None,
    "speed_mbps": 0.0,
    "operation": None,
    "target": None,
    "logfile": None,
    "key": None,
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
    pending = max(
        0,
        total_bytes
        - data["processed_bytes"]
        - data["failed_bytes"]
        - data.get("skipped_bytes", 0),
    )
    data.update(
        percentage=round(processed * 100 / selected, 2) if selected else 0.0,
        pending_bytes=data.get("pending_bytes", pending),
        speed_mbps=(
            data["speed_mbps"]
            if data.get("speed_mbps") is not None
            else data["processed_bytes"] / 1_000_000 / elapsed if elapsed > 0 else 0.0
        ),
        eta_seconds=(
            data["eta_seconds"]
            if data.get("eta_seconds") is not None
            else elapsed / processed * (selected - processed) if processed else None
        ),
    )
    return data


def _publish_key(encoded_key: str) -> None:
    with _STATE_LOCK:
        _STATE["key"] = encoded_key


def _publish_selection(identified: int, selected: int) -> None:
    with _STATE_LOCK:
        _STATE.update(
            identified=identified,
            selected=selected,
        )


def _publish_engine_event(event: Any) -> None:
    stats = event.statistics
    if stats is None:
        return

    result = getattr(event, "result", None)
    if event.event_type == "file_started":
        try:
            current_file_size = Path(event.source).stat().st_size
        except OSError:
            current_file_size = None
    elif result is not None:
        current_file_size = (
            getattr(result, "bytes_processed", 0)
            + getattr(result, "bytes_failed", 0)
            + getattr(result, "bytes_skipped", 0)
        )
    else:
        current_file_size = None

    with _STATE_LOCK:
        _STATE.update(
            status="PROCESSING",
            processed=stats.processed_files,
            selected=stats.total_files,
            successful=stats.successful_files,
            failed=stats.failed_files,
            skipped=getattr(stats, "skipped_files", 0),
            processed_bytes=stats.processed_bytes,
            failed_bytes=stats.failed_bytes,
            skipped_bytes=getattr(stats, "skipped_bytes", 0),
            total_bytes=stats.total_bytes,
            pending_bytes=getattr(
                stats,
                "pending_bytes",
                max(
                    0,
                    stats.total_bytes
                    - stats.processed_bytes
                    - stats.failed_bytes
                    - getattr(stats, "skipped_bytes", 0),
                ),
            ),
            current_file=event.source,
            current_file_size=current_file_size,
            current_status=getattr(stats, "current_status", None),
            elapsed_seconds=stats.elapsed_time,
            eta_seconds=getattr(stats, "eta_seconds", None),
            speed_mbps=getattr(stats, "average_speed_mbps", None),
        )


def _run_operation(request: StartRequest) -> None:
    global _WORKER
    try:
        argv = ["--target", request.target, "--operation", request.operation]
        if request.logfile:
            argv.extend(["--logfile", request.logfile])
        if request.key:
            argv.extend(["--key", request.key])
        result = rware.run_operation(
            argv,
            event_callback=_publish_engine_event,
            key_callback=_publish_key,
            selection_callback=_publish_selection,
        )
        with _STATE_LOCK:
            _STATE["exit_code"] = result
            _STATE["status"] = "COMPLETED" if result == 0 else "COMPLETED_WITH_ERRORS"
    except BaseException as exc:
        with _STATE_LOCK:
            _STATE["status"] = "FAILED"
            _STATE["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        with _STATE_LOCK:
            if _STATE["status"] in {"STARTING", "PROCESSING"}:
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
        "home": str(Path.home()),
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
    log_directory_value = payload.get("log_directory")
    key_value = payload.get("key")
    if not isinstance(target_value, str) or not target_value.strip() or len(target_value) > 4096:
        raise HTTPException(status_code=422, detail="Target must be a non-empty string of at most 4096 characters")
    if not isinstance(operation_value, str) or not operation_value or len(operation_value) > 16:
        raise HTTPException(status_code=422, detail="Operation must be a string of at most 16 characters")
    if logfile_value is not None and (not isinstance(logfile_value, str) or len(logfile_value) > 4096):
        raise HTTPException(status_code=422, detail="Logfile must be null or a string of at most 4096 characters")
    if log_directory_value is not None and (not isinstance(log_directory_value, str) or len(log_directory_value) > 4096):
        raise HTTPException(status_code=422, detail="Log directory must be null or a string of at most 4096 characters")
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
    try:
        if logfile_value:
            logfile_path = Path(logfile_value).expanduser().resolve()
        else:
            log_directory = Path(log_directory_value).expanduser() if log_directory_value else Path.home()
            log_directory = log_directory.resolve(strict=True)
            if not log_directory.is_dir():
                raise ValueError("The log destination is not a directory")
            date_code = datetime.datetime.now().strftime("%d-%m-%Y")
            random_code = secrets.token_hex(3)
            logfile_path = log_directory / f"rware-operacion-{date_code}-{random_code}.txt"
        if not logfile_path.parent.is_dir():
            raise ValueError("The log file parent directory does not exist")
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid log destination: {exc}") from exc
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
            "skipped": 0,
            "processed_bytes": 0,
            "failed_bytes": 0,
            "skipped_bytes": 0,
            "pending_bytes": 0,
            "current_file": None,
            "current_file_size": None,
            "current_status": None,
            "elapsed_seconds": 0.0,
            "eta_seconds": None,
            "speed_mbps": 0.0,
            "total_bytes": 0,
            "operation": request_data.operation,
            "target": str(resolved),
            "logfile": str(logfile_path),
            "key": None,
            "exit_code": None,
            "error": None,
        })
        _WORKER = threading.Thread(
            target=_run_operation,
            args=(StartRequest(target=str(resolved), operation=request_data.operation, logfile=str(logfile_path), key=request_data.key),),
            name="rware-web-operation",
            daemon=True,
        )
        _WORKER.start()
    return JSONResponse({"status": "STARTING", "logfile": str(logfile_path)})


app.add_route("/", index, methods=["GET"])
app.add_route("/api/browse", browse, methods=["GET"])
app.add_route("/api/status", status, methods=["GET"])
app.add_route("/api/start", start, methods=["POST"])


_PAGE = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0a1020"><title>RWARE · Consola</title>
<style>
:root{color-scheme:dark;--bg:#080d19;--panel:#101a2c;--panel2:#14223a;--line:#263956;--text:#edf4ff;--muted:#91a4c3;--cyan:#59d8e8;--blue:#668cff;--green:#4ade9a;--red:#fb7185;--amber:#fbbf24}
*{box-sizing:border-box}html{min-width:320px}body{margin:0;min-height:100vh;background:radial-gradient(ellipse at 12% 0%,#172b4b 0,transparent 44%),var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
button,input,select{font:inherit}button{touch-action:manipulation}
main{width:min(1180px,100%);margin:0 auto;padding:clamp(14px,3vw,34px) clamp(12px,2.5vw,24px) 48px}
.top{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:22px;min-width:0}
.brand{display:flex;align-items:center;gap:12px;min-width:0}.mark{width:44px;height:44px;flex:0 0 44px;border-radius:14px;background:linear-gradient(145deg,#3dd5e8,#4779e8);display:grid;place-items:center;color:#07111f;font-weight:900;font-size:20px;box-shadow:0 8px 28px #3dd5e833}
h1{font-size:clamp(20px,3vw,25px);letter-spacing:.02em;margin:0}.sub{color:var(--muted);font-size:12px}.pill{flex:0 0 auto;border:1px solid var(--line);border-radius:999px;padding:7px 11px;color:var(--cyan);font-size:11px;letter-spacing:.06em}
.layout{display:grid;grid-template-columns:minmax(0,.95fr) minmax(0,1.05fr);gap:16px;align-items:start}
.panel{min-width:0;background:linear-gradient(160deg,#141f34ed,#0e1728f5);border:1px solid var(--line);border-radius:18px;padding:clamp(15px,2vw,22px);box-shadow:0 18px 45px #0003}
h2{font-size:14px;margin:0 0 17px;letter-spacing:.07em;text-transform:uppercase;color:#c2d2ec}.field{margin-bottom:16px;min-width:0}label{display:block;font-size:11px;color:var(--muted);margin-bottom:7px;letter-spacing:.04em}
input,select{width:100%;min-width:0;background:#091222;border:1px solid #2b3b59;border-radius:10px;color:var(--text);padding:11px 12px;outline:none}
input:focus,select:focus{border-color:var(--cyan);box-shadow:0 0 0 3px #57d6e81c}
.pathrow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px}.pathrow input{min-width:0}
.btn{border:1px solid #334967;background:#1a2a43;color:var(--text);border-radius:10px;padding:10px 13px;cursor:pointer;font-weight:650;white-space:nowrap;min-height:42px}
.btn:hover{filter:brightness(1.16)}.btn:focus-visible{outline:2px solid var(--cyan);outline-offset:2px}.btn:disabled{opacity:.45;cursor:not-allowed}
.primary{background:linear-gradient(120deg,#20b9cf,#477fe7);border:0;color:#061321;padding:13px 18px;width:100%;margin-top:5px}
.inline-actions{display:flex;gap:8px;align-items:center}.inline-actions input{flex:1}
.browser{margin-top:10px;border:1px solid var(--line);border-radius:13px;background:#091222;overflow:hidden}
.browserhead{display:grid;grid-template-columns:auto auto minmax(0,1fr) auto;align-items:center;gap:7px;padding:9px;border-bottom:1px solid var(--line)}
.browserpath{font-size:11px;color:#c2d2ec;overflow-wrap:anywhere;min-width:0;padding:0 4px}
.dirlist{max-height:min(34vh,260px);min-height:54px;overflow:auto;padding:5px;overscroll-behavior:contain}
.dir{display:flex;align-items:center;gap:9px;width:100%;min-height:42px;text-align:left;border:0;background:transparent;color:#dbe8ff;padding:9px 10px;border-radius:8px;cursor:pointer}
.dir:hover,.dir:focus-visible{background:#1b2b45;outline:none}.diricon{color:var(--cyan);font-size:15px;flex:0 0 18px}.dirname{overflow-wrap:anywhere;min-width:0;flex:1}.dirhint{color:var(--muted);font-size:10px}
.browserfoot{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:9px 10px;border-top:1px solid var(--line);background:#0d182b}
.browserfoot small{color:var(--muted);font-size:10px;overflow-wrap:anywhere;min-width:0}
.empty{padding:15px;color:var(--muted);font-size:12px;text-align:center}
.help{color:var(--muted);font-size:11px;margin-top:6px}.keytools{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px}.keytools input{min-width:0}.keyresult{margin-top:13px;padding:12px;background:#091222;border:1px solid #314664;border-radius:12px}.keyresulthead{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px}.keyresulthead strong{font-size:11px;color:var(--cyan);letter-spacing:.05em}.keyresult .keytools{grid-template-columns:minmax(0,1fr) auto auto}
.metrics{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}.metric{min-width:0;background:#0b1425;border:1px solid #243550;border-radius:12px;padding:12px}.metric span{display:block;color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.06em}.metric strong{display:block;font-size:clamp(17px,2.2vw,22px);margin-top:4px;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.progressbox{margin:17px 0}.progressmeta{display:flex;justify-content:space-between;gap:8px;color:var(--muted);font-size:11px;margin-bottom:8px}.track{height:10px;border-radius:99px;background:#26334a;overflow:hidden}.fill{height:100%;width:0;background:linear-gradient(90deg,#37c9dc,#5b8cff);border-radius:99px;transition:width .25s}
.statusline{display:flex;align-items:center;gap:9px;margin:0 0 14px;color:var(--muted);font-size:12px;overflow-wrap:anywhere}.dot{width:8px;height:8px;flex:0 0 8px;border-radius:50%;background:var(--amber);box-shadow:0 0 12px currentColor}.dot.good{background:var(--green)}.dot.bad{background:var(--red)}
.current{margin-top:12px;padding:11px;background:#0a1220;border:1px solid var(--line);border-radius:10px;min-width:0}.current span{display:block;color:var(--muted);font-size:10px;margin-bottom:4px}.current strong{display:block;font-size:11px;overflow-wrap:anywhere;word-break:break-word;font-weight:500}
.note{color:var(--muted);font-size:10px;margin-top:11px}.hidden{display:none!important}
@media(max-width:850px){.layout{grid-template-columns:minmax(0,1fr)}.panel{padding:18px}.metrics{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media(max-width:600px){main{padding:13px 10px 30px}.top{align-items:flex-start;margin-bottom:15px}.pill{font-size:9px;padding:6px 8px}.brand{gap:9px}.mark{width:39px;height:39px;flex-basis:39px;border-radius:12px}.sub{font-size:10px}.layout{gap:12px}.panel{border-radius:14px;padding:14px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.metric{padding:10px}.browserhead{grid-template-columns:auto auto minmax(0,1fr);}.browserhead .select-current{grid-column:1/-1;width:100%}.browserpath{font-size:10px}.dirlist{max-height:30vh}.pathrow{grid-template-columns:minmax(0,1fr) auto}.btn{padding:9px 10px;min-height:40px;font-size:12px}.keyresult .keytools{grid-template-columns:minmax(0,1fr) auto}.keyresult .copykey{grid-column:1/-1;width:100%}}
@media(max-width:370px){.pill{display:none}.pathrow{grid-template-columns:1fr}.pathrow .btn{width:100%}.metrics{gap:7px}.metric strong{font-size:17px}}
</style></head>
<body><main>
<header class="top"><div class="brand"><div class="mark">R</div><div><h1>RWARE</h1><div class="sub">Panel local de operaciones · Sesión privada</div></div></div><div class="pill">127.0.0.1 · PRIVADO</div></header>
<div class="layout">
<section class="panel"><h2>Configuración</h2>
<form id="setup">
<div class="field"><label for="target">CARPETA OBJETIVO</label><div class="pathrow"><input id="target" required placeholder="/ruta/absoluta/a/la/carpeta" autocomplete="off"><button class="btn" type="button" id="browseTarget">Explorar</button></div>
<div id="targetBrowser" class="browser hidden"><div class="browserhead"><button class="btn" type="button" id="targetHome" aria-label="Ir al inicio">⌂</button><button class="btn" type="button" id="targetUp" aria-label="Subir un nivel">↑</button><div id="targetPath" class="browserpath"></div><button class="btn select-current" type="button" id="targetSelect">Usar carpeta</button></div><div id="targetDirs" class="dirlist"></div><div class="browserfoot"><small id="targetSelected">Selecciona una carpeta</small><button class="btn" type="button" id="targetCancel">Cerrar</button></div></div></div>
<div class="field"><label for="operation">OPERACIÓN</label><select id="operation"><option value="encrypt">Cifrar</option><option value="decrypt">Descifrar</option></select></div>
<div class="field"><label for="key">CLAVE BASE64</label><div class="keytools"><input id="key" type="password" autocomplete="off" placeholder="Se genera automáticamente al cifrar"><button class="btn" type="button" id="toggleInputKey">Mostrar</button></div><div class="help">Puedes introducir una clave existente o consultar la clave generada durante la operación.</div></div>
<div class="field"><label for="logdir">CARPETA DEL REGISTRO</label><div class="pathrow"><input id="logdir" placeholder="Por defecto: carpeta personal" autocomplete="off"><button class="btn" type="button" id="browseLog">Explorar</button></div><div class="help">El archivo se nombrará automáticamente: rware-operacion-DD-MM-AAAA-codigoaleatorio.txt</div>
<div id="logBrowser" class="browser hidden"><div class="browserhead"><button class="btn" type="button" id="logHome" aria-label="Ir al inicio">⌂</button><button class="btn" type="button" id="logUp" aria-label="Subir un nivel">↑</button><div id="logPath" class="browserpath"></div><button class="btn select-current" type="button" id="logSelect">Usar carpeta</button></div><div id="logDirs" class="dirlist"></div><div class="browserfoot"><small id="logSelected">Selecciona una carpeta</small><button class="btn" type="button" id="logCancel">Cerrar</button></div></div></div>
<button class="btn primary" id="startBtn" type="submit">Iniciar operación</button>
<div class="note">La operación utiliza el motor existente. La ruta del registro y la clave se mantienen en esta sesión local.</div></form>
<div id="keyResult" class="keyresult hidden"><div class="keyresulthead"><strong>CLAVE DE LA OPERACIÓN</strong><span class="help">Guárdala para recuperar los archivos</span></div><div class="keytools"><input id="keyOutput" type="password" readonly autocomplete="off"><button class="btn" type="button" id="toggleOutputKey">Mostrar</button><button class="btn copykey" type="button" id="copyKey">Copiar clave</button></div></div>
</section>
<section class="panel"><h2>Estado y métricas</h2><div class="statusline"><i id="dot" class="dot"></i><span id="status">INACTIVO · Esperando configuración</span></div>
<div class="progressbox"><div class="progressmeta"><span>PROGRESO DE ARCHIVOS</span><strong id="percent">0.00%</strong></div><div class="track"><div id="fill" class="fill"></div></div></div>
<div class="metrics">
<div class="metric"><span>Procesados</span><strong id="processed">0 / 0</strong></div><div class="metric"><span>Correctos</span><strong id="success">0</strong></div>
<div class="metric"><span>Errores</span><strong id="failed">0</strong></div><div class="metric"><span>Velocidad</span><strong id="speed">0.00 MB/s</strong></div>
<div class="metric"><span>Datos completados</span><strong id="done">0.00 MB</strong></div><div class="metric"><span>Datos pendientes</span><strong id="pending">0.00 MB</strong></div>
<div class="metric"><span>Tiempo transcurrido</span><strong id="elapsed">00:00:00</strong></div><div class="metric"><span>Tiempo restante</span><strong id="eta">—</strong></div></div>
<div class="current"><span>ARCHIVO ACTUAL</span><strong id="current">—</strong></div><div class="current"><span>CARPETA OBJETIVO</span><strong id="targetView">—</strong></div><div class="current"><span>ARCHIVO DE REGISTRO</span><strong id="logView">—</strong></div>
</section></div></main>
<script>
const TOKEN="__TOKEN__",headers={"X-RWARE-TOKEN":TOKEN};
const $=id=>document.getElementById(id);let running=false;
const explorers={
 target:{path:null,selected:null,root:"targetBrowser",pathView:"targetPath",dirs:"targetDirs",selectedView:"targetSelected",up:"targetUp",home:"targetHome",field:"target"},
 log:{path:null,selected:null,root:"logBrowser",pathView:"logPath",dirs:"logDirs",selectedView:"logSelected",up:"logUp",home:"logHome",field:"logdir"}
};
async function api(url,options={}){const response=await fetch(url,{...options,headers:{...headers,...(options.headers||{})}});const data=await response.json();if(!response.ok)throw Error(data.detail||"Error en la solicitud");return data}
function human(bytes){return (Number(bytes||0)/1e6).toFixed(2)+" MB"}
function duration(seconds){if(seconds===null||seconds===undefined)return "—";let n=Math.max(0,Math.floor(seconds)),h=Math.floor(n/3600),m=Math.floor(n%3600/60),s=n%60;return [h,m,s].map(x=>String(x).padStart(2,"0")).join(":")}
async function browse(kind,path){const e=explorers[kind];try{const data=await api("/api/browse"+(path?"?path="+encodeURIComponent(path):""));e.path=data.path;e.selected=data.path;$(e.pathView).textContent=data.path;$(e.selectedView).textContent="Carpeta seleccionada: "+data.path;$(e.up).disabled=!data.parent;$(e.up).onclick=()=>browse(kind,data.parent);$(e.home).onclick=()=>browse(kind,data.home);const list=$(e.dirs);list.replaceChildren();if(!data.directories.length){const empty=document.createElement("div");empty.className="empty";empty.textContent="No hay subcarpetas en esta ubicación";list.append(empty)}for(const item of data.directories){const button=document.createElement("button");button.className="dir";button.type="button";const icon=document.createElement("span");icon.className="diricon";icon.textContent="▰";const name=document.createElement("span");name.className="dirname";name.textContent=item.name;const hint=document.createElement("span");hint.className="dirhint";hint.textContent="Abrir ›";button.append(icon,name,hint);button.onclick=()=>browse(kind,item.path);list.append(button)}$(e.root).classList.remove("hidden")}catch(error){alert(error.message)}}
function closeBrowser(kind){$(explorers[kind].root).classList.add("hidden")}
$("browseTarget").onclick=()=>browse("target",explorers.target.path||undefined);
$("browseLog").onclick=()=>browse("log",explorers.log.path||undefined);
$("targetSelect").onclick=()=>{$("target").value=explorers.target.selected;closeBrowser("target")};
$("logSelect").onclick=()=>{$("logdir").value=explorers.log.selected;closeBrowser("log")};
$("targetCancel").onclick=()=>closeBrowser("target");$("logCancel").onclick=()=>closeBrowser("log");
$("toggleInputKey").onclick=()=>{const field=$("key");field.type=field.type==="password"?"text":"password";$("toggleInputKey").textContent=field.type==="password"?"Mostrar":"Ocultar"};
$("toggleOutputKey").onclick=()=>{const field=$("keyOutput");field.type=field.type==="password"?"text":"password";$("toggleOutputKey").textContent=field.type==="password"?"Mostrar":"Ocultar"};
$("copyKey").onclick=async()=>{try{await navigator.clipboard.writeText($("keyOutput").value);$("copyKey").textContent="Copiada";setTimeout(()=>{$("copyKey").textContent="Copiar clave"},1400)}catch(error){$("copyKey").textContent="No disponible"}};
$("setup").onsubmit=async event=>{event.preventDefault();if(running)return;const payload={target:$("target").value.trim(),operation:$("operation").value,key:$("key").value||null,log_directory:$("logdir").value.trim()||null};try{const result=await api("/api/start",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});running=true;$("startBtn").disabled=true;$("logView").textContent=result.logfile;$("status").textContent="INICIANDO · Solicitud aceptada"}catch(error){alert(error.message)}};
async function refresh(){try{const d=await api("/api/status");$("status").textContent=d.status+(d.operation?" · "+d.operation.toUpperCase():"");$("dot").className="dot"+(["COMPLETED"].includes(d.status)?" good":["FAILED","COMPLETED_WITH_ERRORS"].includes(d.status)?" bad":"");$("percent").textContent=(d.percentage||0).toFixed(2)+"%";$("fill").style.width=(d.percentage||0)+"%";$("processed").textContent=d.processed+" / "+d.selected;$("success").textContent=d.successful;$("failed").textContent=d.failed;$("speed").textContent=(d.speed_mbps||0).toFixed(2)+" MB/s";$("done").textContent=human(d.processed_bytes);$("pending").textContent=human(d.pending_bytes);$("elapsed").textContent=duration(d.elapsed_seconds);$("eta").textContent=duration(d.eta_seconds);$("current").textContent=d.current_file||"—";$("targetView").textContent=d.target||"—";$("logView").textContent=d.logfile||"—";if(d.key){$("keyOutput").value=d.key;$("keyResult").classList.remove("hidden")}if(["COMPLETED","COMPLETED_WITH_ERRORS","FAILED","STOPPED"].includes(d.status)){running=false;$("startBtn").disabled=false;if(d.error)$("status").textContent+=" · "+d.error}}catch(error){$("status").textContent="ERROR DE CONEXIÓN · "+error.message}}
refresh();setInterval(refresh,700);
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
