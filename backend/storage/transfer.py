"""Offline, transactional transfers. No OCR, embedding calls or document text logs."""
from contextlib import closing, contextmanager
import hashlib
import json
import re
from pathlib import Path
import sqlite3
import tempfile

from .binding import MARKER, bind_postgres, check_backend
from .lease import maintenance_lock
from .postgres import initialize, table_names


def sqlite_source(path):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def validate_source(conn, root):
    from .legacy_sqlite import SCHEMA_VERSION
    if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
        raise ValueError("Unsupported legacy SQLite schema")
    if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok" or conn.execute("PRAGMA foreign_key_check").fetchall():
        raise ValueError("SQLite integrity check failed")
    from .archive_files import validate_files
    validate_files(conn, root, root)


def _fingerprint(rows):
    digest = hashlib.sha256()
    count = 0
    for row in rows:
        digest.update(json.dumps(tuple(row), ensure_ascii=True, separators=(",", ":")).encode())
        digest.update(b"\n")
        count += 1
    return count, digest.digest()


def _columns(source, table):
    columns = [r["name"] for r in source.execute(f'PRAGMA table_info("{table}")')]
    if not columns or any(not re.fullmatch(r"[a-z_][a-z0-9_]*", column) for column in columns):
        raise ValueError("Unsupported source database schema")
    return columns


def import_sqlite(root, database_url, *, finish=False, strip_nul=False):
    """Keep the source and files intact. Reject populated targets, never merge data."""
    from ..db import connect
    from scripts.backup import stopped_archive
    root = root.resolve()
    if not database_url or not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError("Set DATABASE_URL to the empty target PostgreSQL database")
    if (root / MARKER).exists():
        raise ValueError("This directory is already bound to PostgreSQL; import is never repeated")
    if any((root / p).is_symlink() for p in ("db", "db/app.db", "uploads", "jobs")):
        raise ValueError("Archive paths must not be symlinks")
    with stopped_archive(root), prepared_source(root / "db/app.db", strip_nul=strip_nul) as source:
        check_backend(root, database_url, importing=True)
        validate_source(source, root)
        with closing(connect(database_url)) as target, maintenance_lock(target):
            initialize(target)
            target.begin_write()
            try:
                for table in table_names():
                    if not finish and target.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                        raise ValueError("Target database must be empty; existing data is never overwritten")
                counts = {}
                for table in table_names(1):
                    columns = ['rowid', *_columns(source, table)]
                    fields = ','.join(f'"{c}"' for c in columns)
                    query = f'SELECT {fields} FROM "{table}" ORDER BY rowid'
                    if not finish:
                        reader = source.execute(query)
                        while rows := reader.fetchmany(500):
                            target.executemany(f'INSERT INTO "{table}"({fields}) VALUES({",".join("?" for _ in columns)})',
                                               [tuple(r) for r in rows])
                    before, after = _fingerprint(source.execute(query)), _fingerprint(target.execute(query))
                    if before != after:
                        raise ValueError("Database transfer verification failed")
                    counts[table] = before[0]
                    target.execute(f"SELECT setval(pg_get_serial_sequence(?, 'rowid'), COALESCE(MAX(rowid),1), COUNT(*)>0) FROM \"{table}\"", (table,))
                target.execute("SET CONSTRAINTS ALL IMMEDIATE")
                target.execute("COMMIT")
                # If publication fails, startup still refuses this directory because
                # SQLite exists. --finish verifies the full copy before binding it.
                bind_postgres(root, target, importing=True)
                return counts
            except BaseException:
                if target.in_transaction:
                    target.execute("ROLLBACK")
                raise


@contextmanager
def prepared_source(path, *, strip_nul=False):
    """Upgrade a private snapshot of an old archive, never the source file."""
    from . import legacy_sqlite as legacy
    from .legacy_text import inspect_nul, validate_nul, clean_nul
    with closing(sqlite_source(path)) as original:
        original.execute("BEGIN")
        version = original.execute("PRAGMA user_version").fetchone()[0]
        if version > legacy.SCHEMA_VERSION:
            raise ValueError("Unsupported legacy SQLite schema")
        if version == legacy.SCHEMA_VERSION:
            found = inspect_nul(original)
            validate_nul(found, strip_nul)
            if not found:
                yield original
                return
        with tempfile.TemporaryDirectory(prefix=".sqlite-import-", dir=path.parent) as temp:
            copy_path = Path(temp) / "snapshot.db"
            with closing(sqlite3.connect(copy_path)) as snapshot:
                original.backup(snapshot)
            with closing(legacy.connect(copy_path)) as snapshot:
                snapshot.executescript(legacy.TABLES)
                legacy.migrate(snapshot)
                found = inspect_nul(snapshot)
                validate_nul(found, strip_nul)
                clean_nul(snapshot, found)
                yield snapshot
