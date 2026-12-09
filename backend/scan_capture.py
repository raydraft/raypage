"""Durable two-step import: lock a page plan, then save each document once."""
from __future__ import annotations

import hashlib
import json

import pymupdf as fitz

from .storage.transactions import COMMIT_FAILURES, commit_files
from .storage.postgres import validate_text
from .storage.lease import LeaseLost
from .access import AccessRevoked
from .administration import record_document

from . import document_lifecycle as lifecycle, scan_import
from .ingest import IngestError, _cleanup, _write
from .security import new_id, now_iso


def _import(conn, workspace_id, user_id, import_id):
    row = conn.execute(
        "SELECT si.*,v.document_id AS source_document_id,d.deleted_at,d.purge_pending "
        "FROM scan_imports si JOIN versions v ON v.id=si.source_version_id "
        "JOIN documents d ON d.id=v.document_id "
        "JOIN workspace_members m ON m.workspace_id=si.workspace_id AND m.user_id=? "
        "WHERE si.id=? AND si.workspace_id=?", (user_id, import_id, workspace_id)).fetchone()
    if row is None:
        raise IngestError(404, "Erfassung nicht gefunden.")
    return row


def shape(conn, workspace_id, user_id, import_id):
    job = _import(conn, workspace_id, user_id, import_id)
    items = conn.execute(
        "SELECT i.*,d.sender,d.designation,d.document_date FROM scan_items i "
        "LEFT JOIN documents d ON d.id=i.document_id WHERE i.import_id=? ORDER BY i.position", (import_id,)).fetchall()
    return {"id": job["id"], "version_id": job["source_version_id"], "source_document_id": job["source_document_id"],
            "complete": all(i["saved_at"] is not None for i in items),
            "source_trashed": job["deleted_at"] is not None or bool(job["purge_pending"]),
            "items": [{"id": i["id"], "position": i["position"], "pages": json.loads(i["pages"]),
                       "saved": i["saved_at"] is not None, "document_id": i["document_id"],
                       "sender": i["sender"] or "", "designation": i["designation"] or "",
                       "document_date": i["document_date"] or ""} for i in items]}


def get_for_version(conn, settings, workspace_id, user_id, version_id):
    # Scope the import itself before exposing any saved metadata, including a
    # completed import whose original now lives in the recycle bin.
    job = conn.execute("SELECT id FROM scan_imports WHERE source_version_id=? AND workspace_id=?",
                       (version_id, workspace_id)).fetchone()
    if job:
        result = shape(conn, workspace_id, user_id, job["id"])
        if not result["complete"]:
            scan_import.source(conn, settings, workspace_id, user_id, version_id)
        return result
    scan_import.source(conn, settings, workspace_id, user_id, version_id)
    return None


def _validate(groups, excluded, count):
    all_pages = []
    if not groups or len(groups) > count:
        raise IngestError(422, "Mindestens ein Dokument muss erhalten bleiben.")
    for pages in groups:
        if not pages or pages != sorted(set(pages)):
            raise IngestError(422, "Dokumentseiten müssen aufsteigend und eindeutig sein.")
        all_pages.extend(pages)
    if all_pages != sorted(all_pages):
        raise IngestError(422, "Die Reihenfolge der Dokumente muss erhalten bleiben.")
    together = all_pages + excluded
    if len(together) != count or set(together) != set(range(1, count + 1)):
        raise IngestError(422, "Jede Originalseite muss genau einmal zugeordnet oder ausgeschlossen sein.")


def begin(conn, settings, workspace_id, user_id, version_id, groups, excluded):
    plan = json.dumps({"groups": groups, "excluded": sorted(excluded)}, separators=(",", ":"))
    conn.begin_write()
    try:
        existing = conn.execute("SELECT id,plan FROM scan_imports WHERE source_version_id=?", (version_id,)).fetchone()
        if existing:
            state = shape(conn, workspace_id, user_id, existing["id"])
            if existing["plan"] != plan:
                raise IngestError(409, "Für diesen Scan wurde bereits eine andere Aufteilung bestätigt. Bitte setze die Erfassung fort.")
            if not state["complete"]:
                scan_import.source(conn, settings, workspace_id, user_id, version_id)
            job_id = existing["id"]
        else:
            row, _ = scan_import.source(conn, settings, workspace_id, user_id, version_id)
            _validate(groups, excluded, row["page_count"])
            job_id = new_id()
            conn.execute("INSERT INTO scan_imports(id,workspace_id,source_version_id,plan,created_at) VALUES(?,?,?,?,?)",
                         (job_id, workspace_id, version_id, plan, now_iso()))
            conn.executemany("INSERT INTO scan_items(id,import_id,position,pages) VALUES(?,?,?,?)",
                             [(new_id(), job_id, i + 1, json.dumps(pages)) for i, pages in enumerate(groups)])
            lifecycle.bump_revision(conn, workspace_id)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return shape(conn, workspace_id, user_id, job_id)


def _item(conn, import_id, item_id):
    item = conn.execute("SELECT * FROM scan_items WHERE id=? AND import_id=?", (item_id, import_id)).fetchone()
    if item is None:
        raise IngestError(404, "Vorgang nicht gefunden.")
    return item


def save_item(conn, settings, workspace_id, user_id, import_id, item_id, metadata):
    values = {k: " ".join(metadata.get(k, "").split()) for k in ("sender", "designation", "document_date")}
    validate_text(values.values())
    if (not values["designation"] or len(values["designation"]) > 200
            or len(values["sender"]) > 200 or len(values["document_date"]) > 100):
        raise IngestError(422, "Bitte eine Bezeichnung und gültige Dokumentangaben eingeben.")
    job = _import(conn, workspace_id, user_id, import_id)
    item = _item(conn, import_id, item_id)
    if item["saved_at"] is not None:
        return {"import": shape(conn, workspace_id, user_id, import_id), "warnings": []}
    try:
        row, path = scan_import.source(conn, settings, workspace_id, user_id, job["source_version_id"])
    except IngestError:
        _import(conn, workspace_id, user_id, import_id)
        if _item(conn, import_id, item_id)["saved_at"] is not None:
            return {"import": shape(conn, workspace_id, user_id, import_id), "warnings": []}
        raise
    plan = json.loads(job["plan"])
    unchanged = len(plan["groups"]) == 1 and not plan["excluded"]
    title = " · ".join(v for v in (values["sender"], values["designation"], values["document_date"]) if v)[:200]
    pages = json.loads(item["pages"])
    written = []
    warnings = []
    did, vid = row["document_id"], job["source_version_id"]
    published = False
    duplicate = False
    try:
        if not unchanged:
            did, vid = new_id(), new_id()
            with fitz.open(path) as original, fitz.open() as part:
                for page in pages:
                    part.insert_pdf(original, from_page=page - 1, to_page=page - 1)
                data = part.tobytes(garbage=4, deflate=True)
            # The original has already been validated and OCR/indexed. Page
            # geometry is unchanged, so text, positions and vectors can be reused.
            chunks = []
            for new_page, original_page in enumerate(pages, 1):
                for chunk in conn.execute("SELECT text,boxes,lines,embedding,embedding_space FROM chunks WHERE version_id=? AND page=? ORDER BY rowid",
                                          (job["source_version_id"], original_page)):
                    chunks.append({**dict(chunk), "page": new_page})
            if not chunks:
                warnings.append("Das Dokument enthält keinen erkannten Text. Die PDF und Angaben sind gespeichert; Inhaltssuche ist dafür nicht verfügbar.")
            target = settings.uploads_dir / f"{vid}.pdf"
            _write(target, data)
            written.append(target)

        conn.begin_write()
        try:
            # A parallel retry may have published this item while extraction ran.
            _import(conn, workspace_id, user_id, import_id)
            current = _item(conn, import_id, item_id)
            if current["saved_at"] is not None:
                duplicate = True
            else:
                scan_import.source(conn, settings, workspace_id, user_id, job["source_version_id"])
                created = now_iso()
                if unchanged:
                    previous = conn.execute('SELECT title,sender,designation,document_date FROM documents WHERE id=?', (did,)).fetchone()
                    changed = [key for key, value in {'title': title, **values}.items() if previous[key] != value]
                    conn.execute("UPDATE documents SET title=?,sender=?,designation=?,document_date=? WHERE id=?",
                                 (title, values["sender"], values["designation"], values["document_date"], did))
                    if changed:
                        record_document(conn, 'document.metadata_changed', workspace_id, user_id, did,
                                        version_id=vid, version_number=row['number'], changed_fields=changed, origin='scan')
                else:
                    conn.execute("INSERT INTO documents(id,user_id,title,created_at,workspace_id,sender,designation,document_date) "
                                 "VALUES(?,?,?,?,?,?,?,?)", (did, user_id, title, created, workspace_id,
                                 values["sender"], values["designation"], values["document_date"]))
                    note = f"Aus Scan „{row['title']}“, Originalseiten: " + ", ".join(map(str, pages))
                    conn.execute("INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,"
                                 "page_count,created_at,note,index_status) VALUES(?,?,1,?,?,?,?,?,?,?,?)",
                                 (vid, did, f"scan-{vid}.pdf", str(target), "application/pdf", hashlib.sha256(data).hexdigest(),
                                  len(pages), created, note, "ready" if chunks and all(c["embedding"] for c in chunks) else "keyword_only"))
                    conn.executemany("INSERT INTO chunks(id,version_id,page,text,boxes,lines,embedding,embedding_space) VALUES(?,?,?,?,?,?,?,?)",
                                     [(new_id(), vid, c["page"], c["text"], c["boxes"], c["lines"], c["embedding"], c["embedding_space"]) for c in chunks])
                    record_document(conn, 'document.created', workspace_id, user_id, did,
                                    version_id=vid, version_number=1, origin='scan')
                conn.execute("UPDATE scan_items SET saved_at=?,document_id=? WHERE id=?", (created, did, item_id))
                remaining = conn.execute("SELECT 1 FROM scan_items WHERE import_id=? AND saved_at IS NULL", (import_id,)).fetchone()
                if not remaining and not unchanged:
                    conn.execute("UPDATE documents SET deleted_at=? WHERE id=?", (created, row["document_id"]))
                    record_document(conn, 'document.trashed', workspace_id, user_id, row['document_id'], origin='scan')
                lifecycle.bump_revision(conn, workspace_id)
            commit_files(conn)
            published = not duplicate
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    except COMMIT_FAILURES:
        raise
    except BaseException as e:
        if not published:
            _cleanup(written)
        if isinstance(e, (IngestError, LeaseLost, AccessRevoked)) or not isinstance(e, Exception):
            raise
        raise IngestError(500, "Dieses Dokument konnte nicht gespeichert werden. Bereits gespeicherte Vorgänge bleiben erhalten.") from None
    if duplicate:
        _cleanup(written)
    return {"import": shape(conn, workspace_id, user_id, import_id), "warnings": warnings}
