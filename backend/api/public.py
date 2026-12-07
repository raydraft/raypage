"""Health, licensing and scan separator."""
from __future__ import annotations
import importlib
from fastapi import Depends
from fastapi.responses import FileResponse, JSONResponse
from ..config import REPO_ROOT
from .. import __version__
from .dependencies import NO_STORE, get_user



def register_routes(app):
    # ---------- öffentlich ----------
    @app.get("/api/health")
    def health():
        status = {"token_configured": False, "configured": False, "provider": "", "chat_model": "", "embedding_model": ""}
        try:
            got = importlib.import_module("backend.rag").get_config_status()
            status.update({k: got[k] for k in status if k in got})
            status["token_configured"] = bool(status["token_configured"])
        except Exception:
            pass
        worker = app.state.upload_worker
        healthy = bool(app.state.database_lease.healthy and worker.thread and worker.thread.is_alive() and worker.ready.is_set())
        return JSONResponse({"ok": healthy, "worker_ready": healthy, "version": __version__, **status,
                             **({} if healthy else {"detail": "Die Hintergrundverarbeitung ist noch nicht bereit oder wird nach einem Fehler neu gestartet."})},
                            status_code=200 if healthy else 503)

    @app.get("/api/license")
    def license_text():
        return FileResponse(REPO_ROOT / "LICENSE", media_type="text/plain")

    @app.get("/api/scan/separator")
    def scan_separator(user=Depends(get_user)):
        return FileResponse(
            REPO_ROOT / "assets" / "raypage-trennblatt.pdf",
            media_type="application/pdf",
            headers={**NO_STORE, "Content-Disposition": 'inline; filename="raypage-trennblatt.pdf"'},
        )

