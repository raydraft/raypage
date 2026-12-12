"""Upload, document lifecycle, scan capture and original pages."""
from __future__ import annotations
import json
import re
from pathlib import Path
from urllib.parse import quote
from fastapi import Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from .. import extraction, scan_import, scan_capture, title_suggestions, upload_jobs
from ..config import Settings
from .. import document_lifecycle as lifecycle
from ..demo import import_demo
from ..document_lifecycle import ACTIVE_SQL, CAPTURE_PENDING_SQL, LifecycleError
from ..ingest import IngestError, clean_filename, ingest, reindex
from ..security import now_iso
from .dependencies import NO_STORE, get_conn, get_ctx, get_write_ctx, get_owner_ctx, nf, valid_id
from .schemas import CaptureFieldsIn, CapturePlanIn, MoveDocumentsIn, OCRRefreshIn, PermanentIn, ScanPlanIn, TitleSuggestionIn


def version_shape(r, conn, *, mismatch=None) -> dict:
    from ..inference import InferenceError, load_config
    status = r["index_status"]
    if status in {"ready", "indexed"}:
        if mismatch is None:
            try:
                space = load_config().embedding_space
                mismatch = conn.execute("SELECT 1 FROM chunks WHERE version_id=? AND "
                                        "(embedding IS NULL OR embedding_space IS NULL OR embedding_space<>?) LIMIT 1",
                                        (r["id"], space)).fetchone() is not None
            except InferenceError:
                mismatch = True
        if mismatch:
            status = "keyword_only"
    return {"id": r["id"], "number": r["number"], "filename": r["filename"], "page_count": r["page_count"],
            "created_at": r["created_at"], "note": r["note"], "index_status": status}

def fetch_documents(conn, workspace_id: str, document_id: str | None = None, trashed: bool = False,
                    user_id: str | None = None) -> list[dict]:
    """Standard: nur aktive Dokumente. trashed=True: nur Papierkorb (inkl. purge_pending), nach Löschzeit."""
    from ..inference import InferenceError, load_config
    try:
        space = load_config().embedding_space
    except InferenceError:
        space = None
    sql = (
        "SELECT d.id AS d_id, d.title, d.created_at AS d_created, d.deleted_at, d.purge_pending, "
        f"d.sender,d.designation,d.document_date,{CAPTURE_PENDING_SQL} AS capture_pending, "
        "(SELECT COUNT(*) FROM versions x WHERE x.document_id=d.id) AS version_count, v.*, "
        "EXISTS(SELECT 1 FROM chunks c WHERE c.version_id=v.id AND "
        "(c.embedding IS NULL OR c.embedding_space IS NULL OR c.embedding_space<>?)) AS embedding_mismatch, "
        f"EXISTS(SELECT 1 FROM upload_jobs j WHERE j.workspace_id=? AND j.user_id=? AND j.result_version_id=v.id AND {upload_jobs.REVIEW_PENDING_SQL}) AS capture_required "
        "FROM documents d JOIN versions v ON v.document_id=d.id "
        "AND v.number=(SELECT MAX(number) FROM versions WHERE document_id=d.id) WHERE d.workspace_id=?")
    sql += " AND (d.deleted_at IS NOT NULL OR d.purge_pending=1)" if trashed else f" AND {ACTIVE_SQL}"
    args = [space, workspace_id, user_id, workspace_id]
    if document_id:
        sql += " AND d.id=?"
        args.append(document_id)
    sql += (" ORDER BY d.deleted_at DESC, d.rowid DESC" if trashed else " ORDER BY v.created_at DESC, d.rowid DESC")
    return [{"id": r["d_id"], "title": r["title"], "created_at": r["d_created"],
             "version_count": r["version_count"], "latest_version": version_shape(r, conn, mismatch=space is None or bool(r['embedding_mismatch'])),
             "deleted_at": r["deleted_at"], "purge_pending": bool(r["purge_pending"]),
             "sender": r["sender"], "designation": r["designation"], "document_date": r["document_date"],
             "capture_pending": bool(r["capture_pending"]),
             "capture_required": bool(r['capture_required'])}
            for r in conn.execute(sql, args)]

def owned_version(conn, workspace_id: str, version_id: str):
    row = conn.execute(
        "SELECT v.*, d.title AS doc_title FROM versions v JOIN documents d ON d.id=v.document_id "
        f"WHERE v.id=? AND d.workspace_id=? AND {ACTIVE_SQL}", (valid_id(version_id), workspace_id)).fetchone()
    if row is None:
        raise nf()
    return row

def pdf_path_for(settings: Settings, row) -> Path:
    p = Path(row["file_path"]).resolve()
    if not p.is_relative_to(settings.uploads_dir.resolve()) or not p.is_file():
        raise nf()
    return p


def register_routes(app):
    settings = app.state.settings
    worker = app.state.upload_worker
    # ---------- Dokumente ----------
    @app.post("/api/upload-jobs", status_code=202)
    def create_upload_job(file: UploadFile = File(...), request_id: str = Form(...),
                          title: str | None = Form(None), document_id: str | None = Form(None),
                          note: str | None = Form(None), ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        jid = valid_id(request_id)
        did = valid_id(document_id) if document_id else None
        data = file.file.read(extraction.MAX_BYTES + 1)
        try:
            result = upload_jobs.enqueue(conn, settings, ctx["workspace_id"], ctx["id"], jid,
                                         file.filename, data, title, did, note)
        except IngestError as exc:
            raise HTTPException(exc.status, exc.message)
        worker.wake.set()
        return JSONResponse(result, status_code=202, headers=NO_STORE)

    @app.get("/api/upload-jobs")
    def list_upload_jobs(ctx=Depends(get_ctx), conn=Depends(get_conn)):
        pending_review = upload_jobs.REVIEW_PENDING_SQL if ctx["role"] != "viewer" else "FALSE"
        rows = conn.execute(
            "SELECT j.* FROM upload_jobs j WHERE j.workspace_id=? AND j.user_id=? AND "
            f"({pending_review} OR j.status IN ('queued','running') OR j.id IN "
            "(SELECT id FROM upload_jobs WHERE workspace_id=? AND user_id=? AND dismissed_at IS NULL "
            "ORDER BY created_at DESC,rowid DESC LIMIT 100)) "
            "ORDER BY (j.status IN ('queued','running')) DESC,j.created_at DESC,j.rowid DESC",
            (ctx["workspace_id"], ctx["id"], ctx["workspace_id"], ctx["id"])).fetchall()
        return JSONResponse([upload_jobs.shape(conn, row) for row in rows], headers=NO_STORE)

    @app.delete("/api/upload-jobs/{job_id}")
    def dismiss_upload_job(job_id: str, ctx=Depends(get_ctx), conn=Depends(get_conn)):
        try:
            row = upload_jobs.owned(conn, ctx["workspace_id"], ctx["id"], valid_id(job_id))
        except IngestError as exc:
            raise HTTPException(exc.status, exc.message)
        if row["status"] not in {"done", "failed"}:
            raise HTTPException(409, "Der Auftrag läuft noch und kann nur minimiert werden.")
        if ctx["role"] != "viewer" and upload_jobs.shape(conn, row)["needs_review"]:
            raise HTTPException(409, "Bitte zuerst die Dokumenterfassung abschließen oder das Dokument in den Papierkorb verschieben.")
        conn.execute("UPDATE upload_jobs SET dismissed_at=? WHERE id=?", (now_iso(), row["id"]))
        return {"ok": True}

    @app.get("/api/documents")
    def list_documents(trashed: bool = False, ctx=Depends(get_ctx), conn=Depends(get_conn)):
        return JSONResponse(fetch_documents(conn, ctx["workspace_id"], trashed=trashed, user_id=ctx["id"]), headers=NO_STORE)

    @app.post("/api/documents")
    def upload_document(file: UploadFile = File(...), title: str | None = Form(None),
                        document_id: str | None = Form(None), note: str | None = Form(None),
                        ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        if document_id:
            document_id = valid_id(document_id)
        data = file.file.read(extraction.MAX_BYTES + 1)
        try:
            res = ingest(conn, settings, ctx["workspace_id"], ctx["id"], file.filename or "dokument", data,
                         title=title, document_id=document_id or None, note=note)
        except IngestError as e:
            raise HTTPException(e.status, e.message)
        docs = fetch_documents(conn, ctx["workspace_id"], res["document_id"])
        vrow = conn.execute("SELECT * FROM versions WHERE id=?", (res["version_id"],)).fetchone()
        if not docs or vrow is None:  # zwischenzeitlich in den Papierkorb gelegt/gelöscht
            raise HTTPException(409, "Das Dokument wurde währenddessen gelöscht. Bitte erneut versuchen.")
        doc, ver = docs[0], version_shape(vrow, conn)
        out = {"document": doc, "version": ver}
        if res["warning"]:
            out["warning"] = res["warning"]
        return out

    @app.get("/api/documents/{document_id}/versions")
    def list_versions(document_id: str, ctx=Depends(get_ctx), conn=Depends(get_conn)):
        if conn.execute(f"SELECT 1 FROM documents d WHERE d.id=? AND d.workspace_id=? AND {ACTIVE_SQL}",
                        (valid_id(document_id), ctx["workspace_id"])).fetchone() is None:
            raise nf()
        rows = conn.execute("SELECT * FROM versions WHERE document_id=? ORDER BY number DESC", (document_id,))
        return [version_shape(r, conn) for r in rows]

    def lifecycle_call(fn, *args):
        try:
            fn(*args)
        except LifecycleError as e:
            raise HTTPException(e.status, e.message)
        return JSONResponse({"ok": True}, headers=NO_STORE)

    @app.post("/api/documents/{document_id}/trash")
    def trash_document(document_id: str, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        return lifecycle_call(lifecycle.trash_document, conn, ctx["workspace_id"], ctx["id"], valid_id(document_id))

    @app.post("/api/documents/{document_id}/restore")
    def restore_document(document_id: str, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        return lifecycle_call(lifecycle.restore_document, conn, ctx["workspace_id"], ctx["id"], valid_id(document_id))

    @app.post("/api/documents/move")
    def move_documents(body: MoveDocumentsIn, ctx=Depends(get_owner_ctx), conn=Depends(get_conn)):
        """Source workspace from the request context; the target is checked inside the transaction."""
        target = valid_id(body.target_workspace_id)
        try:
            result = lifecycle.move_documents(conn, ctx["workspace_id"], ctx["id"], target,
                                              [valid_id(item) for item in body.document_ids])
        except LifecycleError as e:
            raise HTTPException(e.status, e.message)
        return JSONResponse(result, headers=NO_STORE)

    @app.delete("/api/documents/{document_id}/permanent")
    def permanent_delete(document_id: str, body: PermanentIn | None = None, ctx=Depends(get_owner_ctx),
                         conn=Depends(get_conn)):
        valid_id(document_id)
        if ctx["role"] != "owner":
            raise HTTPException(403, "Nur der Besitzer des Workspaces darf das.")
        if body is None:
            raise HTTPException(422, "Ungültige Eingabe.")
        return lifecycle_call(lifecycle.purge_document, conn, settings.uploads_dir, ctx["workspace_id"], ctx["id"],
                              document_id, body.confirm_title)

    @app.post("/api/versions/{version_id}/ocr", status_code=202)
    def refresh_ocr(version_id: str, body: OCRRefreshIn, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        try:
            result = upload_jobs.enqueue_ocr(conn, ctx["workspace_id"], ctx["id"],
                                             valid_id(body.request_id), valid_id(version_id))
        except IngestError as exc:
            raise HTTPException(exc.status, exc.message)
        worker.wake.set()
        return JSONResponse(result, status_code=202, headers=NO_STORE)

    @app.post("/api/versions/{version_id}/reindex")
    def reindex_version(version_id: str, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        owned_version(conn, ctx["workspace_id"], version_id)
        try:
            status, warning = reindex(conn, version_id)
        except IngestError as e:
            raise HTTPException(e.status, e.message)
        if conn.execute(f"SELECT 1 FROM versions v JOIN documents d ON d.id=v.document_id WHERE v.id=? AND {ACTIVE_SQL}",
                        (version_id,)).fetchone() is None:
            raise HTTPException(409, "Das Dokument wurde währenddessen gelöscht.")
        return JSONResponse({"index_status": status, "warning": warning}, headers=NO_STORE)

    @app.post("/api/versions/{version_id}/title-suggestion")
    def suggest_title(version_id: str, body: TitleSuggestionIn, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        try:
            result = title_suggestions.suggest(conn, settings, ctx["workspace_id"], ctx["id"],
                                               valid_id(version_id), body.pages)
        except IngestError as e:
            raise HTTPException(e.status, e.message)
        return JSONResponse(result, headers=NO_STORE)

    @app.get("/api/versions/{version_id}/scan-import")
    def get_capture(version_id: str, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        try:
            result = scan_capture.get_for_version(conn, settings, ctx["workspace_id"], ctx["id"], valid_id(version_id))
        except IngestError as e:
            raise HTTPException(e.status, e.message)
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/api/versions/{version_id}/scan-import")
    def begin_capture(version_id: str, body: CapturePlanIn, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        try:
            result = scan_capture.begin(conn, settings, ctx["workspace_id"], ctx["id"], valid_id(version_id),
                                        [g.pages for g in body.groups], body.excluded_pages)
        except IngestError as e:
            raise HTTPException(e.status, e.message)
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/api/scan-imports/{import_id}/items/{item_id}")
    def save_capture(import_id: str, item_id: str, body: CaptureFieldsIn, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        try:
            result = scan_capture.save_item(conn, settings, ctx["workspace_id"], ctx["id"],
                                            valid_id(import_id), valid_id(item_id), body.model_dump())
        except IngestError as e:
            raise HTTPException(e.status, e.message)
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/api/versions/{version_id}/scan-preview")
    def scan_preview(version_id: str, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        try:
            result = scan_import.analyze(conn, settings, ctx["workspace_id"], ctx["id"], valid_id(version_id))
        except IngestError as e:
            raise HTTPException(e.status, e.message)
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/api/versions/{version_id}/scan-commit")
    def scan_commit(version_id: str, body: ScanPlanIn, ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        try:
            result = scan_import.commit(conn, settings, ctx["workspace_id"], ctx["id"], valid_id(version_id),
                                        [g.model_dump() for g in body.groups], body.excluded_pages)
        except IngestError as e:
            raise HTTPException(e.status, e.message)
        return JSONResponse(result, headers=NO_STORE)

    @app.get("/api/versions/{version_id}/pages/{page}")
    def get_page(version_id: str, page: int, ctx=Depends(get_ctx), conn=Depends(get_conn)):
        v = owned_version(conn, ctx["workspace_id"], version_id)
        if page < 1 or page > v["page_count"]:
            raise nf("Seite nicht gefunden.")
        path = pdf_path_for(settings, v)
        import pymupdf as fitz
        doc = fitz.open(str(path))
        try:
            r = doc[page - 1].rect
            w, h, _ = extraction.render_dims(r.width, r.height)
        finally:
            doc.close()
        blocks = [{"text": c["text"], "boxes": json.loads(c["boxes"])} for c in conn.execute(
            "SELECT text,boxes FROM chunks WHERE version_id=? AND page=? ORDER BY rowid", (version_id, page))]
        return JSONResponse({"page": page, "width": w, "height": h,
                             "image_url": f"/api/versions/{version_id}/pages/{page}/image?workspace_id={ctx['workspace_id']}",
                             "blocks": blocks},
                            headers=NO_STORE)

    @app.get("/api/versions/{version_id}/pages/{page}/image")
    def get_page_image(version_id: str, page: int, ctx=Depends(get_ctx), conn=Depends(get_conn)):
        v = owned_version(conn, ctx["workspace_id"], version_id)
        if page < 1 or page > v["page_count"]:
            raise nf("Seite nicht gefunden.")
        try:
            png, _, _ = extraction.render_page_png(str(pdf_path_for(settings, v)), page)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(500, "Die Seite konnte nicht dargestellt werden.")
        return Response(png, media_type="image/png", headers=NO_STORE)

    @app.get("/api/versions/{version_id}/file")
    def get_file(version_id: str, ctx=Depends(get_ctx), conn=Depends(get_conn)):
        v = owned_version(conn, ctx["workspace_id"], version_id)
        path = pdf_path_for(settings, v)
        stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", clean_filename(v["filename"]))
        name = stem + ".pdf"
        ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", name) or "dokument.pdf"
        headers = {**NO_STORE,
                   "Content-Disposition": f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"}
        return FileResponse(path, media_type="application/pdf", headers=headers)

    # ---------- Demo ----------
    @app.post("/api/demo")
    def demo(ctx=Depends(get_write_ctx), conn=Depends(get_conn)):
        try:
            count, warnings = import_demo(conn, settings, ctx["workspace_id"], ctx["id"])
        except IngestError as e:
            raise HTTPException(e.status, e.message)
        out: dict = {"count": count}
        if warnings:
            out["warning"] = " ".join(warnings)
        return out

