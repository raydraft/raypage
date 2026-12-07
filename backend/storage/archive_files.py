"""Shared file-reference checks for backup, restore and legacy import."""
from pathlib import Path


def document_paths(conn, old_root, files_root):
    old_root, files_root = Path(old_root), Path(files_root)
    if not old_root.is_absolute():
        raise ValueError('Invalid original archive path')
    for folder in ('uploads', 'jobs'):
        if (files_root / folder).is_symlink():
            raise ValueError('Archive directories must not be symlinks')
    for row in conn.execute('SELECT v.id,v.file_path,v.original_path,d.purge_pending FROM versions v '
                            'JOIN documents d ON d.id=v.document_id'):
        paths = []
        for value in (row['file_path'], row['original_path']):
            if value is None:
                paths.append(None)
                continue
            try:
                rel = Path(value).relative_to(old_root)
            except ValueError:
                raise ValueError('A document path is outside this archive') from None
            if '..' in rel.parts or not rel.parts or rel.parts[0] != 'uploads':
                raise ValueError('Unsafe document path in database')
            path = files_root / rel
            if any(p.is_symlink() for p in (path, *path.parents) if p != files_root and p.is_relative_to(files_root)):
                raise ValueError('Archive paths must not be symlinks')
            if not path.is_file() and not (row['purge_pending'] == 1 and not path.exists()):
                raise ValueError('A document referenced by the database is missing from the backup or archive')
            paths.append(rel)
        yield row['id'], paths


def validate_files(conn, old_root, files_root):
    for _ in document_paths(conn, old_root, files_root):
        pass
    for row in conn.execute("SELECT id FROM upload_jobs WHERE kind='upload' AND saved_at IS NULL "
                            "AND status IN ('queued','running')"):
        name = row[0] + '.upload'
        path = Path(files_root) / 'jobs' / name
        if Path(name).name != name or path.is_symlink() or not path.is_file():
            raise ValueError('A pending upload file is missing from the backup or archive')
