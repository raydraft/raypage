"""Bind an archive's files to its PostgreSQL database without storing secrets."""
import json
import os
import tempfile

MARKER = "database.json"


def check_backend(root, database_url, *, importing=False):
    if not database_url or not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError("DATABASE_URL is required and must be a PostgreSQL URL")
    marker = root / MARKER
    if marker.is_symlink():
        raise ValueError("Database binding must not be a symlink")
    if (root / "restore.pending").exists() or any(root.glob('.raypage-restore-*')):
        raise ValueError("An interrupted restore needs attention; do not start this archive")
    if not marker.exists() and (root / "db/app.db").exists() and not importing:
        raise ValueError("SQLite archive found. Stop Raypage and run scripts/migrate_database.py first")


def bind_postgres(root, conn, *, importing=False):
    from .postgres import table_names
    marker = root / MARKER
    archive_id = conn.execute("SELECT archive_id FROM raypage_schema WHERE singleton=1").fetchone()[0]
    if marker.exists():
        binding = json.loads(marker.read_text())
        if binding != {"backend": "postgresql", "archive_id": archive_id}:
            raise ValueError("DATABASE_URL points to a different archive database")
        return
    if not importing and any(conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone() for table in table_names()):
        raise ValueError("PostgreSQL already contains an archive; use its matching data directory or restore a backup")
    # Publish a complete file exclusively. A crash never exposes partial JSON.
    fd, temp = tempfile.mkstemp(prefix=".database-", dir=root)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump({"backend": "postgresql", "archive_id": archive_id}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temp, marker)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        os.unlink(temp)
