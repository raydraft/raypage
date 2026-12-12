"""Papierkorb-Lebenszyklus für Dokumente: trash, restore, Verschieben, endgültiges Löschen, Quellenstatus.

Alle Schreibvorgänge laufen in gesperrten PostgreSQL-Transaktionen und prüfen Mitgliedschaft/Rolle erneut.
Jede Zustandsänderung erhöht `workspaces.archive_revision`; laufende Antworten verwerfen sich damit selbst.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from .security import now_iso
from .access import membership
from .permissions import permits
from .administration import record_document

log = logging.getLogger("raypage")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

ACTIVE_SQL = "d.deleted_at IS NULL AND d.purge_pending=0"
CAPTURE_PENDING_SQL = ("EXISTS (SELECT 1 FROM scan_imports si JOIN versions sv ON sv.id=si.source_version_id "
                       "JOIN scan_items it ON it.import_id=si.id WHERE sv.document_id=d.id AND it.saved_at IS NULL)")


def capture_pending(conn, document_id: str) -> bool:
    return conn.execute(f"SELECT 1 FROM documents d WHERE d.id=? AND {CAPTURE_PENDING_SQL}",
                        (document_id,)).fetchone() is not None


class LifecycleError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def archive_revision(conn, workspace_id: str) -> int | None:
    row = conn.execute("SELECT archive_revision FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
    return row["archive_revision"] if row else None


def bump_revision(conn, workspace_id: str) -> None:
    conn.execute("UPDATE workspaces SET archive_revision=archive_revision+1 WHERE id=?", (workspace_id,))


def _role(conn, workspace_id: str, user_id: str) -> str | None:
    row = membership(conn, workspace_id, user_id)
    return row["role"] if row else None


def _tx(conn, fn):
    conn.begin_write()
    try:
        result = fn()
        conn.execute("COMMIT")
        return result
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _doc(conn, workspace_id: str, document_id: str):
    row = conn.execute("SELECT * FROM documents WHERE id=? AND workspace_id=?", (document_id, workspace_id)).fetchone()
    if row is None:
        raise LifecycleError(404, "Dokument nicht gefunden.")
    return row


# ---------- trash / restore ----------
def trash_document(conn, workspace_id: str, user_id: str, document_id: str) -> None:
    def run():
        role = _role(conn, workspace_id, user_id)
        if role is None:
            raise LifecycleError(404, "Nicht gefunden.")
        if not permits(role, 'documents.write'):
            raise LifecycleError(403, 'Deine Workspace-Rolle erlaubt diese Aktion nicht.')
        doc = _doc(conn, workspace_id, document_id)
        if doc["purge_pending"]:
            raise LifecycleError(409, "Das Dokument wird gerade endgültig gelöscht.")
        if doc["deleted_at"] is None:
            conn.execute("UPDATE documents SET deleted_at=? WHERE id=?", (now_iso(), document_id))
            record_document(conn, 'document.trashed', workspace_id, user_id, document_id)
            bump_revision(conn, workspace_id)
    _tx(conn, run)


def restore_document(conn, workspace_id: str, user_id: str, document_id: str) -> None:
    def run():
        role = _role(conn, workspace_id, user_id)
        if role is None:
            raise LifecycleError(404, "Nicht gefunden.")
        if not permits(role, 'documents.write'):
            raise LifecycleError(403, 'Deine Workspace-Rolle erlaubt diese Aktion nicht.')
        doc = _doc(conn, workspace_id, document_id)
        if doc["purge_pending"]:
            raise LifecycleError(409, "Das Dokument wird gerade endgültig gelöscht und kann nicht wiederhergestellt werden.")
        if doc["deleted_at"] is not None:
            conn.execute("UPDATE documents SET deleted_at=NULL WHERE id=?", (document_id,))
            record_document(conn, 'document.restored', workspace_id, user_id, document_id)
            bump_revision(conn, workspace_id)
    _tx(conn, run)


# ---------- Verschieben in einen anderen Workspace ----------
def move_documents(conn, workspace_id: str, user_id: str, target_id: str, document_ids: list[str]) -> dict:
    """Eine Transaktion für die ganze Auswahl. Nur der Besitzer der Quelle darf verschieben, und nur in einen
    Workspace, in dem er selbst Dokumente ablegen darf. Dateien liegen workspace-unabhängig und bleiben, wo sie sind.

    Im Quell-Workspace bleibt kein Inhalt zurück: Zitate und Markierungen alter Antworten werden wie beim
    endgültigen Löschen entfernt, die Antworttexte bleiben. Übernahmebelege bleiben, damit ein Eingangsordner
    die Datei nicht erneut einfügt."""
    def run():
        if _role(conn, workspace_id, user_id) != "owner":
            raise LifecycleError(403, "Nur der Besitzer des Workspaces darf das.")
        target_role = _role(conn, target_id, user_id)
        if target_id == workspace_id or target_role is None:
            raise LifecycleError(404, "Ziel-Workspace nicht gefunden.")
        if not permits(target_role, 'documents.write'):
            raise LifecycleError(403, "Deine Rolle im Ziel-Workspace erlaubt das Ablegen von Dokumenten nicht.")
        moved, skipped = [], []
        for document_id in dict.fromkeys(document_ids):
            doc = conn.execute("SELECT id,title,deleted_at,purge_pending FROM documents WHERE id=? AND workspace_id=?",
                               (document_id, workspace_id)).fetchone()
            if doc is None:
                skipped.append({"id": document_id, "title": None, "reason": "missing"})
                continue
            if doc["deleted_at"] is not None or doc["purge_pending"]:
                reason = "trashed"
            elif capture_pending(conn, document_id) or conn.execute(
                    "SELECT 1 FROM upload_jobs WHERE status IN ('queued','running') AND (target_document_id=? "
                    "OR result_document_id=? OR result_version_id IN (SELECT id FROM versions WHERE document_id=?))",
                    (document_id, document_id, document_id)).fetchone():
                reason = "busy"
            elif conn.execute(
                    "SELECT 1 FROM versions v JOIN documents d ON d.id=v.document_id WHERE d.workspace_id=? "
                    "AND v.sha256 IN (SELECT sha256 FROM versions WHERE document_id=?)", (target_id, document_id)).fetchone():
                reason = "duplicate"
            else:
                reason = None
            if reason:
                skipped.append({"id": document_id, "title": doc["title"], "reason": reason})
                continue
            versions = [r["id"] for r in conn.execute("SELECT id FROM versions WHERE document_id=?", (document_id,))]
            conn.execute("UPDATE documents SET workspace_id=?,demo_key=NULL WHERE id=?", (target_id, document_id))
            # A finished capture belongs to its scan and moves along. Below, links between a capture and
            # documents that are now in different workspaces are cut, so neither side can read the other.
            conn.execute("UPDATE scan_imports SET workspace_id=? WHERE source_version_id IN "
                         "(SELECT id FROM versions WHERE document_id=?)", (target_id, document_id))
            _scrub_citations(conn, workspace_id, document_id, versions)
            record_document(conn, 'document.moved_out', workspace_id, user_id, document_id)
            record_document(conn, 'document.moved_in', target_id, user_id, document_id)
            moved.append(document_id)
        if moved:
            conn.execute("UPDATE scan_items SET document_id=NULL WHERE document_id IS NOT NULL AND EXISTS "
                         "(SELECT 1 FROM scan_imports si JOIN documents d ON d.id=scan_items.document_id "
                         "WHERE si.id=scan_items.import_id AND d.workspace_id<>si.workspace_id)")
            bump_revision(conn, workspace_id)
            bump_revision(conn, target_id)
        return {"moved": moved, "skipped": skipped}
    return _tx(conn, run)


# ---------- endgültiges Löschen ----------
def _scrub_citations(conn, workspace_id: str, document_id: str, version_ids: list[str]) -> None:
    """Entfernt Zitat und Markierungen aus Antworten; Titel/ID/Seite bleiben als Grabstein."""
    needles = [document_id, *version_ids]
    seen: set[str] = set()
    for needle in needles:
        rows = conn.execute(
            "SELECT m.id, m.citations FROM messages m JOIN conversations c ON c.id=m.conversation_id "
            "WHERE c.workspace_id=? AND m.citations LIKE ?", (workspace_id, "%" + needle + "%")).fetchall()
        for r in rows:
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            try:
                cites = json.loads(r["citations"] or "[]")
            except ValueError:
                continue
            changed = False
            for c in cites if isinstance(cites, list) else []:
                if isinstance(c, dict) and (c.get("document_id") == document_id or c.get("version_id") in version_ids):
                    c["quote"] = ""
                    c["boxes"] = []
                    c["scrubbed"] = True
                    changed = True
            if changed:
                conn.execute("UPDATE messages SET citations=? WHERE id=?", (json.dumps(cites), r["id"]))


def begin_purge(conn, workspace_id: str, user_id: str, document_id: str, confirm_title: str | None) -> list[dict]:
    """Stufe 1 (eine Transaktion): purge_pending setzen, Chunks/Embeddings löschen, Zitate scrubben.
    Gibt das Dateiinventar zurück. Wiederholbar (Retry nach Teilfehlern)."""
    def run():
        if _role(conn, workspace_id, user_id) != "owner":
            raise LifecycleError(403, "Nur der Besitzer des Workspaces darf das.")
        doc = _doc(conn, workspace_id, document_id)
        if doc["deleted_at"] is None:
            raise LifecycleError(409, "Das Dokument muss zuerst in den Papierkorb verschoben werden.")
        if not isinstance(confirm_title, str) or confirm_title != doc["title"]:
            raise LifecycleError(422, "Der Titel stimmt nicht überein.")
        versions = conn.execute("SELECT id,file_path,original_path FROM versions WHERE document_id=?",
                                (document_id,)).fetchall()
        ids = [v["id"] for v in versions]
        conn.execute("UPDATE documents SET purge_pending=1 WHERE id=?", (document_id,))
        if not doc['purge_pending']:
            record_document(conn, 'document.purge_started', workspace_id, user_id, document_id)
        for vid in ids:
            conn.execute("DELETE FROM chunks WHERE version_id=?", (vid,))
        _scrub_citations(conn, workspace_id, document_id, ids)
        conn.execute("UPDATE inbox_receipts SET filename='Gelöschtes Dokument' WHERE workspace_id=? AND "
                     "(sha256 IN (SELECT sha256 FROM versions WHERE document_id=?) OR job_id IN "
                     "(SELECT id FROM upload_jobs WHERE workspace_id=? AND (result_document_id=? OR target_document_id=?)))",
                     (workspace_id, document_id, workspace_id, document_id, document_id))
        conn.execute("UPDATE upload_jobs SET filename='Gelöschtes Dokument',title=NULL,note=NULL,warning=NULL,error=NULL "
                     "WHERE workspace_id=? AND (result_document_id=? OR target_document_id=?)",
                     (workspace_id, document_id, document_id))
        bump_revision(conn, workspace_id)
        return [{"id": v["id"], "file_path": v["file_path"], "original_path": v["original_path"]} for v in versions]
    return _tx(conn, run)


def _unlink(path: str) -> None:  # eigene Funktion, damit Tests Dateifehler simulieren können
    os.unlink(path)


def _guarded_path(uploads_dir: Path, version_id: str, stored: str | None, suffix: str) -> str | None:
    """Gibt den zu löschenden Pfad zurück oder wirft ValueError, wenn er nicht zum Inventar passt."""
    if not stored:
        return None
    if not UUID_RE.match(version_id):
        raise ValueError("version id")
    p = Path(stored)
    if p.name != f"{version_id}{suffix}":
        raise ValueError("filename")
    root = uploads_dir.resolve()
    # Elternverzeichnis auflösen (Symlinks im Pfad), Dateiname bleibt unaufgelöst: ein Symlink als Datei
    # wird selbst entfernt, sein Ziel nie.
    if p.parent.resolve() != root:
        raise ValueError("outside uploads")
    return str(root / p.name)


def remove_files(uploads_dir: Path, inventory: list[dict]) -> int:
    """Löscht alle Dateien des Inventars; gibt die Zahl der Fehler zurück. Fehlende Dateien sind in Ordnung."""
    failures = 0
    for item in inventory:
        for key, suffix in (("file_path", ".pdf"), ("original_path", ".orig")):
            try:
                path = _guarded_path(uploads_dir, item["id"], item[key], suffix)
                if path is None:
                    continue
                _unlink(path)
            except FileNotFoundError:
                continue
            except (OSError, ValueError) as e:
                failures += 1
                log.error("Löschen fehlgeschlagen (%s): %s", suffix, type(e).__name__)
    return failures


def finish_purge(conn, workspace_id: str, document_id: str, inventory: list[dict], actor_id: str | None = None) -> None:
    """Complete an already-authorized purge using begin_purge's server-side inventory.

    Files have irreversibly gone. Finish bookkeeping even if the initiating
    session was revoked, while retaining the database lease and write lock.
    Never call this with client-supplied inventory or before remove_files succeeds.
    """
    removed = {i["id"] for i in inventory}

    def run():
        doc = conn.execute("SELECT * FROM documents WHERE id=? AND workspace_id=?", (document_id, workspace_id)).fetchone()
        if doc is None:
            return  # gleichzeitiger Löschvorgang war schneller: idempotent
        if not doc["purge_pending"]:
            raise LifecycleError(409, "Der Löschvorgang wurde unterbrochen. Bitte erneut versuchen.")
        current = {r["id"] for r in conn.execute("SELECT id FROM versions WHERE document_id=?", (document_id,))}
        if not current <= removed:
            raise LifecycleError(503, "Das Dokument konnte nicht vollständig gelöscht werden. Bitte erneut versuchen.")
        # Attribute completion to the current authorized call, including retries
        # by another owner. Internal recovery may only have the original actor.
        completed_by = actor_id
        if completed_by is None:
            started = conn.execute("SELECT actor_id FROM admin_events WHERE workspace_id=? AND document_id=? "
                                   "AND action='document.purge_started' ORDER BY rowid DESC LIMIT 1",
                                   (workspace_id, document_id)).fetchone()
            completed_by = started['actor_id'] if started else None
        record_document(conn, 'document.purged', workspace_id, completed_by, document_id)
        conn.execute("DELETE FROM chunks WHERE version_id IN (SELECT id FROM versions WHERE document_id=?)", (document_id,))
        conn.execute("DELETE FROM versions WHERE document_id=?", (document_id,))
        conn.execute("DELETE FROM documents WHERE id=?", (document_id,))
        bump_revision(conn, workspace_id)
    previous_guard = conn.access_guard
    conn.access_guard = None
    try:
        _tx(conn, run)
    finally:
        conn.access_guard = previous_guard


def purge_document(conn, uploads_dir: Path, workspace_id: str, user_id: str, document_id: str,
                   confirm_title: str | None) -> None:
    inventory = begin_purge(conn, workspace_id, user_id, document_id, confirm_title)
    if remove_files(uploads_dir, inventory):
        raise LifecycleError(503, "Nicht alle Dateien konnten gelöscht werden. Das Dokument bleibt im Papierkorb; "
                                  "bitte das endgültige Löschen erneut versuchen.")
    finish_purge(conn, workspace_id, document_id, inventory, actor_id=user_id)


# ---------- Quellenstatus ----------
def source_status(conn, workspace_id: str, document_id) -> str:
    if not isinstance(document_id, str):
        return "deleted"
    row = conn.execute("SELECT deleted_at, purge_pending FROM documents WHERE id=? AND workspace_id=?",
                       (document_id, workspace_id)).fetchone()
    if row is None or row["purge_pending"]:
        return "deleted"
    if row["deleted_at"] is not None:
        return "trashed"
    return "processing" if capture_pending(conn, document_id) else "active"


def history_sources_valid(conn, workspace_id: str, citation_lists: list[list]) -> bool:
    """True, wenn jede zitierte Quelle der übergebenen Antworten noch aktiv ist."""
    for cites in citation_lists:
        for c in cites:
            if not isinstance(c, dict) or source_status(conn, workspace_id, c.get("document_id")) != "active":
                return False
    return True
