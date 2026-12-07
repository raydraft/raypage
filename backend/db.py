"""SQLite-Verbindung, Schema und Migration."""
from __future__ import annotations

import os
import sqlite3

from .config import Settings
from .security import new_id, now_iso

SCHEMA_VERSION = 8
PERSONAL_NAME = "Persönlicher Workspace"

TABLES = """
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workspaces(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL,
  archive_revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS workspace_members(
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK(role IN ('owner','member')), created_at TEXT NOT NULL,
  PRIMARY KEY(workspace_id, user_id));
CREATE TABLE IF NOT EXISTS workspace_invites(
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  email TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
  created_by TEXT REFERENCES users(id) ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS workspace_bootstrap(
  user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS documents(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, created_at TEXT NOT NULL, demo_key TEXT,
  workspace_id TEXT REFERENCES workspaces(id) ON DELETE CASCADE,
  deleted_at TEXT, purge_pending INTEGER NOT NULL DEFAULT 0,
  sender TEXT NOT NULL DEFAULT '', designation TEXT NOT NULL DEFAULT '', document_date TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS versions(
  id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  number INTEGER NOT NULL, filename TEXT NOT NULL, file_path TEXT NOT NULL, mime_type TEXT NOT NULL,
  sha256 TEXT NOT NULL, page_count INTEGER NOT NULL, created_at TEXT NOT NULL, note TEXT,
  index_status TEXT NOT NULL DEFAULT 'pending', original_path TEXT,
  UNIQUE(document_id, number));
CREATE INDEX IF NOT EXISTS ix_versions_doc ON versions(document_id);
CREATE TABLE IF NOT EXISTS chunks(
  id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
  page INTEGER NOT NULL, text TEXT NOT NULL, boxes TEXT NOT NULL, embedding TEXT,
  lines TEXT NOT NULL DEFAULT '[]', embedding_space TEXT);
CREATE INDEX IF NOT EXISTS ix_chunks_version ON chunks(version_id, page);
CREATE TABLE IF NOT EXISTS conversations(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, created_at TEXT NOT NULL,
  workspace_id TEXT REFERENCES workspaces(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS messages(
  id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role TEXT NOT NULL, content TEXT NOT NULL, citations TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_msg_conv ON messages(conversation_id);
CREATE TABLE IF NOT EXISTS scan_imports(
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  source_version_id TEXT NOT NULL UNIQUE REFERENCES versions(id) ON DELETE CASCADE,
  plan TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scan_items(
  id TEXT PRIMARY KEY, import_id TEXT NOT NULL REFERENCES scan_imports(id) ON DELETE CASCADE,
  position INTEGER NOT NULL, pages TEXT NOT NULL, saved_at TEXT,
  document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
  UNIQUE(import_id,position));
CREATE TABLE IF NOT EXISTS upload_jobs(
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  filename TEXT NOT NULL, title TEXT, target_document_id TEXT, note TEXT,
  kind TEXT NOT NULL DEFAULT 'upload',
  status TEXT NOT NULL DEFAULT 'queued', stage TEXT NOT NULL DEFAULT 'queued',
  page INTEGER NOT NULL DEFAULT 0, total_pages INTEGER NOT NULL DEFAULT 0,
  result_document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
  result_version_id TEXT REFERENCES versions(id) ON DELETE SET NULL, saved_at TEXT,
  warning TEXT, error TEXT, dismissed_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_upload_jobs_owner ON upload_jobs(workspace_id,user_id,created_at);
CREATE TABLE IF NOT EXISTS inbox_bindings(
  workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
  source_id TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  path_key TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, last_checked TEXT, error TEXT, notice TEXT);
CREATE TABLE IF NOT EXISTS inbox_receipts(
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  sha256 TEXT NOT NULL, filename TEXT NOT NULL, created_at TEXT NOT NULL,
  existing INTEGER NOT NULL DEFAULT 0,
  job_id TEXT REFERENCES upload_jobs(id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
  PRIMARY KEY(workspace_id,sha256));
CREATE TABLE IF NOT EXISTS inbox_file_cache(
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  source_id TEXT NOT NULL, path_key TEXT NOT NULL, entry_key TEXT NOT NULL,
  signature TEXT NOT NULL, sha256 TEXT NOT NULL,
  PRIMARY KEY(workspace_id,source_id,path_key,entry_key));
"""

# Indizes über workspace_id dürfen erst nach den ALTER TABLE der Migration entstehen.
INDEX_STATEMENTS = (
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_documents_ws_demo ON documents(workspace_id, demo_key) WHERE demo_key IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_documents_user ON documents(user_id)",
    "CREATE INDEX IF NOT EXISTS ix_documents_ws ON documents(workspace_id)",
    "CREATE INDEX IF NOT EXISTS ix_conv_user ON conversations(user_id, workspace_id)",
    "CREATE INDEX IF NOT EXISTS ix_members_user ON workspace_members(user_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_invites_ws_email ON workspace_invites(workspace_id, email)",
)
# Erst nach der v1->v2-Migration anlegbar (Spalten deleted_at/purge_pending).
INDEX_STATEMENTS_V2 = (
    "CREATE INDEX IF NOT EXISTS ix_documents_ws_deleted ON documents(workspace_id, deleted_at)",
)
# Vollständiges Zielschema für frische (In-Memory-)Datenbanken.
SCHEMA = TABLES + ";\n".join(INDEX_STATEMENTS + INDEX_STATEMENTS_V2) + ";\n"


def connect(path) -> sqlite3.Connection:
    # Autocommit-Modus; Transaktionen werden explizit mit BEGIN IMMEDIATE geöffnet.
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def create_personal_workspace(conn, user_id: str) -> str | None:
    """Innerhalb einer offenen Transaktion. Höchstens einmal je Nutzer (auch nicht nach Austritt aus allen
    Workspaces erneut). Übernimmt verwaiste Altdaten des Nutzers."""
    if conn.execute("SELECT 1 FROM workspace_bootstrap WHERE user_id=?", (user_id,)).fetchone():
        return None
    ws, now = new_id(), now_iso()
    conn.execute("INSERT INTO workspaces(id,name,created_at) VALUES(?,?,?)", (ws, PERSONAL_NAME, now))
    conn.execute("INSERT INTO workspace_members(workspace_id,user_id,role,created_at) VALUES(?,?,?,?)",
                 (ws, user_id, "owner", now))
    conn.execute("UPDATE documents SET workspace_id=? WHERE user_id=? AND workspace_id IS NULL", (ws, user_id))
    conn.execute("UPDATE conversations SET workspace_id=? WHERE user_id=? AND workspace_id IS NULL", (ws, user_id))
    conn.execute("INSERT INTO workspace_bootstrap(user_id) VALUES(?)", (user_id,))
    return ws


def ensure_personal_workspace(conn, user_id: str) -> None:
    """Holt für direkt angelegte Altnutzer den persönlichen Workspace nach (eigene Transaktion)."""
    if conn.execute("SELECT 1 FROM workspace_bootstrap WHERE user_id=?", (user_id,)).fetchone():
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
            create_personal_workspace(conn, user_id)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _columns(conn, table) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def _version(conn) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _step_v1(conn) -> None:
    if "lines" not in _columns(conn, "chunks"):
        conn.execute("ALTER TABLE chunks ADD COLUMN lines TEXT NOT NULL DEFAULT '[]'")
    for table in ("documents", "conversations"):
        if "workspace_id" not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN workspace_id TEXT "
                         "REFERENCES workspaces(id) ON DELETE CASCADE")
    conn.execute("DROP INDEX IF EXISTS ux_documents_demo")
    for stmt in INDEX_STATEMENTS:
        conn.execute(stmt)
    for u in conn.execute("SELECT id FROM users ORDER BY created_at, rowid").fetchall():
        create_personal_workspace(conn, u["id"])


def _step_v2(conn) -> None:
    """Papierkorb: deleted_at/purge_pending an Dokumenten, archive_revision an Workspaces."""
    doc_cols = _columns(conn, "documents")
    if "deleted_at" not in doc_cols:
        conn.execute("ALTER TABLE documents ADD COLUMN deleted_at TEXT")
    if "purge_pending" not in doc_cols:
        conn.execute("ALTER TABLE documents ADD COLUMN purge_pending INTEGER NOT NULL DEFAULT 0")
    if "archive_revision" not in _columns(conn, "workspaces"):
        conn.execute("ALTER TABLE workspaces ADD COLUMN archive_revision INTEGER NOT NULL DEFAULT 0")
    for stmt in INDEX_STATEMENTS_V2:
        conn.execute(stmt)


def _step_v3(conn) -> None:
    columns = _columns(conn, "documents")
    for column in ("sender", "designation", "document_date"):
        if column not in columns:
            conn.execute(f"ALTER TABLE documents ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")


def _step_v4(conn) -> None:
    # Additive upload_jobs table/index are created by TABLES before migration.
    conn.execute("SELECT id FROM upload_jobs LIMIT 0")


def _step_v5(conn) -> None:
    if "kind" not in _columns(conn, "upload_jobs"):
        conn.execute("ALTER TABLE upload_jobs ADD COLUMN kind TEXT NOT NULL DEFAULT 'upload'")


def _step_v6(conn) -> None:
    # Legacy vectors have no trustworthy provider identity. Keep the text searchable.
    if "embedding_space" not in _columns(conn, "chunks"):
        conn.execute("ALTER TABLE chunks ADD COLUMN embedding_space TEXT")
        conn.execute("UPDATE versions SET index_status='keyword_only' WHERE id IN "
                     "(SELECT version_id FROM chunks WHERE embedding IS NOT NULL)")


def _step_v7(conn) -> None:
    # Additive inbox tables are created by TABLES before migration.
    conn.execute("SELECT source_id FROM inbox_bindings LIMIT 0")
    conn.execute("SELECT sha256 FROM inbox_receipts LIMIT 0")


def _step_v8(conn):
    conn.execute("SELECT entry_key FROM inbox_file_cache LIMIT 0")
    # Scrub historical metadata whose document has already been purged.
    conn.execute("UPDATE inbox_receipts SET filename='Gelöschtes Dokument' WHERE job_id IN "
                 "(SELECT id FROM upload_jobs WHERE (saved_at IS NOT NULL AND result_document_id IS NULL) OR "
                 "(target_document_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM documents d WHERE d.id=upload_jobs.target_document_id)))")
    conn.execute("UPDATE upload_jobs SET filename='Gelöschtes Dokument',title=NULL,note=NULL,warning=NULL,error=NULL "
                 "WHERE (saved_at IS NOT NULL AND result_document_id IS NULL) OR "
                 "(target_document_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM documents d WHERE d.id=upload_jobs.target_document_id))")
    conn.execute("UPDATE inbox_receipts SET filename='Gelöschtes Dokument' WHERE existing=1 AND NOT EXISTS "
                 "(SELECT 1 FROM versions v JOIN documents d ON d.id=v.document_id "
                 "WHERE d.workspace_id=inbox_receipts.workspace_id AND v.sha256=inbox_receipts.sha256)")


MIGRATIONS = ((1, _step_v1), (2, _step_v2), (3, _step_v3), (4, _step_v4), (5, _step_v5), (6, _step_v6), (7, _step_v7), (8, _step_v8))


def migrate(conn) -> None:
    """Je Schritt eigene Transaktion, idempotent; Stand in PRAGMA user_version (v0 -> v1 -> v2)."""
    for target, step in MIGRATIONS:
        if _version(conn) >= target:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            if _version(conn) < target:  # unter Schreibsperre erneut
                step(conn)
                conn.execute(f"PRAGMA user_version={target}")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def init_db(settings: Settings) -> None:
    for d in (settings.data_dir, settings.db_path.parent, settings.uploads_dir):
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    conn = connect(settings.db_path)
    try:
        conn.executescript(TABLES)
        migrate(conn)
        if "lines" not in _columns(conn, "chunks"):  # ältere Migration, unabhängig von user_version
            try:
                conn.execute("ALTER TABLE chunks ADD COLUMN lines TEXT NOT NULL DEFAULT '[]'")
            except sqlite3.OperationalError:  # paralleler Start hat die Spalte schon angelegt
                pass
    finally:
        conn.close()
