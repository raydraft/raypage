"""Re-extract an existing PDF; atomically replace text, positions and embeddings."""
from __future__ import annotations

import importlib
import json
from pathlib import Path

from . import extraction
from .inference import load_config
from .document_lifecycle import bump_revision, capture_pending
from .ingest import IngestError
from .access import AccessRevoked
from .security import new_id, now_iso


def source(conn, workspace_id, user_id, version_id):
    conn.check_access()
    row = conn.execute("SELECT v.*,d.id AS did FROM versions v JOIN documents d ON d.id=v.document_id "
                       "JOIN workspace_members m ON m.workspace_id=d.workspace_id "
                       "WHERE v.id=? AND d.workspace_id=? AND m.user_id=? AND d.deleted_at IS NULL AND d.purge_pending=0",
                       (version_id, workspace_id, user_id)).fetchone()
    if row is None:
        raise IngestError(404, "Dokument nicht gefunden oder nicht mehr zugänglich.")
    if capture_pending(conn, row["did"]):
        raise IngestError(409, "Bitte zuerst die laufende Dokumenterfassung abschließen.")
    return row


def refresh(conn, settings, job, progress):
    wid, uid, vid = job["workspace_id"], job["user_id"], job["result_version_id"]
    row = source(conn, wid, uid, vid)
    path = Path(row["file_path"]).resolve()
    if not path.is_relative_to(settings.uploads_dir.resolve()) or not path.is_file():
        raise IngestError(404, "Die Originaldatei ist nicht verfügbar.")
    try:
        prepared = extraction.prepare(path.read_bytes(), progress=progress, refresh_scans=True)
    except extraction.ExtractionError as exc:
        raise IngestError(422, str(exc)) from None
    chunks = extraction.build_chunks(prepared.units)
    if not chunks or prepared.page_count != row["page_count"]:
        raise IngestError(422, "Die neue Texterkennung ist unvollständig. Der bisherige Text bleibt erhalten.")
    # A blank page may stay blank, but never silently lose a formerly readable page.
    old_pages = {r[0] for r in conn.execute("SELECT DISTINCT page FROM chunks WHERE version_id=? AND trim(text)<>''", (vid,))}
    if not old_pages <= {c["page"] for c in chunks}:
        raise IngestError(422, "Auf einer bisher lesbaren Seite wurde kein Text erkannt. Der bisherige Text bleibt erhalten.")
    source(conn, wid, uid, vid)
    progress("indexing", prepared.page_count, prepared.page_count)
    embeddings = [None] * len(chunks)
    embedding_space = None
    warning = None
    try:
        rag = importlib.import_module("backend.rag")
        vectors = []
        for offset in range(0, len(chunks), 24):
            source(conn, wid, uid, vid)
            vectors.extend(rag._embed([c["text"] for c in chunks[offset:offset + 24]]))
        if len(vectors) != len(chunks):
            raise ValueError("Invalid embeddings")
        embedding_space = load_config().embedding_space
        embeddings = [json.dumps(v) for v in vectors]
    except (IngestError, AccessRevoked):
        raise
    except Exception:
        warning = "Der Text wurde erneuert; der Suchindex ist nur per Stichwort verfügbar. Du kannst die Suche später erneut aufbauen."
    progress("saving", prepared.page_count, prepared.page_count)
    conn.begin_write()
    try:
        current = source(conn, wid, uid, vid)
        if current["file_path"] != row["file_path"] or current["sha256"] != row["sha256"]:
            raise IngestError(409, "Die Dokumentdatei hat sich während der Verarbeitung geändert.")
        conn.execute("DELETE FROM chunks WHERE version_id=?", (vid,))
        conn.executemany("INSERT INTO chunks(id,version_id,page,text,boxes,lines,embedding,embedding_space) VALUES(?,?,?,?,?,?,?,?)",
                         [(new_id(), vid, c["page"], c["text"], json.dumps(c["boxes"]),
                           json.dumps(c.get("lines", [])), embedding, embedding_space) for c, embedding in zip(chunks, embeddings)])
        conn.execute("UPDATE versions SET index_status=? WHERE id=?", ("keyword_only" if warning else "ready", vid))
        conn.execute("UPDATE upload_jobs SET saved_at=?,status='done',stage='done',warning=?,error=NULL,updated_at=? WHERE id=?",
                     (now_iso(), warning, now_iso(), job["id"]))
        bump_revision(conn, wid)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return warning
