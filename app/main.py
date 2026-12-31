"""FastAPI application — gallery UI, notebook API, session management, WebSocket proxy."""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel

from .config import AppConfig, NotebookEntry, load_config
from .kernel_proxy import proxy_kernel_websocket
from .notebook_fetcher import get_notebook_json, image_path, notebook_digest, notebook_path, render_preview, sync_all
from .session_manager import (
    NotebookChanged,
    NotebookUnavailable,
    Session,
    SessionLimitError,
    SessionManager,
)

log = logging.getLogger(__name__)
BASE_DIR = os.path.dirname(__file__)

# ── Globals ───────────────────────────────────────────────────────────────────

config: AppConfig
session_mgr: SessionManager


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    global config, session_mgr
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
    )
    config = load_config()
    session_mgr = SessionManager(config)

    log.info("Starting notebook gallery — %d notebook(s) configured", len(config.notebooks))
    config.notebooks = await sync_all(config.cacheDir)

    await session_mgr.delete_leftover_pods()
    asyncio.create_task(session_mgr.reaper_task())
    asyncio.create_task(_periodic_sync())

    yield

    await session_mgr.delete_all()


async def _periodic_sync() -> None:
    while True:
        await asyncio.sleep(3600)
        try:
            config.notebooks = await sync_all(config.cacheDir)
        except Exception as e:
            log.error("Periodic sync error: %s", e)


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(title="Notebook Gallery", lifespan=lifespan)
app.mount(
    "/static",
    StaticFiles(directory=os.path.join(BASE_DIR, "static")),
    name="static",
)
def _build_jinja_env() -> Environment:
    loaders: list[FileSystemLoader] = []
    override_dir = os.environ.get("TEMPLATE_OVERRIDE_DIR")
    if override_dir and os.path.isdir(override_dir):
        present = sorted(os.listdir(override_dir))
        if present:
            log.info("Loading template overrides from %s: %s", override_dir, present)
            loaders.append(FileSystemLoader(override_dir))
    loaders.append(FileSystemLoader(os.path.join(BASE_DIR, "templates")))
    return Environment(loader=ChoiceLoader(loaders), autoescape=select_autoescape(["html", "xml"]))


templates = Jinja2Templates(env=_build_jinja_env())


def _find(notebook_id: str) -> Optional[NotebookEntry]:
    return next((nb for nb in config.notebooks if nb.id == notebook_id), None)


# ── Gallery pages ─────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def gallery(request: Request):
    notebooks = [
        {
            "id": nb.id,
            "name": nb.name,
            "description": nb.description,
            "tags": nb.tags,
            "thumbnail": nb.thumbnail,
        }
        for nb in config.notebooks
    ]
    return templates.TemplateResponse(
        request,
        "gallery.html",
        {"notebooks": notebooks, "theme": config.theme},
    )


@app.get("/notebook/{notebook_id}", response_class=HTMLResponse)
async def notebook_page(request: Request, notebook_id: str, preview: int = 0):
    nb = _find(notebook_id)
    if not nb:
        raise HTTPException(status_code=404, detail="Notebook not found")
    return templates.TemplateResponse(
        request,
        "notebook.html",
        {
            "notebook": {"id": nb.id, "name": nb.name, "tags": nb.tags},
            "theme": config.theme,
            "preview_mode": bool(preview),
            "files_url": f"/api/notebooks/{nb.id}/files/{quote(nb.path.rpartition('/')[0])}/".replace("//", "/"),
        },
    )


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


# ── Notebook API ──────────────────────────────────────────────────────────────

@app.get("/api/notebooks")
async def list_notebooks():
    return [
        {"id": nb.id, "name": nb.name, "description": nb.description, "tags": nb.tags}
        for nb in config.notebooks
    ]


@app.get("/api/notebooks/{notebook_id}/ipynb")
async def get_ipynb(notebook_id: str):
    nb = _find(notebook_id)
    if not nb:
        raise HTTPException(404, "Notebook not found")
    data = get_notebook_json(nb, config.cacheDir)
    if data is None:
        raise HTTPException(503, "Notebook not yet synced — retry shortly")
    return JSONResponse(
        content=data, headers={"X-Notebook-Digest": notebook_digest(data), "Cache-Control": "no-cache"})


@app.get("/api/notebooks/{notebook_id}/preview", response_class=HTMLResponse)
async def notebook_preview(notebook_id: str):
    nb = _find(notebook_id)
    if not nb:
        raise HTTPException(404, "Notebook not found")
    nb_path = notebook_path(nb, config.cacheDir)
    if not nb_path.exists():
        raise HTTPException(503, "Notebook not yet synced")
    return render_preview(nb_path)


@app.get("/api/notebooks/{notebook_id}/files/{path:path}")
async def notebook_image(notebook_id: str, path: str):
    """An image in the notebook's repo, for the pages that show it."""
    nb = _find(notebook_id)
    image = nb and image_path(nb, config.cacheDir, path)
    if not image:
        raise HTTPException(404, "Image not found")
    # An SVG opened by itself could run scripts as this site.
    return FileResponse(image, headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "public, max-age=3600"})


# ── Session API ───────────────────────────────────────────────────────────────
#
# No sign-in: a random cookie identifies the browser, and every route below
# only ever finds sessions that belong to it.

VISITOR_COOKIE = "nb_visitor"


def _new_visitor(request: Request, response: Response) -> str:
    """The browser's cookie, set now if it doesn't have one yet."""
    visitor = request.cookies.get(VISITOR_COOKIE, "")
    if len(visitor) < 32:
        visitor = secrets.token_urlsafe(32)
    https = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto", ""))
    response.set_cookie(
        VISITOR_COOKIE, visitor, max_age=7 * 86400, httponly=True, samesite="lax", secure=https)
    return visitor


def _own_session(session_id: str, request: Request) -> Session:
    s = session_mgr.get_session(session_id, request.cookies.get(VISITOR_COOKIE, ""))
    if not s:
        raise HTTPException(404, "Session not found")
    return s


def _client_ip(request: Request) -> str:
    header = config.sessionDefaults.clientIpHeader
    return (header and request.headers.get(header)) or (request.client.host if request.client else "")


def _public(s: Session) -> dict:
    return {
        "session_id": s.session_id,
        "notebook_id": s.notebook_id,
        "notebook_name": s.notebook_name,
        "notebook_digest": s.notebook_digest,
        "status": s.status,
        "error": s.error,
        "created_at": s.created_at.isoformat(),
        "last_activity": s.last_activity.isoformat(),
    }


class CreateSessionRequest(BaseModel):
    notebook_id: str
    notebook_digest: str


@app.post("/api/sessions", status_code=202)
async def create_session(req: CreateSessionRequest, request: Request, response: Response):
    nb = _find(req.notebook_id)
    if not nb:
        raise HTTPException(404, "Notebook not found")
    try:
        session = await session_mgr.create_session(
            nb, _new_visitor(request, response), _client_ip(request), req.notebook_digest)
    except SessionLimitError as e:
        raise HTTPException(429, str(e))
    except NotebookUnavailable as e:
        raise HTTPException(503, str(e))
    except NotebookChanged as e:
        raise HTTPException(409, str(e))
    except Exception:
        log.exception("Could not start a session for %s", nb.id)
        raise HTTPException(503, "The notebook couldn't start. Try again later.")
    return _public(session)


@app.get("/api/sessions")
async def list_sessions(request: Request):
    return [_public(s) for s in session_mgr.list_sessions(request.cookies.get(VISITOR_COOKIE, ""))]


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str, request: Request):
    return _public(_own_session(session_id, request))


@app.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str, request: Request):
    await session_mgr.delete_session(_own_session(session_id, request).session_id)
    return {"deleted": True}


@app.post("/api/sessions/{session_id}/interrupt")
async def interrupt_session(session_id: str, request: Request):
    if not await session_mgr.interrupt_kernel(_own_session(session_id, request)):
        raise HTTPException(409, "Session isn't running")
    return {"interrupted": True}


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws/kernel/{session_id}")
async def kernel_ws(websocket: WebSocket, session_id: str):
    # Browsers send cookies with cross-site WebSockets, so check who's asking.
    if urlsplit(websocket.headers.get("origin", "")).netloc != websocket.headers.get("host"):
        await websocket.close(code=4003, reason="Wrong origin")
        return
    session = session_mgr.get_session(session_id, websocket.cookies.get(VISITOR_COOKIE, ""))
    if not session or session.status != "running":
        await websocket.close(code=4004, reason="Session not found or not ready")
        return
    await proxy_kernel_websocket(websocket, session)
