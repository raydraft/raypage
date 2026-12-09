"""Raypage application assembly and static frontend."""
from __future__ import annotations
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from . import upload_jobs, token_budget
from .config import REPO_ROOT, load_settings
from . import __version__
from .updates import UpdateChecker
from .archive_lock import archive_lock
from .db import DATABASE_ERRORS, init_db, connect
from .storage.lease import DatabaseLease, LeaseLost
from .storage.transactions import CommitUncertain
from .storage.postgres import InvalidText
from .security import GuardMiddleware, LoginLimiter
from .mfa import MFAKeyError
from .access import AccessRevoked, ResponseAccessMiddleware
from .api import public, auth, documents, conversations, workspaces, inboxes, admin
from .api.dependencies import nf, log


def create_app(data_dir=None) -> FastAPI:
    settings = load_settings(data_dir)
    init_db(settings)
    database_lease = DatabaseLease(settings)
    worker = upload_jobs.Worker(settings, lease=database_lease)

    @asynccontextmanager
    async def lifespan(app):
        with archive_lock(settings.data_dir), database_lease:
            if database_lease.users == 1:
                with connect(settings.database_url, guard=database_lease.check) as conn:
                    token_budget.recover_interrupted(conn)
            worker.start()
            try:
                yield
            finally:
                worker.stop()

    app = FastAPI(title="Raypage", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.upload_worker = worker
    app.state.settings = settings
    app.state.update_checker = UpdateChecker(settings.update_checks)
    app.state.database_lease = database_lease
    app.state.limiter = LoginLimiter()
    app.state.credentials_limiter = LoginLimiter(limit=10, window=300)
    app.state.mfa_limiter = LoginLimiter(limit=5, window=300)
    app.add_middleware(ResponseAccessMiddleware, settings=settings)
    app.add_middleware(GuardMiddleware, settings=settings)

    @app.exception_handler(token_budget.BudgetError)
    async def _budget_exceeded(request, exc):
        return JSONResponse({'detail': exc.message}, status_code=exc.status, headers={'Cache-Control': 'no-store'})

    @app.exception_handler(AccessRevoked)
    async def _access_revoked(request, exc):
        return JSONResponse({'detail': exc.message}, status_code=exc.status, headers={'Cache-Control': 'no-store'})

    @app.exception_handler(RequestValidationError)
    async def _validation(request, exc):  # keine Eingabewerte (Passwörter!) zurückspiegeln
        return JSONResponse({"detail": "Ungültige Eingabe."}, status_code=422)

    @app.exception_handler(Exception)
    async def _unhandled(request, exc):
        log.error("Unbehandelter Fehler: %s", type(exc).__name__)
        return JSONResponse({"detail": "Interner Fehler."}, status_code=500)

    # PostgreSQL errors can contain row contents. Handle them inside the exception
    # middleware so Uvicorn does not receive and log the original driver traceback.
    for error_type in DATABASE_ERRORS:
        app.add_exception_handler(error_type, _unhandled)

    @app.exception_handler(CommitUncertain)
    async def _uncertain(request, exc):
        return JSONResponse({"detail": "Die Speicherbestätigung fehlt. Bitte prüfe den Eingang und versuche es erneut."}, status_code=503)

    @app.exception_handler(LeaseLost)
    async def _lease_lost(request, exc):
        return JSONResponse({"detail": "Die Datenbankverbindung wurde unterbrochen. Bitte starte Raypage neu."}, status_code=503)

    @app.exception_handler(InvalidText)
    async def _invalid_text(request, exc):
        return JSONResponse({"detail": "Die Eingabe enthält ungültige Steuerzeichen."}, status_code=422)

    @app.exception_handler(MFAKeyError)
    async def _mfa_key_unavailable(request, exc):
        log.error('%s', exc)
        return JSONResponse({'detail': 'Die Authenticator-Prüfung ist vorübergehend nicht verfügbar. Verwende einen Wiederherstellungscode oder wende dich an den Betreiber.'},
                            status_code=503, headers={'Cache-Control': 'no-store'})

    public.register_routes(app)
    auth.register_routes(app)
    documents.register_routes(app)
    conversations.register_routes(app)
    workspaces.register_routes(app)
    inboxes.register_routes(app)
    admin.register_routes(app)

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
