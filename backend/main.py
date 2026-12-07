"""Raypage application assembly and static frontend."""
from __future__ import annotations
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from . import upload_jobs
from .config import REPO_ROOT, load_settings
from . import __version__
from .archive_lock import archive_lock
from .db import init_db
from .security import GuardMiddleware, LoginLimiter
from .api import public, auth, documents, conversations, workspaces, inboxes
from .api.dependencies import nf, log


def create_app(data_dir=None) -> FastAPI:
    settings = load_settings(data_dir)
    with archive_lock(settings.data_dir):
        init_db(settings)
    worker = upload_jobs.Worker(settings)

    @asynccontextmanager
    async def lifespan(app):
        with archive_lock(settings.data_dir):
            worker.start()
            try:
                yield
            finally:
                worker.stop()

    app = FastAPI(title="Raypage", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.upload_worker = worker
    app.state.settings = settings
    app.state.limiter = LoginLimiter()
    app.add_middleware(GuardMiddleware, settings=settings)

    @app.exception_handler(RequestValidationError)
    async def _validation(request, exc):  # keine Eingabewerte (Passwörter!) zurückspiegeln
        return JSONResponse({"detail": "Ungültige Eingabe."}, status_code=422)

    @app.exception_handler(Exception)
    async def _unhandled(request, exc):
        log.error("Unbehandelter Fehler: %s", type(exc).__name__)
        return JSONResponse({"detail": "Interner Fehler."}, status_code=500)

    public.register_routes(app)
    auth.register_routes(app)
    documents.register_routes(app)
    conversations.register_routes(app)
    workspaces.register_routes(app)
    inboxes.register_routes(app)

    # ---------- Statisches Frontend ----------
    dist = (REPO_ROOT / "frontend" / "dist").resolve()

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   include_in_schema=False)
    def spa(full_path: str, request: Request):
        if request.method not in ("GET", "HEAD") or full_path == "api" or full_path.startswith("api/") or not dist.is_dir():
            raise nf()
        if full_path:
            try:
                candidate = (dist / full_path).resolve()
            except (OSError, ValueError):
                raise nf()
            if candidate.is_relative_to(dist) and candidate.is_file():
                return FileResponse(candidate)
            if "." in full_path.rsplit("/", 1)[-1]:
                raise nf()  # fehlende Assets nicht mit index.html beantworten
        index = dist / "index.html"
        if not index.is_file():
            raise nf()
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
