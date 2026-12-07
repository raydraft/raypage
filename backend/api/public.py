"""Health, licensing and public source offer."""
from __future__ import annotations
import importlib
from fastapi import Depends, Response
from fastapi.responses import FileResponse, JSONResponse
from ..config import REPO_ROOT
from .. import __version__
from ..source_release import source_zip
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
        healthy = bool(worker.thread and worker.thread.is_alive() and worker.ready.is_set())
        return JSONResponse({"ok": healthy, "worker_ready": healthy, "version": __version__, **status,
                             **({} if healthy else {"detail": "Die Hintergrundverarbeitung ist noch nicht bereit oder wird nach einem Fehler neu gestartet."})},
                            status_code=200 if healthy else 503)

    @app.get("/api/license")
    def license_text():
        return FileResponse(REPO_ROOT / "LICENSE", media_type="text/plain")

    @app.get("/api/source")
    def source_offer():
        name = f"raypage-{__version__}-source.zip"
        built = REPO_ROOT / "release" / name
        if built.is_file():
            return FileResponse(built, media_type="application/zip", filename=name)
        # Local development has no image build. Only explicitly listed source
        # files may be offered, never the private working directory as a whole.
        return Response(source_zip(REPO_ROOT), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/scan/separator")
    def scan_separator(user=Depends(get_user)):
        return FileResponse(
            REPO_ROOT / "assets" / "raypage-trennblatt.pdf",
            media_type="application/pdf",
            headers={**NO_STORE, "Content-Disposition": 'inline; filename="raypage-trennblatt.pdf"'},
        )

