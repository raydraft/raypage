"""Offline PostgreSQL backup/restore. Legacy SQLite backups can only be imported."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import zipfile

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.archive_lock import archive_lock
from backend.db import connect
from backend.storage.binding import MARKER, check_backend, bind_postgres
from backend.storage.lease import maintenance_lock
from backend.storage.postgres import initialize, table_names
from backend.storage.archive_files import validate_files
from backend.storage.snapshot import export_snapshot, import_snapshot, rebase_paths, require_empty

DATA_FOLDERS = {"db", "uploads", "jobs", "security"}


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


@contextmanager
def stopped_archive(root: Path):
    # The actual worker holds this same lock for its whole lifetime.
    with archive_lock(root, exclusive=True), (root / "upload-worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Raypage is running. Stop the service before backing up.") from None
        yield


@contextmanager
def offline_database(root, database_url):
    check_backend(root, database_url)
    if not (root / MARKER).is_file():
        raise ValueError("Archive database binding is missing")
    with stopped_archive(root), closing(connect(database_url)) as conn, maintenance_lock(conn):
        bind_postgres(root, conn)
        yield conn


def cleanup_orphans(root, delete=False, database_url=None):
    root = root.resolve()
    with offline_database(root, database_url) as conn:
        if (root / 'uploads').is_symlink():
            raise ValueError('Archive directories must not be symlinks')
        referenced = {Path(value).name for row in conn.execute("SELECT file_path,original_path FROM versions")
                      for value in row if value}
        candidates = [p for p in (root / 'uploads').iterdir() if p.is_file() and not p.is_symlink()
                      and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.(?:pdf|orig)", p.name)
                      and p.name not in referenced]
        if delete:
            for path in candidates:
                path.unlink()
        return len(candidates)


def create_backup(root, output, database_url=None):
    root = root.resolve()
    if output.resolve().is_relative_to(root):
        raise ValueError("Store the backup outside the archive directory")
    with offline_database(root, database_url) as conn, tempfile.TemporaryDirectory(prefix='.raypage-backup-', dir=output.parent) as temp:
        validate_files(conn, root, root)
        from backend.mfa import validate_secrets
        validate_secrets(conn, root)
        snapshot = Path(temp) / 'tables'
        database = export_snapshot(conn, snapshot)
        paths = {f'db/tables/{p.name}': p for p in snapshot.iterdir()}
        for folder in ('uploads', 'jobs', 'security'):
            base = root / folder
            if base.is_symlink():
                raise ValueError("Symlinks are not supported in backups")
            for path in sorted(base.rglob('*')):
                if path.is_symlink():
                    raise ValueError("Symlinks are not supported in backups")
                if path.is_file():
                    name = path.relative_to(root).as_posix()
                    if '\\' in name:
                        raise ValueError('Unsafe path in backup')
                    paths[name] = path
        metadata = {'format': 2, 'database': database, 'data_dir': str(root),
                    'sha256': {name: digest(path) for name, path in paths.items()}}
        fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, 'wb') as handle:
                with zipfile.ZipFile(handle, 'w', zipfile.ZIP_DEFLATED) as archive:
                    for name, path in paths.items():
                        archive.write(path, name)
                    archive.writestr('backup.json', json.dumps(metadata))
                handle.flush()
                os.fsync(handle.fileno())
            sync_directory(output.parent)
        except BaseException:
            output.unlink(missing_ok=True)
            raise


def unpack_backup(source, staging):
    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        names = [entry.filename for entry in infos]
        if len(names) != len(set(names)) or 'backup.json' not in names:
            raise ValueError("Invalid backup file list")
        metadata = json.loads(archive.read('backup.json'))
        if metadata.get('format') not in (1, 2) or not isinstance(metadata.get('sha256'), dict):
            raise ValueError("Unsupported backup format")
        if set(names) != set(metadata['sha256']) | {'backup.json'}:
            raise ValueError("Backup manifest does not match contents")
        expected_db = {f'db/tables/{table}.csv' for table in table_names(metadata.get('database', {}).get('schema_version'))}
        if metadata['format'] == 2 and {n for n in names if n.startswith('db/')} != expected_db:
            raise ValueError("Invalid database snapshot file list")
        for entry in infos:
            if entry.filename == 'backup.json':
                continue
            rel = PurePosixPath(entry.filename)
            if (rel.is_absolute() or '..' in rel.parts or rel.as_posix() != entry.filename
                    or '\\' in entry.filename or rel.parts[0] not in DATA_FOLDERS
                    or entry.is_dir() or stat.S_ISLNK(entry.external_attr >> 16)):
                raise ValueError("Unsafe path in backup")
            path = staging / entry.filename
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with archive.open(entry) as src, path.open('xb') as dst:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
            path.chmod(0o600)
            if digest(path) != metadata['sha256'][entry.filename]:
                raise ValueError("Backup checksum mismatch")
    for directory in sorted((p for p in staging.rglob('*') if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        sync_directory(directory)
    sync_directory(staging)
    return metadata


def copy_legacy_snapshot(target, path, *, strip_nul=False):
    from backend.storage.transfer import prepared_source, _columns, _fingerprint
    with prepared_source(path, strip_nul=strip_nul) as source:
        if source.execute('PRAGMA quick_check').fetchone()[0] != 'ok' or source.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('Legacy SQLite integrity check failed')
        for table in table_names(1):
            columns = ['rowid', *_columns(source, table)]
            fields = ','.join(f'"{c}"' for c in columns)
            query = f'SELECT {fields} FROM "{table}" ORDER BY rowid'
            reader = source.execute(query)
            while rows := reader.fetchmany(500):
                target.executemany(f'INSERT INTO "{table}"({fields}) VALUES({",".join("?" for _ in columns)})', [tuple(r) for r in rows])
            if _fingerprint(source.execute(query)) != _fingerprint(target.execute(query)):
                raise ValueError('Legacy database verification failed')
            target.execute(f"SELECT setval(pg_get_serial_sequence(?, 'rowid'), COALESCE(MAX(rowid),1), COUNT(*)>0) FROM \"{table}\"", (table,))
        target.execute('SET CONSTRAINTS ALL IMMEDIATE')


def restore_backup(source, target, database_url=None, *, strip_nul=False):
    if target.is_symlink():
        raise ValueError("Restore target must not be a symlink")
    target = target.resolve()
    locks = {'service.lock', 'upload-worker.lock'}
    if target.exists() and any(p.name not in locks or p.is_symlink() or not p.is_file() for p in target.iterdir()):
        raise ValueError("Restore target must be empty; the existing archive is never overwritten")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix='.raypage-restore-', dir=target) as temp:
        staging = Path(temp)
        metadata = unpack_backup(source, staging)
        with stopped_archive(target), closing(connect(database_url)) as conn, maintenance_lock(conn):
            initialize(conn)
            conn.begin_write()
            moved = []
            committing = False
            try:
                require_empty(conn)
                if metadata['format'] == 1:
                    copy_legacy_snapshot(conn, staging / 'db/app.db', strip_nul=strip_nul)
                else:
                    import_snapshot(conn, staging / 'db/tables', metadata['database'])
                rebase_paths(conn, metadata['data_dir'], target, staging)
                allowed = {staging.name, 'service.lock', 'upload-worker.lock'}
                if any(p.name not in allowed for p in target.iterdir()):
                    raise ValueError("Restore target is no longer empty")
                with (target / 'restore.pending').open('x') as pending:
                    pending.write('Restore has not completed. Do not start this archive.\n')
                    pending.flush()
                    os.fsync(pending.fileno())
                sync_directory(target)
                for folder in ('uploads', 'jobs', 'security'):
                    if (staging / folder).exists():
                        shutil.move(str(staging / folder), target / folder)
                        moved.append(target / folder)
                sync_directory(target)
                committing = True
                conn.execute('COMMIT')
                bind_postgres(target, conn, importing=True)
                (target / 'restore.pending').unlink()
                sync_directory(target)
            except BaseException:
                try:
                    if conn.in_transaction:
                        conn.execute('ROLLBACK')
                except Exception:
                    conn.close()  # discard the failed session before cleaning files
                if not committing:
                    for folder in moved:
                        shutil.rmtree(folder)
                    (target / 'restore.pending').unlink(missing_ok=True)
                # Ambiguous commit/binding failures remain blocked. Retry from the
                # intact backup into another empty database and archive directory.
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('create')
    create.add_argument('--data-dir', type=Path, default=Path(os.environ.get('DATA_DIR', 'data')))
    create.add_argument('--output', type=Path, required=True)
    restore = commands.add_parser('restore')
    restore.add_argument('--data-dir', type=Path, required=True)
    restore.add_argument('--input', type=Path, required=True)
    restore.add_argument('--strip-nul', action='store_true', help='Clean supported text fields in legacy SQLite backups')
    cleanup = commands.add_parser('cleanup')
    cleanup.add_argument('--data-dir', type=Path, default=Path(os.environ.get('DATA_DIR', 'data')))
    cleanup.add_argument('--delete', action='store_true')
    args = parser.parse_args()
    database_url = (os.environ.get('DATABASE_URL') or '').strip()
    try:
        if args.command == 'create':
            create_backup(args.data_dir, args.output, database_url)
        elif args.command == 'restore':
            restore_backup(args.input, args.data_dir, database_url, strip_nul=args.strip_nul)
        else:
            count = cleanup_orphans(args.data_dir, args.delete, database_url)
            print(f"Unreferenced files {'removed' if args.delete else 'found'}: {count}")
    except FileExistsError:
        parser.exit(1, "Backup output already exists. Choose a new filename.\n")
    except (ValueError, RuntimeError) as exc:
        parser.exit(1, f"Backup/restore refused: {exc}\n")
    except Exception:
        parser.exit(1, "Backup/restore failed. Check database availability, backup integrity and filesystem permissions.\n")
    print(f'{args.command.capitalize()} completed.')


if __name__ == '__main__':
    main()
