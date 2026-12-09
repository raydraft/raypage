"""PostgreSQL connections and workspace bootstrap."""
from __future__ import annotations

from contextlib import closing
import logging
import os
import psycopg

from .security import new_id, now_iso
from .storage.postgres import Connection, initialize
from .storage.binding import check_backend, bind_postgres

PERSONAL_NAME = "Persönlicher Workspace"
INTEGRITY_ERRORS = (psycopg.IntegrityError,)
DATABASE_ERRORS = (psycopg.Error,)


def connect(database_url, guard=None):
    if not isinstance(database_url, str) or not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError("Set DATABASE_URL to a PostgreSQL connection URL")
    return Connection(database_url, guard=guard)


def init_db(settings):
    check_backend(settings.data_dir, settings.database_url)
    for directory in (settings.data_dir, settings.uploads_dir):
        directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
    from .archive_lock import archive_lock
    from .storage.lease import maintenance_lock
    with archive_lock(settings.data_dir, exclusive=True), closing(connect(settings.database_url)) as conn, maintenance_lock(conn):
        initialize(conn)
        bind_postgres(settings.data_dir, conn)
        from .mfa import MFAKeyError, purge_pending, validate_secrets
        purge_pending(conn)
        try:
            validate_secrets(conn, settings.data_dir)
        except MFAKeyError as exc:
            logging.getLogger('raypage').warning('%s', exc)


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
    conn.begin_write()
    try:
        if conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
            create_personal_workspace(conn, user_id)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
