"""Durable upload queue for the local single-worker Docker deployment."""
from __future__ import annotations

import fcntl
import logging
import threading

from .storage.lease import LeaseLost
from .storage.transactions import COMMIT_FAILURES, CommitUncertain, commit_files

from . import extraction, ocr_refresh
from .db import connect
from .ingest import IngestError, _is_member, _write, clean_filename, ingest, reindex
from .document_lifecycle import capture_pending
from .security import now_iso
from .access import AccessRevoked, membership
from .permissions import permits

log = logging.getLogger("raypage")


def remove_staging(path):
    # A cleanup failure must not block unrelated work. Retry on the next start.
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("Temporäre Datei konnte nicht entfernt werden: %s", type(exc).__name__)


def cleanup_finished_jobs(conn, data_dir):
    """Remove terminal job files under WRITE_LOCK, including jobs canceled before pickup.

    Called after administrative commits and retried by the idle worker. Checking
    under the lock prevents deleting a newly queued file if a job ID is reused.
    """
    candidates = list((data_dir / 'jobs').glob('*.upload'))
    if not candidates:
        return
    conn.begin_write()
    try:
        for path in candidates:
            row = conn.execute('SELECT status FROM upload_jobs WHERE id=?', (path.stem,)).fetchone()
            if row is None or row['status'] in {'done', 'failed'}:
                remove_staging(path)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def try_cleanup_finished_jobs(conn, data_dir):
    """Best-effort follow-up to committed actions; idle worker retries failures."""
    try:
        cleanup_finished_jobs(conn, data_dir)
    except Exception as exc:
        log.warning('Auftragsdateien werden später bereinigt: %s', type(exc).__name__)

CAPTURE_COMPLETE_SQL = (
    "EXISTS (SELECT 1 FROM scan_imports si WHERE si.source_version_id=j.result_version_id "
    "AND si.workspace_id=j.workspace_id AND EXISTS (SELECT 1 FROM scan_items it WHERE it.import_id=si.id) "
    "AND NOT EXISTS (SELECT 1 FROM scan_items it WHERE it.import_id=si.id AND it.saved_at IS NULL))")
REVIEW_PENDING_SQL = (
    "(j.status='done' AND j.target_document_id IS NULL AND EXISTS (SELECT 1 FROM versions rv "
    "JOIN documents rd ON rd.id=rv.document_id WHERE rv.id=j.result_version_id "
    "AND rv.number=(SELECT MAX(nv.number) FROM versions nv WHERE nv.document_id=rd.id) "
    "AND rd.workspace_id=j.workspace_id AND rd.deleted_at IS NULL AND rd.purge_pending=0) "
    f"AND NOT {CAPTURE_COMPLETE_SQL})")


def shape(conn, row):
    result = {k: row[k] for k in ("id", "filename", "kind", "status", "stage", "page", "total_pages",
              "result_document_id", "result_version_id", "warning", "error", "created_at")}
    result["is_new_document"] = row["target_document_id"] is None
    result["available"] = bool(row["result_version_id"] and conn.execute(
        "SELECT 1 FROM versions v JOIN documents d ON d.id=v.document_id WHERE v.id=? "
        "AND d.workspace_id=? AND d.deleted_at IS NULL AND d.purge_pending=0",
        (row["result_version_id"], row["workspace_id"])).fetchone())
    result["origin"] = "inbox" if conn.execute(
        "SELECT 1 FROM inbox_receipts WHERE job_id=? AND workspace_id=?",
        (row["id"], row["workspace_id"])).fetchone() else "upload"
    captured = conn.execute(
        "SELECT 1 FROM scan_imports si WHERE si.source_version_id=? AND si.workspace_id=? "
        "AND EXISTS (SELECT 1 FROM scan_items it WHERE it.import_id=si.id) "
        "AND NOT EXISTS (SELECT 1 FROM scan_items it WHERE it.import_id=si.id AND it.saved_at IS NULL)",
        (row["result_version_id"], row["workspace_id"])).fetchone()
    result["needs_review"] = bool(conn.execute(
        f"SELECT 1 FROM upload_jobs j WHERE j.id=? AND {REVIEW_PENDING_SQL}", (row["id"],)).fetchone())
    result["split_complete"] = bool(captured and conn.execute(
        "SELECT 1 FROM scan_imports si JOIN scan_items it ON it.import_id=si.id "
        "JOIN documents d ON d.id=it.document_id WHERE si.source_version_id=? AND si.workspace_id=? "
        "AND d.workspace_id=? AND d.id<>? AND d.deleted_at IS NULL AND d.purge_pending=0",
        (row["result_version_id"], row["workspace_id"], row["workspace_id"], row["result_document_id"])).fetchone())
    return result


def owned(conn, workspace_id, user_id, job_id):
    row = conn.execute("SELECT j.* FROM upload_jobs j JOIN workspace_members m "
                       "ON m.workspace_id=j.workspace_id AND m.user_id=j.user_id "
                       "WHERE j.id=? AND j.workspace_id=? AND j.user_id=?",
                       (job_id, workspace_id, user_id)).fetchone()
    if row is None:
        raise IngestError(404, "Auftrag nicht gefunden.")
    return row


def enqueue(conn, settings, workspace_id, user_id, job_id, filename, data, title=None,
            document_id=None, note=None, inbox=None):
    if not data or len(data) > extraction.MAX_BYTES:
        raise IngestError(422, "Die Datei ist leer oder größer als 25 MB.")
    if extraction.sniff(data) is None:
        raise IngestError(422, "Nur PDF-, JPEG- und PNG-Dateien werden unterstützt.")
    path = settings.data_dir / "jobs" / (job_id + ".upload")
    created = False
    conn.begin_write()
    try:
        if not _is_member(conn, workspace_id, user_id):
            raise IngestError(404, "Nicht gefunden.")
        if conn.execute("SELECT 1 FROM upload_jobs WHERE id=?", (job_id,)).fetchone():
            result = shape(conn, owned(conn, workspace_id, user_id, job_id))
            conn.execute("COMMIT")
            return result
        if document_id:
            doc = conn.execute("SELECT 1 FROM documents WHERE id=? AND workspace_id=? "
                               "AND deleted_at IS NULL AND purge_pending=0", (document_id, workspace_id)).fetchone()
            if not doc:
                raise IngestError(404, "Dokument nicht gefunden.")
            if capture_pending(conn, document_id):
                raise IngestError(409, "Bitte zuerst die laufende Dokumenterfassung abschließen.")
        if inbox and conn.execute("SELECT COUNT(*) FROM upload_jobs j JOIN inbox_receipts r ON r.job_id=j.id "
                                  "WHERE j.user_id=? AND j.status IN ('queued','running')", (user_id,)).fetchone()[0] >= 10:
            raise IngestError(429, "Weitere Eingangsdateien warten, bis laufende Übernahmen abgeschlossen sind.")
        if conn.execute("SELECT COUNT(*) FROM upload_jobs WHERE user_id=? AND status IN ('queued','running')",
                        (user_id,)).fetchone()[0] >= 30:
            raise IngestError(429, "Es warten bereits 30 Dateien. Bitte lasse diese zuerst verarbeiten.")
        if inbox:
            from .inbox import reserve
            if not reserve(conn, inbox[0], inbox[1], clean_filename(filename), job_id):
                conn.execute("COMMIT")
                return None
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.exists():
            # A previous attempt may have lost its COMMIT reply before publishing
            # a job. Under WRITE_LOCK, reuse only identical staging bytes.
            if path.is_symlink() or path.read_bytes() != data:
                raise IngestError(409, "Diese Auftragskennung wird bereits verwendet.")
        else:
            _write(path, data)
            created = True
        now = now_iso()
        conn.execute("INSERT INTO upload_jobs(id,workspace_id,user_id,filename,title,target_document_id,note,"
                     "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                     (job_id, workspace_id, user_id, clean_filename(filename), (title or "")[:200],
                      document_id, (note or "")[:500], now, now))
        result = shape(conn, owned(conn, workspace_id, user_id, job_id))
        commit_files(conn)
        return result
    except COMMIT_FAILURES:
        raise
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        if created:
            remove_staging(path)
        raise


def enqueue_ocr(conn, workspace_id, user_id, job_id, version_id):
    conn.begin_write()
    try:
        row = ocr_refresh.source(conn, workspace_id, user_id, version_id)
        if conn.execute("SELECT 1 FROM upload_jobs WHERE id=?", (job_id,)).fetchone():
            existing = owned(conn, workspace_id, user_id, job_id)
            if existing["kind"] != "ocr" or existing["result_version_id"] != version_id:
                raise IngestError(409, "Diese Auftragskennung wird bereits verwendet.")
            result = shape(conn, existing)
        else:
            if conn.execute("SELECT 1 FROM upload_jobs WHERE kind='ocr' AND result_version_id=? "
                            "AND status IN ('queued','running')", (version_id,)).fetchone():
                raise IngestError(409, "Die Texterkennung für diese Version läuft bereits.")
            if conn.execute("SELECT COUNT(*) FROM upload_jobs WHERE user_id=? AND status IN ('queued','running')",
                            (user_id,)).fetchone()[0] >= 30:
                raise IngestError(429, "Es warten bereits 30 Aufträge. Bitte lasse diese zuerst verarbeiten.")
            now = now_iso()
            conn.execute("INSERT INTO upload_jobs(id,workspace_id,user_id,filename,target_document_id,kind,"
                         "result_document_id,result_version_id,created_at,updated_at) VALUES(?,?,?,?,?,'ocr',?,?,?,?)",
                         (job_id, workspace_id, user_id, row["filename"], row["did"], row["did"], version_id, now, now))
            result = shape(conn, owned(conn, workspace_id, user_id, job_id))
        conn.execute("COMMIT")
        return result
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


class Worker:
    def __init__(self, settings, lease=None):
        self.lease = lease
        self.settings = settings
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.wake = threading.Event()
        self.lock = threading.Lock()
        self.users = 0
        self.thread = None
        from .inbox import Monitor
        self.inbox = Monitor(settings)

    def start(self):
        with self.lock:
            self.users += 1
            if self.thread and self.thread.is_alive():
                return
            self.stop_event.clear()
            self.thread = threading.Thread(target=self.run, name="upload-worker", daemon=True)
            self.thread.start()
        self.ready.wait(timeout=1)

    def stop(self):
        with self.lock:
            self.users -= 1
            if self.users:
                return
            self.stop_event.set()
            self.wake.set()
            thread = self.thread
        if thread:
            thread.join(timeout=5)

    def run(self):
        # A file lock excludes other processes while allowing recovery after a crash.
        lock_path = self.settings.data_dir / "upload-worker.lock"
        with lock_path.open("a") as lock_file:
            while not self.stop_event.is_set():
                try:
                    fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self.stop_event.wait(1)
            else:
                return
            # Keep the process lock even while recovering: no second worker may
            # concurrently replay a job after a transient database/filesystem error.
            while not self.stop_event.is_set():
                conn = None
                try:
                    if self.lease:
                        self.lease.check()
                    conn = connect(self.settings.database_url, guard=self.lease.check if self.lease else None)
                    conn.execute("UPDATE upload_jobs SET status='queued',stage='queued',updated_at=? "
                                 "WHERE status='running'", (now_iso(),))
                    cleanup_finished_jobs(conn, self.settings.data_dir)
                    self.ready.set()
                    while not self.stop_event.is_set():
                        self.wake.clear()
                        try:
                            if self.lease:
                                self.lease.check()
                            self.inbox.tick(conn)
                        except LeaseLost:
                            raise
                        except Exception as exc:
                            if conn.in_transaction:
                                conn.execute("ROLLBACK")
                            log.warning("Eingangsordner-Prüfung fehlgeschlagen: %s", type(exc).__name__)
                        if not self.process_next(conn):
                            try_cleanup_finished_jobs(conn, self.settings.data_dir)
                            self.wake.wait(1)
                except LeaseLost:
                    self.ready.clear()
                    return  # fail closed until the application is restarted
                except Exception as exc:
                    self.ready.clear()
                    log.error("Verarbeitung wird nach Fehler erneut gestartet: %s", type(exc).__name__)
                finally:
                    if conn is not None:
                        conn.close()
                self.stop_event.wait(1)
            self.ready.clear()

    def process_next(self, conn):
        row = conn.execute("SELECT * FROM upload_jobs WHERE status='queued' ORDER BY created_at,rowid LIMIT 1").fetchone()
        if row is None:
            return False
        jid, workspace, user = row["id"], row["workspace_id"], row["user_id"]
        path = self.settings.data_dir / "jobs" / (jid + ".upload")
        original_guard = conn.access_guard
        initial_member = membership(conn, workspace, user)

        def job_access():
            if original_guard:
                original_guard()
            current = membership(conn, workspace, user)
            job = conn.execute('SELECT status FROM upload_jobs WHERE id=?', (jid,)).fetchone()
            if (initial_member is None or current is None or current['rowid'] != initial_member['rowid']
                    or not permits(current['role'], 'documents.write') or job is None or job['status'] == 'failed'):
                raise AccessRevoked(404, 'Der Auftrag wurde wegen eines Rechteentzugs beendet.')

        conn.access_guard = job_access

        def progress(stage, page=0, total=0):
            if self.lease:
                self.lease.check()
            conn.check_access()
            if not _is_member(conn, workspace, user):
                raise IngestError(404, "Kein Zugriff mehr auf diesen Workspace.")
            conn.execute("UPDATE upload_jobs SET status='running',stage=?,page=?,total_pages=?,updated_at=? WHERE id=?",
                         (stage, page, total, now_iso(), jid))

        try:
            progress("reading")
            if row["kind"] == "ocr":
                warning = ocr_refresh.refresh(conn, self.settings, row, progress)
            elif row["saved_at"]:
                # The document transaction committed before interruption: only finish indexing.
                version = conn.execute("SELECT v.id FROM versions v JOIN documents d ON d.id=v.document_id "
                                       "WHERE v.id=? AND d.workspace_id=? AND d.deleted_at IS NULL AND d.purge_pending=0",
                                       (row["result_version_id"], workspace)).fetchone()
                if not version:
                    raise IngestError(409, "Das bereits gespeicherte Dokument wurde gelöscht oder liegt im Papierkorb.")
                progress("indexing", row["total_pages"], row["total_pages"])
                _, warning = reindex(conn, version["id"])
            else:
                result = ingest(conn, self.settings, workspace, user, row["filename"], path.read_bytes(),
                                title=row["title"], document_id=row["target_document_id"], note=row["note"],
                                progress=progress, job_id=jid)
                warning = result["warning"]
            if not _is_member(conn, workspace, user):
                raise IngestError(404, "Kein Zugriff mehr auf diesen Workspace.")
            conn.execute("UPDATE upload_jobs SET status='done',stage='done',warning=?,error=NULL,updated_at=? WHERE id=?",
                         (warning, now_iso(), jid))
        except (CommitUncertain, LeaseLost):
            conn.close()
            raise  # reconnect and recover saved_at; never mark this job failed
        except Exception as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            conn.access_guard = original_guard  # Failure bookkeeping is a worker action.
            message = exc.message if isinstance(exc, (IngestError, AccessRevoked)) else (
                "Die Texterkennung ist fehlgeschlagen. Bitte starte sie erneut." if row["kind"] == "ocr" else
                "Die Verarbeitung ist fehlgeschlagen. Bitte lade die Datei erneut hoch.")
            conn.execute("UPDATE upload_jobs SET status='failed',stage='failed',"
                         "error=COALESCE(CASE WHEN status='failed' THEN error ELSE NULL END,?),updated_at=? WHERE id=?",
                         (message, now_iso(), jid))
            log.warning("Upload-Job fehlgeschlagen: %s", type(exc).__name__)
        finally:
            conn.access_guard = original_guard
            if not conn.raw.closed:
                state = conn.execute("SELECT status FROM upload_jobs WHERE id=?", (jid,)).fetchone()
                if state is None or state["status"] in {"done", "failed"}:
                    remove_staging(path)
        return True
