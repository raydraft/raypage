"""Upload-Pipeline: validieren, extrahieren, speichern, versionieren, indexieren."""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import unicodedata

from .storage.transactions import COMMIT_FAILURES, commit_files
from .storage.postgres import validate_text
from .storage.lease import LeaseLost
from .access import AccessRevoked, membership
from .permissions import permits
from .administration import record_document

from . import extraction
from .document_lifecycle import capture_pending, bump_revision
from .config import Settings
from .db import INTEGRITY_ERRORS, DATABASE_ERRORS
from .security import new_id, now_iso


TRASHED_MSG = "Das Dokument liegt im Papierkorb oder wurde gelöscht. Bitte erneut versuchen."


class IngestError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def clean_filename(name: str | None) -> str:
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C").strip()
    return (name or "dokument")[:200]


def _write(path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except BaseException:
        # This call created the file exclusively; remove its incomplete bytes.
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def _index(conn, version_id: str) -> str | None:
    warning: str | None
    failed = False
    try:
        rag = importlib.import_module("backend.rag")
        warning = rag.index_version(conn, version_id)
    except AccessRevoked:
        raise
    except Exception:
        failed = True
        warning = ("Das Dokument wurde gespeichert, konnte aber nicht semantisch indexiert werden. "
                   "Die Stichwortsuche bleibt verfügbar.")
    status = conn.execute("SELECT index_status FROM versions WHERE id=?", (version_id,)).fetchone()
    if status is None:
        raise IngestError(409, TRASHED_MSG)
    if failed or status["index_status"] == "pending":
        conn.execute("UPDATE versions SET index_status=? WHERE id=?",
                     ("keyword_only" if (failed or warning) else "ready", version_id))
    return warning or None


def reindex(conn, version_id: str) -> tuple[str, str | None]:
    """Indexiert eine Version erneut; das Dokument bleibt bei Fehlern erhalten."""
    warning = _index(conn, version_id)
    row = conn.execute(
        "SELECT v.index_status FROM versions v JOIN documents d ON d.id=v.document_id "
        "WHERE v.id=? AND d.deleted_at IS NULL AND d.purge_pending=0", (version_id,)).fetchone()
    if row is None:
        raise IngestError(409, TRASHED_MSG)
    return row["index_status"], warning


def _is_member(conn, workspace_id: str, user_id: str) -> bool:
    row = membership(conn, workspace_id, user_id)
    return row is not None and permits(row['role'], 'documents.write')


def ingest(conn, settings: Settings, workspace_id: str, user_id: str, filename: str,
           data: bytes, title: str | None = None, document_id: str | None = None, note: str | None = None,
           demo_key: str | None = None, progress=None, job_id: str | None = None) -> dict:
    """Speichert in `workspace_id`; `user_id` ist nur der Ersteller und muss Mitglied sein."""
    filename = clean_filename(filename)
    note = (note or "").strip()[:500] or None
    validate_text((filename, title, note))
    sha = hashlib.sha256(data).hexdigest()

    if not _is_member(conn, workspace_id, user_id):
        raise IngestError(404, "Nicht gefunden.")
    if document_id is not None:
        doc = conn.execute("SELECT id,deleted_at,purge_pending FROM documents WHERE id=? AND workspace_id=?",
                           (document_id, workspace_id)).fetchone()
        if doc is None:
            raise IngestError(404, "Dokument nicht gefunden.")
        if doc["deleted_at"] is not None or doc["purge_pending"]:
            raise IngestError(409, TRASHED_MSG)
        if capture_pending(conn, document_id):
            raise IngestError(409, "Bitte zuerst die laufende Dokumenterfassung abschließen.")
        if conn.execute("SELECT 1 FROM versions WHERE document_id=? AND sha256=?", (document_id, sha)).fetchone():
            raise IngestError(409, "Diese Datei ist bereits als Version dieses Dokuments vorhanden.")

    try:
        prep = extraction.prepare(data, progress=progress) if progress else extraction.prepare(data)
    except extraction.ExtractionError as e:
        raise IngestError(422, str(e))
    chunks = extraction.build_chunks(prep.units)
    if not chunks:
        raise IngestError(422, "Im Dokument wurde kein Text gefunden.")

    version_id = new_id()
    pdf_path = settings.uploads_dir / f"{version_id}.pdf"
    orig_path = None
    written: list = []
    if progress:
        progress("saving", prep.page_count, prep.page_count)
    try:
        _write(pdf_path, prep.pdf_bytes)
        written.append(pdf_path)
        if prep.mime != "application/pdf":
            orig_path = settings.uploads_dir / f"{version_id}.orig"
            _write(orig_path, data)
            written.append(orig_path)

        conn.begin_write()
        try:
            created = now_iso()
            # Mitgliedschaft (und Dokumentzugehörigkeit) unter Schreibsperre erneut prüfen: ein lange
            # laufender Upload darf nach einem Entzug nichts mehr festschreiben.
            if not _is_member(conn, workspace_id, user_id):
                raise IngestError(404, "Nicht gefunden.")
            if document_id is None:
                document_id = new_id()
                t = (title or "").strip() or re.sub(r"\.[A-Za-z0-9]{1,5}$", "", filename)
                conn.execute("INSERT INTO documents(id,user_id,title,created_at,demo_key,workspace_id) "
                             "VALUES(?,?,?,?,?,?)", (document_id, user_id, t[:200], created, demo_key, workspace_id))
                number = 1
            else:
                doc = conn.execute("SELECT deleted_at,purge_pending FROM documents WHERE id=? AND workspace_id=?",
                                   (document_id, workspace_id)).fetchone()
                if doc is None:
                    raise IngestError(404, "Dokument nicht gefunden.")
                if doc["deleted_at"] is not None or doc["purge_pending"]:
                    raise IngestError(409, TRASHED_MSG)
                if capture_pending(conn, document_id):
                    raise IngestError(409, "Bitte zuerst die laufende Dokumenterfassung abschließen.")
                if conn.execute("SELECT 1 FROM versions WHERE document_id=? AND sha256=?",
                                (document_id, sha)).fetchone():
                    raise IngestError(409, "Diese Datei ist bereits als Version dieses Dokuments vorhanden.")
                number = conn.execute("SELECT COALESCE(MAX(number),0)+1 FROM versions WHERE document_id=?",
                                      (document_id,)).fetchone()[0]
            conn.execute(
                "INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,page_count,"
                "created_at,note,index_status,original_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (version_id, document_id, number, filename, str(pdf_path), prep.mime, sha, prep.page_count,
                 created, note, "pending", str(orig_path) if orig_path else None))
            conn.executemany(
                "INSERT INTO chunks(id,version_id,page,text,boxes,embedding,lines) VALUES(?,?,?,?,?,NULL,?)",
                [(new_id(), version_id, c["page"], c["text"], json.dumps(c["boxes"]),
                  json.dumps(c.get("lines", []))) for c in chunks])
            if job_id:
                # Atomic link prevents a restarted worker from creating the same document twice.
                updated = conn.execute("UPDATE upload_jobs SET result_document_id=?,result_version_id=?,saved_at=? "
                                       "WHERE id=? AND workspace_id=? AND user_id=? AND saved_at IS NULL",
                                       (document_id, version_id, created, job_id, workspace_id, user_id))
                if updated.rowcount != 1:
                    raise IngestError(409, "Der Upload wurde bereits verarbeitet.")
            origin = 'demo' if demo_key else 'upload'
            if job_id and conn.execute('SELECT 1 FROM inbox_receipts WHERE job_id=? AND workspace_id=?',
                                       (job_id, workspace_id)).fetchone():
                origin = 'inbox'
            record_document(conn, 'document.created' if number == 1 else 'document.version_added',
                            workspace_id, user_id, document_id, version_id=version_id,
                            version_number=number, origin=origin)
            bump_revision(conn, workspace_id)
            commit_files(conn)
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    except COMMIT_FAILURES:
        raise
    except (LeaseLost, AccessRevoked):
        _cleanup(written)
        raise
    except IngestError:
        _cleanup(written)
        raise
    except INTEGRITY_ERRORS:
        _cleanup(written)
        raise IngestError(409, "Konflikt beim Speichern. Bitte erneut versuchen.")
    except Exception:
        _cleanup(written)
        raise IngestError(500, "Das Dokument konnte nicht gespeichert werden.")

    if progress:
        progress("indexing", prep.page_count, prep.page_count)
    try:
        warning = _index(conn, version_id)
    except DATABASE_ERRORS:
        warning = None  # Dokument wurde währenddessen gelöscht; unten als 409 gemeldet
    if conn.execute("SELECT 1 FROM documents d JOIN versions v ON v.document_id=d.id WHERE v.id=? AND "
                    "d.workspace_id=? AND d.deleted_at IS NULL AND d.purge_pending=0",
                    (version_id, workspace_id)).fetchone() is None:
        raise IngestError(409, TRASHED_MSG)
    if prep.ocr_pages:
        extra = f"{prep.ocr_pages} Seite(n) wurden per OCR erkannt; die Erkennung kann Fehler enthalten."
        warning = f"{warning} {extra}" if warning else extra
    return {"document_id": document_id, "version_id": version_id, "warning": warning}


def _cleanup(paths) -> None:
    for p in paths:
        try:
            os.unlink(p)
        except OSError:
            pass
