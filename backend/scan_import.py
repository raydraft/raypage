"""Reviewable splitting of an existing scan. Originals survive in the recycle bin.

Analysis is local and read-only. Blank detection only suggests candidates; the
explicit, complete page plan supplied at confirmation is authoritative.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import cv2
import pymupdf as fitz
import numpy as np

from .storage.transactions import COMMIT_FAILURES, commit_files
from .storage.postgres import validate_text
from .storage.lease import LeaseLost
from .access import AccessRevoked
from .administration import record_document

from . import extraction, document_lifecycle as lifecycle
from .ingest import IngestError, _cleanup, _index, _write
from .security import new_id, now_iso
from .scan_protocol import SEPARATOR_MARKER


def source(conn, settings, workspace_id, user_id, version_id):
    conn.check_access()
    row = conn.execute(
        "SELECT v.*,d.title,d.deleted_at,d.purge_pending, "
        "v.number=(SELECT MAX(x.number) FROM versions x WHERE x.document_id=d.id) AS latest "
        "FROM versions v JOIN documents d ON d.id=v.document_id "
        "JOIN workspace_members m ON m.workspace_id=d.workspace_id AND m.user_id=? "
        "WHERE v.id=? AND d.workspace_id=?", (user_id, version_id, workspace_id)).fetchone()
    if row is None:
        raise IngestError(404, "Scan nicht gefunden.")
    if row["deleted_at"] is not None or row["purge_pending"] or not row["latest"]:
        raise IngestError(409, "Der Scan wurde inzwischen verändert oder liegt im Papierkorb. Bitte lade die Dokumentliste neu.")
    path = Path(row["file_path"]).resolve()
    if not path.is_relative_to(settings.uploads_dir.resolve()) or not path.is_file():
        raise IngestError(404, "Scan-Datei nicht gefunden.")
    return row, path


def analyze(conn, settings, workspace_id, user_id, version_id):
    row, path = source(conn, settings, workspace_id, user_id, version_id)
    pages = []
    detector = cv2.QRCodeDetector()
    try:
        with fitz.open(path) as pdf:
            for i, page in enumerate(pdf):
                zoom = min(2.5, 1400 / max(page.rect.width, page.rect.height))
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, alpha=False)
                pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
                marker = False
                try:
                    decoded, _, _ = detector.detectAndDecode(pixels)
                    marker = decoded == SEPARATOR_MARKER
                except cv2.error:
                    pass  # Undecodable codes never cause a page to be discarded.
                # Ignore a narrow scanner edge, but never classify by missing OCR alone.
                y, x = max(1, pix.height // 100), max(1, pix.width // 100)
                core = pixels[y:-y, x:-x]
                ink = float(np.mean(core < 225)) if core.size else 1.0
                blank = not marker and not page.get_text().strip() and ink < 0.001
                pages.append({"number": i + 1, "separator": marker, "blank_candidate": blank})
    except Exception:
        raise IngestError(422, "Der Scan konnte nicht geprüft werden. Das Original bleibt erhalten.") from None
    # A member may have been removed while a large scan was being inspected.
    source(conn, settings, workspace_id, user_id, version_id)
    return {"version_id": version_id, "title": row["title"], "pages": pages}


def validate_plan(groups, excluded, count):
    if not groups or len(groups) > count:
        raise IngestError(422, "Mindestens ein Dokument muss erhalten bleiben.")
    flattened = []
    for group in groups:
        validate_text((group['title'],))
        pages = group["pages"]
        if not group["title"].strip() or not pages or pages != sorted(pages):
            raise IngestError(422, "Jedes Dokument braucht einen Titel und aufsteigend sortierte Seiten.")
        flattened.extend(pages)
    all_pages = flattened + excluded
    if (len(all_pages) != count or len(set(all_pages)) != count
            or set(all_pages) != set(range(1, count + 1)) or flattened != sorted(flattened)):
        raise IngestError(422, "Jede Originalseite muss genau einmal einem Dokument zugeordnet oder ausgeschlossen sein.")
    if len(groups) == 1 and not excluded:
        raise IngestError(422, "Es wurden keine Dokumentgrenzen oder auszuschließenden Seiten gewählt.")


def commit(conn, settings, workspace_id, user_id, version_id, groups, excluded):
    row, path = source(conn, settings, workspace_id, user_id, version_id)
    if lifecycle.capture_pending(conn, row["document_id"]):
        raise IngestError(409, "Bitte die bereits begonnene Erfassung fortsetzen.")
    validate_plan(groups, excluded, row["page_count"])
    prepared = []
    written = []
    try:
        with fitz.open(path) as original:
            for group in groups:
                with fitz.open() as part:
                    for number in group["pages"]:
                        part.insert_pdf(original, from_page=number - 1, to_page=number - 1)
                    data = part.tobytes(garbage=4, deflate=True)
                try:
                    prep = extraction.prepare(data)
                except extraction.ExtractionError as e:
                    raise IngestError(422, f"„{group['title']}“: {e} Das Original bleibt unverändert.") from None
                chunks = extraction.build_chunks(prep.units)
                if not chunks:
                    raise IngestError(422, "Ein Teildokument enthält keinen erkennbaren Text. Bitte die Seitenzuordnung prüfen.")
                did, vid = new_id(), new_id()
                target = settings.uploads_dir / f"{vid}.pdf"
                prepared.append((group, did, vid, target, data, prep, chunks))

        for _, _, _, target, data, _, _ in prepared:
            _write(target, data)
            written.append(target)

        conn.begin_write()
        try:
            # Atomic publication: no partial documents if permission or source changed.
            source(conn, settings, workspace_id, user_id, version_id)
            if lifecycle.capture_pending(conn, row["document_id"]):
                raise IngestError(409, "Bitte die bereits begonnene Erfassung fortsetzen.")
            created = now_iso()
            for group, did, vid, target, data, prep, chunks in prepared:
                title = group["title"].strip()
                note = f"Aus Scan „{row['title']}“, Originalseiten: " + ", ".join(map(str, group["pages"]))
                conn.execute("INSERT INTO documents(id,user_id,title,created_at,workspace_id) VALUES(?,?,?,?,?)",
                             (did, user_id, title, created, workspace_id))
                conn.execute("INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,"
                             "page_count,created_at,note,index_status) VALUES(?,?,1,?,?,?,?,?,?,?,'pending')",
                             (vid, did, f"scan-{vid}.pdf", str(target), "application/pdf", hashlib.sha256(data).hexdigest(),
                              prep.page_count, created, note))
                conn.executemany("INSERT INTO chunks(id,version_id,page,text,boxes,lines) VALUES(?,?,?,?,?,?)",
                                 [(new_id(), vid, c["page"], c["text"], json.dumps(c["boxes"]),
                                   json.dumps(c.get("lines", []))) for c in chunks])
                record_document(conn, 'document.created', workspace_id, user_id, did,
                                version_id=vid, version_number=1, origin='scan')
            conn.execute("UPDATE documents SET deleted_at=? WHERE id=?", (created, row["document_id"]))
            record_document(conn, 'document.trashed', workspace_id, user_id, row['document_id'], origin='scan')
            lifecycle.bump_revision(conn, workspace_id)
            commit_files(conn)
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    except COMMIT_FAILURES:
        raise
    except BaseException as e:
        _cleanup(written)
        if isinstance(e, (IngestError, LeaseLost, AccessRevoked)):
            raise
        if not isinstance(e, Exception):
            raise
        raise IngestError(500, "Die Aufteilung konnte nicht gespeichert werden. Das Original bleibt erhalten.") from None

    # Retrieval can already use the committed text. A provider failure must not
    # undo the import or invite a second, duplicate submission.
    warnings = []
    for _, _, vid, _, _, prep, _ in prepared:
        try:
            warning = _index(conn, vid)
            if warning:
                warnings.append(warning)
        except AccessRevoked:
            raise
        except Exception:
            warnings.append("Die Aufteilung ist gespeichert. Die Suche konnte nicht für alle Dokumente aufgebaut werden.")
        if prep.ocr_pages:
            warnings.append("Einige Seiten wurden per OCR erkannt. Bitte prüfe wichtige Angaben im Original.")
    if conn.execute("SELECT 1 FROM workspace_members WHERE workspace_id=? AND user_id=?",
                    (workspace_id, user_id)).fetchone() is None:
        raise IngestError(404, "Kein Zugriff mehr auf diesen Workspace.")
    return {"document_ids": [item[1] for item in prepared], "warnings": list(dict.fromkeys(warnings)),
            "source_document_id": row["document_id"]}
