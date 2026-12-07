"""Offline backup/restore. Stop Raypage first; restore only into an empty directory."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import stat
import tempfile
import zipfile
import sys
import re

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.archive_lock import archive_lock

DATA_FOLDERS = {"db", "uploads", "jobs"}


def digest(path: Path) -> str:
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


def cleanup_orphans(root: Path, delete=False):
    """Offline only. Report counts, not private names; unknown files are untouched."""
    root = root.resolve()
    with stopped_archive(root):
        if (root / 'uploads').is_symlink() or (root / 'db').is_symlink():
            raise ValueError('Archive directories must not be symlinks')
        check_database(root / "db/app.db")
        with closing(sqlite3.connect((root / "db/app.db").as_uri() + "?mode=ro", uri=True)) as db:
            referenced = {Path(value).name for row in db.execute("SELECT file_path,original_path FROM versions")
                          for value in row if value}
        candidates = [p for p in (root / "uploads").iterdir() if p.is_file() and not p.is_symlink()
                      and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.(?:pdf|orig)", p.name)
                      and p.name not in referenced]
        if delete:
            for path in candidates:
                path.unlink()
        return len(candidates)


def check_database(path: Path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Database integrity check failed")


def create_backup(root: Path, output: Path):
    root = root.resolve()
    if output.resolve().is_relative_to(root):
        raise ValueError("Store the backup outside the archive directory")
    if not (root / "db/app.db").is_file():
        raise ValueError("Archive database not found")
    with stopped_archive(root):
        check_database(root / "db/app.db")
        paths = []
        for folder in sorted(DATA_FOLDERS):
            base = root / folder
            if base.is_symlink():
                raise ValueError("Symlinks are not supported in backups")
            for path in sorted(base.rglob("*")):
                if path.is_symlink():
                    raise ValueError("Symlinks are not supported in backups")
                if path.is_file():
                    paths.append(path)
        metadata = {"format": 1, "data_dir": str(root), "sha256": {
            p.relative_to(root).as_posix(): digest(p) for p in paths}}
        # Exclusive creation prevents accidental replacement of an existing backup.
        fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle, zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as archive:
                for path in paths:
                    archive.write(path, path.relative_to(root).as_posix())
                archive.writestr("backup.json", json.dumps(metadata))
        except BaseException:
            output.unlink(missing_ok=True)
            raise


def restore_backup(source: Path, target: Path):
    if target.is_symlink():
        raise ValueError("Restore target must not be a symlink")
    target = target.resolve()
    if target.exists() and any(target.iterdir()):
        raise ValueError("Restore target must be empty; the existing archive is never overwritten")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Validate in a private staging directory before placing files into the target.
    target.mkdir(exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=".raypage-restore-", dir=target) as temp:
        staging = Path(temp)
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            names = [entry.filename for entry in infos]
            if len(names) != len(set(names)) or "backup.json" not in names:
                raise ValueError("Invalid backup file list")
            metadata = json.loads(archive.read("backup.json"))
            if metadata.get("format") != 1 or not isinstance(metadata.get("sha256"), dict):
                raise ValueError("Unsupported backup format")
            if set(names) != set(metadata["sha256"]) | {"backup.json"}:
                raise ValueError("Backup manifest does not match contents")
            for entry in infos:
                if entry.filename == "backup.json":
                    continue
                rel = PurePosixPath(entry.filename)
                if (rel.is_absolute() or ".." in rel.parts or rel.as_posix() != entry.filename
                        or "\\" in entry.filename or rel.parts[0] not in DATA_FOLDERS
                        or entry.is_dir() or stat.S_ISLNK(entry.external_attr >> 16)):
                    raise ValueError("Unsafe path in backup")
                path = staging / entry.filename
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                with archive.open(entry) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                path.chmod(0o600)
                if digest(path) != metadata["sha256"][entry.filename]:
                    raise ValueError("Backup checksum mismatch")
        check_database(staging / "db/app.db")
        old_root = Path(metadata["data_dir"])
        if not old_root.is_absolute():
            raise ValueError("Invalid original archive path")
        # Stored file paths are absolute; rebasing permits a restore elsewhere.
        with closing(sqlite3.connect(staging / "db/app.db")) as db:
            for row in db.execute("SELECT id,file_path,original_path FROM versions").fetchall():
                paths = []
                for value in row[1:]:
                    if value is None:
                        paths.append(None)
                        continue
                    rel = Path(value).relative_to(old_root)
                    if ".." in rel.parts or rel.parts[0] != "uploads":
                        raise ValueError("Unsafe document path in database")
                    paths.append(str(target / rel))
                db.execute("UPDATE versions SET file_path=?,original_path=? WHERE id=?", (*paths, row[0]))
            db.commit()
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if any(path != staging for path in target.iterdir()):
            raise ValueError("Restore target is no longer empty")
        for folder in DATA_FOLDERS:
            if (staging / folder).exists():
                shutil.move(str(staging / folder), target / folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--data-dir", type=Path, default=Path(os.environ.get("DATA_DIR", "data")))
    create.add_argument("--output", type=Path, required=True)
    restore = commands.add_parser("restore")
    restore.add_argument("--data-dir", type=Path, required=True)
    restore.add_argument("--input", type=Path, required=True)
    cleanup = commands.add_parser("cleanup")
    cleanup.add_argument("--data-dir", type=Path, default=Path(os.environ.get("DATA_DIR", "data")))
    cleanup.add_argument("--delete", action="store_true", help="Delete unreferenced archive files; otherwise report only")
    args = parser.parse_args()
    try:
        if args.command == "create":
            create_backup(args.data_dir, args.output)
        elif args.command == "restore":
            restore_backup(args.input, args.data_dir)
        else:
            count = cleanup_orphans(args.data_dir, args.delete)
            print(f"Unreferenced files {'removed' if args.delete else 'found'}: {count}")
    except (ValueError, OSError, sqlite3.Error, zipfile.BadZipFile, KeyError) as exc:
        parser.exit(1, f"Backup/restore failed: {exc}\n")
    print(f"{args.command.capitalize()} completed.")


if __name__ == "__main__":
    main()
