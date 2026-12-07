import fcntl
import json
from pathlib import Path
import sqlite3
import zipfile

import pytest

from backend.config import load_settings
from backend.db import init_db
from scripts.backup import create_backup, restore_backup, cleanup_orphans


def sample_archive(root):
    init_db(load_settings(root))
    (root / "uploads/document.pdf").write_bytes(b"fictional-original")
    (root / "jobs").mkdir()
    (root / "jobs/pending.upload").write_bytes(b"pending fictional upload")
    with sqlite3.connect(root / "db/app.db") as db:
        db.execute("INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,page_count,created_at) "
                   "VALUES('v','d',1,'document.pdf',?,'application/pdf','test',1,'2026-01-01')",
                   (str(root / "uploads/document.pdf"),))


def test_backup_restore_preserves_data_and_rebases_paths(tmp_path):
    original, restored = tmp_path / "original", tmp_path / "restored"
    sample_archive(original)
    backup = tmp_path / "backup.zip"
    create_backup(original, backup)
    restore_backup(backup, restored)
    assert (restored / "uploads/document.pdf").read_bytes() == b"fictional-original"
    assert (restored / "jobs/pending.upload").read_bytes() == b"pending fictional upload"
    with sqlite3.connect(restored / "db/app.db") as db:
        assert db.execute("SELECT file_path FROM versions").fetchone()[0] == str(restored / "uploads/document.pdf")
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    with pytest.raises(ValueError, match="empty"):
        restore_backup(backup, original)
    with pytest.raises(FileExistsError):
        create_backup(original, backup)


def test_backup_refuses_running_worker(tmp_path):
    original = tmp_path / "original"
    sample_archive(original)
    with (original / "upload-worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="running"):
            create_backup(original, tmp_path / "backup.zip")
    assert not (tmp_path / "backup.zip").exists()


def test_offline_cleanup_refuses_live_web_service_even_without_worker(client, app, tmp_path):
    app.state.upload_worker.stop()
    try:
        with pytest.raises(ValueError, match='running'):
            cleanup_orphans(app.state.settings.data_dir, delete=True)
        with pytest.raises(ValueError, match='running'):
            create_backup(app.state.settings.data_dir, tmp_path / 'blocked.zip')
    finally:
        app.state.upload_worker.start()


def test_offline_cleanup_preserves_referenced_unknown_and_external_files(tmp_path):
    import uuid
    root = tmp_path / 'archive'
    sample_archive(root)
    orphan = root / 'uploads' / (str(uuid.uuid4()) + '.pdf')
    orphan.write_bytes(b'fictional orphan')
    unknown = root / 'uploads' / 'unknown.txt'; unknown.write_text('leave me')
    outside = tmp_path / 'outside.pdf'; outside.write_bytes(b'external source')
    (root / 'uploads' / (str(uuid.uuid4()) + '.pdf')).symlink_to(outside)
    assert cleanup_orphans(root) == 1 and orphan.exists()
    assert cleanup_orphans(root, delete=True) == 1 and not orphan.exists()
    assert (root / 'uploads/document.pdf').exists() and unknown.exists() and outside.exists()
    moved = root / 'uploads'
    moved.rename(root / 'saved-uploads')
    moved.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match='symlinks'):
        cleanup_orphans(root, delete=True)


def test_restore_starts_app_and_serves_original_with_wal_data(tmp_path, fake_rag):
    from fastapi.testclient import TestClient
    from backend.main import create_app
    from backend.db import connect
    from conftest import make_pdf, upload, PASSWORD
    root, target = tmp_path / 'original', tmp_path / 'restored'
    app = create_app(root)
    pdf = make_pdf(['Fiktiver Brief fuer einen echten Restore-Test.'])
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email':'backup@example.test','password':PASSWORD})
        original = upload(client, pdf).json()
        # Keep WAL present after application shutdown; no concurrent writer during backup.
        wal = connect(app.state.settings.db_path)
        wal.execute('PRAGMA wal_autocheckpoint=0')
        wal.execute("UPDATE documents SET sender='Fiktiver Absender' WHERE id=?", (original['document']['id'],))
    assert (root / 'db/app.db-wal').exists()
    create_backup(root, tmp_path / 'archive.zip')
    wal.close()
    restore_backup(tmp_path / 'archive.zip', target)
    with TestClient(create_app(target), base_url='http://localhost') as client:
        assert client.post('/api/auth/login', json={'email':'backup@example.test','password':PASSWORD}).status_code == 200
        assert client.get('/api/documents').json()[0]['sender'] == 'Fiktiver Absender'
        assert client.get(f"/api/versions/{original['version']['id']}/file").content == pdf


@pytest.mark.parametrize("name", ["../escaped", "/tmp/escaped", "uploads/../../escaped", "uploads/link"])
def test_restore_rejects_escaping_paths_and_links(tmp_path, name):
    backup = tmp_path / "bad.zip"
    with zipfile.ZipFile(backup, "w") as archive:
        archive.writestr("backup.json", json.dumps({"format": 1, "data_dir": "/old", "sha256": {name: "x"}}))
        info = zipfile.ZipInfo(name)
        if name.endswith("link"):
            info.external_attr = 0o120777 << 16
        archive.writestr(info, "anything")
    with pytest.raises(ValueError, match="Unsafe"):
        restore_backup(backup, tmp_path / "restored")
    assert not list((tmp_path / "restored").iterdir())


def test_restore_detects_corruption_before_publishing_data(tmp_path):
    original = tmp_path / "original"
    sample_archive(original)
    backup, corrupt = tmp_path / "backup.zip", tmp_path / "corrupt.zip"
    create_backup(original, backup)
    with zipfile.ZipFile(backup) as src, zipfile.ZipFile(corrupt, "w") as dst:
        for name in src.namelist():
            dst.writestr(name, b"corrupt" if name == "uploads/document.pdf" else src.read(name))
    with pytest.raises(ValueError, match="checksum"):
        restore_backup(corrupt, tmp_path / "restored")
    assert not list((tmp_path / "restored").iterdir())
