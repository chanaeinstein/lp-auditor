"""FastAPI sidecar for the desktop UI (Track B). It adds an HTTP layer on top of the
same graph the CLI runs; the CLI and agent.exe do not import this module.

Start: `python -m agent.api` (listens on 127.0.0.1 only, port 8765 or LP_API_PORT).

Every audit runs in the background. The client follows it with Server-Sent Events from
GET /api/tasks/{id}/events, and answers the [Y/N] save question (the graph's
`interrupt()`) with POST /api/tasks/{id}/resume.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, Header, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from agent.api_session import ApiError, Backend, Session, classify_error, cost_payload
from agent.cli import HELP_TEXT, LOG_FILE, app_dir, enable_debug_log, load_env
from agent.graph import configure_tracing
from agent.tools import HTML_SUFFIXES, MAX_PAGE_BYTES, load_page, load_rules, rule_index

logger = logging.getLogger("lp_auditor")

VERSION = "1.1.0-desktop"
DEFAULT_PORT = 8765
HOST = "127.0.0.1"
MESSAGE_MAX = 4000
KEEPALIVE_SECONDS = 15.0

# Requests that change something must carry this header. A web page in the user's browser
# cannot add a custom header to a cross-origin request without a CORS preflight, and the
# preflight fails for any origin not listed below, so other sites cannot start audits.
CLIENT_HEADER = "X-LP-Auditor"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
]
UPLOAD_NAME = re.compile(r"[\w\- .()]{1,120}")
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'"
)


class AuditRequest(BaseModel):
    message: str = Field(default="", max_length=MESSAGE_MAX)
    path: str = Field(default="", max_length=1024)


class ResumeRequest(BaseModel):
    approve: bool


class KeyRequest(BaseModel):
    api_key: str = Field(max_length=300)


def error_response(error: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status,
        content={"error": {"code": error.code, "message": error.message}},
    )


def upload_dir() -> Path:
    """Uploaded pages are copied here (each into its own folder) so the agent can read
    them by path; the report is saved next to the copy when the user approves."""
    configured = os.environ.get("LP_UPLOAD_DIR", "").strip()
    return Path(configured) if configured else app_dir() / "uploads"


def save_upload(filename: str, data: bytes) -> Path:
    """Validate an uploaded page and store it under a fresh random folder."""
    name = os.path.basename(filename.replace("\\", "/")).strip()
    suffix = Path(name).suffix.lower()
    if suffix not in HTML_SUFFIXES:
        raise ApiError(
            415,
            "not_html",
            f"Not an HTML file: {name or 'upload'} - give a .html or .htm file",
        )
    if len(data) > MAX_PAGE_BYTES:
        raise ApiError(
            413,
            "file_too_big",
            f"File too big: {len(data) / 1024 / 1024:.1f} MB - the limit is 2 MB, "
            "audit a smaller page",
        )
    if not data.strip():
        raise ApiError(
            400, "empty_file", "The file is empty - give a landing-page HTML file"
        )
    if not UPLOAD_NAME.fullmatch(name) or name.startswith("."):
        name = f"page{suffix}"
    folder = upload_dir() / uuid.uuid4().hex
    folder.mkdir(parents=True, exist_ok=False)
    path = folder / name
    path.write_bytes(data)
    return path


def audit_message(path: str, extra: str = "") -> str:
    """The same `audit <path>` line a CLI user types; the path is quoted for spaces."""
    extra = extra.strip()
    return f'audit "{path}"' + (f" {extra}" if extra else "")


def sse(event: dict[str, Any]) -> str:
    return f"event: {event['type']}\nid: {event['seq']}\ndata: {json.dumps(event)}\n\n"


def create_app(
    backend: Backend | None = None, keepalive: float = KEEPALIVE_SECONDS
) -> FastAPI:
    if backend is None:
        load_env()
        configure_tracing()
        key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        backend = Backend(api_key=key, key_source="env")
    app = FastAPI(title="LP Auditor API", version=VERSION)
    app.state.backend = backend

    @app.middleware("http")
    async def guard_and_headers(request: Request, call_next: Any) -> Any:
        if (
            request.url.path.startswith("/api/")
            and request.method not in SAFE_METHODS
            and request.headers.get(CLIENT_HEADER) != "1"
        ):
            return error_response(
                ApiError(403, "client_header", f"Missing {CLIENT_HEADER} header")
            )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = CSP
        return response

    # Added last, so it is the outer layer: error responses also carry CORS headers.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", CLIENT_HEADER, "Last-Event-ID"],
    )

    @app.exception_handler(ApiError)
    async def on_api_error(_: Request, exc: ApiError) -> JSONResponse:
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def on_invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
        text = first.get("msg", "invalid value")
        return error_response(
            ApiError(422, "invalid_request", f"Invalid request: {where} {text}".strip())
        )

    @app.exception_handler(StarletteHTTPException)
    async def on_http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "http_error"
        message = "Not found" if exc.status_code == 404 else "Request failed"
        return error_response(ApiError(exc.status_code, code, message))

    @app.exception_handler(Exception)
    async def on_crash(_: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled API error", exc_info=exc)
        return error_response(classify_error(exc))

    def session() -> Session:
        try:
            return backend.session()
        except ApiError:
            raise
        except Exception as exc:  # startup failures: config, model list, settings
            logger.error("Session start failed", exc_info=exc)
            raise classify_error(exc) from exc

    # ------------------------------------------------------------------ info

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        current = backend.peek_session()
        return {
            "status": "ok",
            "version": VERSION,
            "key_configured": backend.has_key,
            "key_source": backend.key_source,
            "session_ready": current is not None,
            "profile": current.profile
            if current
            else (os.environ.get("PROFILE", "").strip() or "free"),
            "tracing": os.environ.get("LANGSMITH_TRACING", "").lower() == "true",
        }

    @app.get("/api/help")
    def help_text() -> dict[str, str]:
        return {"text": HELP_TEXT}

    @app.post("/api/key")
    def set_key(body: KeyRequest) -> dict[str, Any]:
        try:
            backend.set_key(body.api_key)
        except ApiError:
            raise
        except Exception as exc:
            raise classify_error(exc) from exc
        return {"key_configured": True, "key_source": backend.key_source}

    @app.get("/api/models")
    def models() -> dict[str, Any]:
        return session().models_payload()

    @app.get("/api/cost")
    def cost() -> dict[str, Any]:
        current = backend.peek_session()
        if current is None:
            return cost_payload([])
        return current.cost()

    @app.post("/api/session/new")
    def new_session() -> dict[str, Any]:
        current = backend.peek_session()
        if current is not None:
            current.new_session()
        return {"status": "cleared", "message": "Session cleared."}

    # ------------------------------------------------------------------ audits

    @app.post("/api/audit", status_code=202)
    def audit(body: AuditRequest) -> dict[str, Any]:
        if body.path.strip():
            # Same checks load_page runs inside the graph, done first so a wrong path
            # fails at once with its HTTP status and costs no model call.
            try:
                path, _ = load_page(body.path)
            except Exception as exc:
                raise classify_error(exc) from exc
            message = audit_message(str(path), body.message)
        elif body.message.strip():
            message = body.message.strip()
        else:
            raise ApiError(
                400,
                "empty_message",
                "Type a request, e.g. audit C:\\pages\\landing.html",
            )
        task = session().start_audit(message)
        return {"task_id": task.id, "status": task.status}

    @app.post("/api/audit/upload", status_code=202)
    async def audit_upload(
        file: Annotated[UploadFile, File()],
        message: Annotated[str, Form(max_length=MESSAGE_MAX)] = "",
    ) -> dict[str, Any]:
        current = session()  # fail on a missing key before anything is written
        data = await file.read(MAX_PAGE_BYTES + 1)
        path = save_upload(file.filename or "", data)
        task = current.start_audit(audit_message(str(path), message))
        return {"task_id": task.id, "status": task.status, "page_path": str(path)}

    @app.get("/api/tasks/{task_id}")
    def task_status(task_id: str) -> dict[str, Any]:
        return session_for_task().get_task(task_id).result()

    def session_for_task() -> Session:
        current = backend.peek_session()
        if current is None:
            raise ApiError(404, "task_not_found", "Unknown task id - start a new audit")
        return current

    @app.get("/api/tasks/{task_id}/events")
    def task_events(
        task_id: str,
        stop_on_wait: bool = False,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> StreamingResponse:
        task = session_for_task().get_task(task_id)
        start = int(last_event_id) + 1 if (last_event_id or "").isdigit() else 0

        def stream() -> Iterator[str]:
            index = start
            while True:
                events, over = task.wait_events(index, keepalive, stop_on_wait)
                for event in events:
                    yield sse(event)
                index += len(events)
                if over and index >= len(task.events):
                    return
                if not events:
                    yield ": keepalive\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/tasks/{task_id}/resume")
    def resume(task_id: str, body: ResumeRequest) -> dict[str, Any]:
        task = session_for_task().resume(task_id, body.approve)
        return {"task_id": task.id, "status": task.status}

    # ------------------------------------------------------------------ /summary

    @app.get("/api/summary")
    def summary_preview() -> dict[str, Any]:
        current = session()
        return {
            "has_tasks": bool(current.history),
            "text": current.summary_text(datetime.now()),
        }

    @app.post("/api/summary", status_code=202)
    def summary_start() -> dict[str, Any]:
        task = session().start_summary()
        return {"task_id": task.id, "status": task.status}

    # ------------------------------------------------------------------ RAG extension

    @app.get("/api/rag")
    def rag_info() -> dict[str, Any]:
        rules = load_rules()
        return {
            "method": "BM25 (rank-bm25) over agent/knowledge/rules.md, one chunk per ### rule",
            "count": len(rules),
            "rules": [
                {
                    "id": r.rule_id,
                    "title": r.title,
                    "severity": r.severity,
                    "detected_by_code": r.has_detection,
                }
                for r in rules.values()
            ],
        }

    @app.get("/api/rag/search")
    def rag_search(q: str = "", k: int = 3) -> dict[str, Any]:
        rules = load_rules()
        ids = rule_index().search(q[:MESSAGE_MAX], max(1, min(k, 10)))
        return {
            "query": q,
            "results": [
                {
                    "id": i,
                    "title": rules[i].title,
                    "severity": rules[i].severity,
                    "text": rules[i].text,
                }
                for i in ids
            ],
        }

    mount_ui(app)
    return app


def ui_dir() -> Path | None:
    """The built React UI (desktop/ui/dist), served at / so a browser can use the app
    without the Tauri shell."""
    configured = os.environ.get("LP_UI_DIR", "").strip()
    candidates = [Path(configured)] if configured else []
    candidates.append(
        Path(__file__).resolve().parent.parent / "desktop" / "ui" / "dist"
    )
    for folder in candidates:
        if (folder / "index.html").is_file():
            return folder
    return None


def mount_ui(app: FastAPI) -> None:
    folder = ui_dir()
    if folder is None:
        return
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=folder, html=True), name="ui")


def main() -> None:
    import uvicorn

    if os.environ.get("LP_DEBUG", "").strip() in ("1", "true", "yes"):
        enable_debug_log(app_dir() / LOG_FILE)
    port = int(os.environ.get("LP_API_PORT", "").strip() or DEFAULT_PORT)
    print(f"[INFO] LP Auditor API on http://{HOST}:{port}")
    uvicorn.run(create_app(), host=HOST, port=port, log_level="warning")


if __name__ == "__main__":
    main()
