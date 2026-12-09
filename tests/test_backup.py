import fcntl
import json
import os
from contextlib import closing
import zipfile

import pytest

from backend.config import load_settings
from backend.db import init_db, connect
from scripts.backup import create_backup as _create_backup, restore_backup as _restore_backup, cleanup_orphans as _cleanup_orphans
from scripts.test_database import isolated_database

def create_backup(root, output):
    return _create_backup(root, output, os.environ['DATABASE_URL'])


def restore_backup(source, target, url=None, **kwargs):
    return _restore_backup(source, target, url or os.environ['DATABASE_URL'], **kwargs)


def cleanup_orphans(root, delete=False):
    return _cleanup_orphans(root, delete, os.environ['DATABASE_URL'])


@pytest.fixture
def restore_url():
    with isolated_database() as url:
        yield url


def sample_archive(root):
    init_db(load_settings(root))
    (root / "uploads/document.pdf").write_bytes(b"fictional-original")
    (root / "jobs").mkdir()
    (root / "jobs/pending.upload").write_bytes(b"pending fictional upload")
    with closing(connect(os.environ['DATABASE_URL'])) as db:
        db.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES('u','u@example.test','hash','now')")
        db.execute("INSERT INTO workspaces(id,name,created_at) VALUES('w','W','now')")
        db.execute("INSERT INTO documents(id,user_id,workspace_id,title,created_at) VALUES('d','u','w','Fictional','now')")
        db.execute("INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,page_count,created_at) "
                   "VALUES('v','d',1,'document.pdf',?,'application/pdf','test',1,'2026-01-01')",
                   (str(root / "uploads/document.pdf"),))


def test_backup_restore_preserves_data_and_rebases_paths(tmp_path, restore_url):
    original, restored = tmp_path / "original", tmp_path / "restored"
    sample_archive(original)
    from backend.administration import record_document
    with closing(connect(os.environ['DATABASE_URL'])) as conn:
        conn.begin_write()
        record_document(conn, 'document.created', 'w', 'u', 'd', version_id='v', version_number=1, origin='upload')
        conn.commit()
    backup = tmp_path / "backup.zip"
    create_backup(original, backup)
    restore_backup(backup, restored, restore_url)
    assert (restored / "uploads/document.pdf").read_bytes() == b"fictional-original"
    assert (restored / "jobs/pending.upload").read_bytes() == b"pending fictional upload"
    with closing(connect(restore_url)) as db:
        assert db.execute("SELECT file_path FROM versions").fetchone()[0] == str(restored / "uploads/document.pdf")
        assert not (restored / "db/app.db").exists()
        event = db.execute('SELECT action,actor_id,workspace_id,document_id,version_id,version_number,origin FROM admin_events').fetchone()
        assert tuple(event) == ('document.created', 'u', 'w', 'd', 'v', 1, 'upload')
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


def test_restore_starts_app_and_serves_original_with_database_updates(tmp_path, fake_rag, restore_url, monkeypatch):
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
        # Database changes must be included in the offline snapshot.
        updates = connect(app.state.settings.database_url)
        updates.execute("UPDATE documents SET sender='Fiktiver Absender' WHERE id=?", (original['document']['id'],))
    create_backup(root, tmp_path / 'archive.zip')
    updates.close()
    restore_backup(tmp_path / 'archive.zip', target, restore_url)
    monkeypatch.setenv('DATABASE_URL', restore_url)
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


@pytest.mark.parametrize('with_nul', [False, True])
def test_legacy_backup_restores_directly_to_postgres(tmp_path, restore_url, fake_rag, monkeypatch, with_nul):
    from fastapi.testclient import TestClient
    from backend.main import create_app
    from conftest import make_pdf, PASSWORD
    from legacy_archive import make_archive
    from scripts.backup import digest
    root, target = tmp_path / 'old', tmp_path / 'restored'
    pdf = make_pdf(['Fictional legacy backup document.'])
    record = make_archive(root, pdf, PASSWORD)
    if with_nul:
        from backend.storage import legacy_sqlite
        with closing(legacy_sqlite.connect(root / 'db/app.db')) as conn:
            conn.execute('UPDATE chunks SET text=?', ('Fictional\x00 text',))
    files = {p.relative_to(root).as_posix(): p for p in root.rglob('*') if p.is_file()}
    backup = tmp_path / 'legacy.zip'
    with zipfile.ZipFile(backup, 'w') as archive:
        for name, path in files.items():
            archive.write(path, name)
        archive.writestr('backup.json', json.dumps({'format': 1, 'data_dir': str(root),
                            'sha256': {name: digest(path) for name, path in files.items()}}))
    if with_nul:
        before = backup.read_bytes()
        with pytest.raises(ValueError, match='NUL'):
            restore_backup(backup, target, restore_url)
        restore_backup(backup, target, restore_url, strip_nul=True)
        assert backup.read_bytes() == before
        with closing(connect(restore_url)) as conn:
            assert conn.execute('SELECT text FROM chunks').fetchone()[0] == 'Fictional text'
    else:
        restore_backup(backup, target, restore_url)
    assert not (target / 'db/app.db').exists()
    monkeypatch.setenv('DATABASE_URL', restore_url)
    with TestClient(create_app(target), base_url='http://localhost') as client:
        assert client.post('/api/auth/login', json={'email':'migration@example.test','password':PASSWORD}).status_code == 200
        assert client.get(f"/api/versions/{record['vid']}/file").content == pdf


def test_restore_invalid_table_count_rolls_back_all_rows(tmp_path, restore_url):
    from backend.storage.postgres import table_names
    root, target = tmp_path / 'original', tmp_path / 'restored'
    sample_archive(root)
    backup, invalid = tmp_path / 'good.zip', tmp_path / 'invalid.zip'
    create_backup(root, backup)
    with zipfile.ZipFile(backup) as src, zipfile.ZipFile(invalid, 'w') as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == 'backup.json':
                metadata = json.loads(data)
                metadata['database']['tables']['versions']['rows'] += 1
                data = json.dumps(metadata).encode()
            dst.writestr(name, data)
    with pytest.raises(ValueError, match='count differs'):
        restore_backup(invalid, target, restore_url)
    with closing(connect(restore_url)) as conn:
        assert all(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] == 0 for table in table_names())
    assert not (target / 'uploads').exists()
    assert not (target / 'database.json').exists()
    assert not (target / 'restore.pending').exists()
    restore_backup(backup, target, restore_url)
    assert (target / 'uploads/document.pdf').read_bytes() == b'fictional-original'


def test_restore_refuses_populated_database_without_changing_it(tmp_path):
    root, target = tmp_path / 'original', tmp_path / 'restored'
    sample_archive(root)
    backup = tmp_path / 'backup.zip'
    create_backup(root, backup)
    with pytest.raises(ValueError, match='database must be empty'):
        restore_backup(backup, target)
    with closing(connect(os.environ['DATABASE_URL'])) as conn:
        assert conn.execute('SELECT title FROM documents').fetchone()[0] == 'Fictional'
    assert (root / 'uploads/document.pdf').read_bytes() == b'fictional-original'
    assert not (target / 'uploads').exists()


def test_interrupted_restore_binding_blocks_startup(tmp_path, restore_url, monkeypatch):
    from backend.main import create_app
    import scripts.backup as backup_module
    root, target = tmp_path / 'original', tmp_path / 'restored'
    sample_archive(root)
    backup = tmp_path / 'backup.zip'
    create_backup(root, backup)
    def interrupted(*args, **kwargs):
        raise OSError('fictional interrupted binding')
    with monkeypatch.context() as patch:
        patch.setattr(backup_module, 'bind_postgres', interrupted)
        with pytest.raises(OSError, match='interrupted'):
            restore_backup(backup, target, restore_url)
    assert backup.exists() and (target / 'restore.pending').exists()
    monkeypatch.setenv('DATABASE_URL', restore_url)
    with pytest.raises(ValueError, match='interrupted restore'):
        create_app(target)


def test_backup_rejects_missing_active_original_before_publishing(tmp_path):
    root = tmp_path / 'archive'
    sample_archive(root)
    (root / 'uploads/document.pdf').unlink()
    output = tmp_path / 'backup.zip'
    with pytest.raises(ValueError, match='document referenced'):
        create_backup(root, output)
    assert not output.exists()


def test_pending_purge_backup_restores_and_can_finish_deletion(tmp_path, restore_url):
    from backend.document_lifecycle import purge_document
    from uuid import uuid4
    root, target = tmp_path / 'archive', tmp_path / 'restored'
    sample_archive(root)
    version_id = str(uuid4())
    with closing(connect(os.environ['DATABASE_URL'])) as conn:
        conn.execute('UPDATE versions SET id=?,file_path=?', (version_id, str(root / 'uploads' / (version_id + '.pdf'))))
        conn.execute("INSERT INTO workspace_members(workspace_id,user_id,role,created_at) VALUES('w','u','owner','now')")
        conn.execute("UPDATE documents SET purge_pending=1,deleted_at='now'")
    (root / 'uploads/document.pdf').unlink()
    backup = tmp_path / 'backup.zip'
    create_backup(root, backup)
    restore_backup(backup, target, restore_url)
    with closing(connect(restore_url)) as conn:
        assert conn.execute('SELECT purge_pending FROM documents').fetchone()[0] == 1
        purge_document(conn, target / 'uploads', 'w', 'u', 'd', 'Fictional')
        assert conn.execute('SELECT COUNT(*) FROM documents').fetchone()[0] == 0
        event = conn.execute("SELECT actor_id,actor_kind FROM admin_events WHERE action='document.purged'").fetchone()
        assert tuple(event) == ('u', 'account')


def test_backup_rejects_missing_queued_input(tmp_path):
    root = tmp_path / 'archive'
    sample_archive(root)
    with closing(connect(os.environ['DATABASE_URL'])) as conn:
        conn.execute("INSERT INTO upload_jobs(id,workspace_id,user_id,filename,status,created_at,updated_at) "
                     "VALUES('missing','w','u','fictional.pdf','queued','now','now')")
    with pytest.raises(ValueError, match='pending upload'):
        create_backup(root, tmp_path / 'backup.zip')


def test_backup_rejects_filename_that_restore_cannot_accept(tmp_path):
    root = tmp_path / 'archive'
    sample_archive(root)
    (root / 'uploads' / 'manual\\file.txt').write_text('fictional')
    output = tmp_path / 'backup.zip'
    with pytest.raises(ValueError, match='Unsafe path'):
        create_backup(root, output)
    assert not output.exists()


def test_restore_retry_after_rollback_connection_failure(tmp_path, restore_url, monkeypatch):
    import scripts.backup as backup_module
    from backend.storage.postgres import Connection
    import psycopg
    root, target = tmp_path / 'archive', tmp_path / 'restored'
    sample_archive(root)
    backup = tmp_path / 'backup.zip'
    create_backup(root, backup)
    execute = Connection.execute
    def failed_rollback(self, query, args=None):
        if query == 'ROLLBACK':
            self.raw.close()
            raise psycopg.OperationalError('fictional rollback disconnect')
        return execute(self, query, args)
    sync_directory = backup_module.sync_directory
    def before_commit(path):
        if path == target and (target / 'uploads').exists():
            raise OSError('fictional publication failure')
        return sync_directory(path)
    with monkeypatch.context() as patch:
        patch.setattr(Connection, 'execute', failed_rollback)
        patch.setattr(backup_module, 'sync_directory', before_commit)
        with pytest.raises(OSError, match='publication'):
            restore_backup(backup, target, restore_url)
    assert {p.name for p in target.iterdir()} == {'service.lock', 'upload-worker.lock'}
    restore_backup(backup, target, restore_url)
    assert (target / 'uploads/document.pdf').read_bytes() == b'fictional-original'


def test_restore_can_retry_after_connection_failure(tmp_path, restore_url):
    root, target = tmp_path / 'archive', tmp_path / 'restored'
    sample_archive(root)
    backup = tmp_path / 'backup.zip'
    create_backup(root, backup)
    with pytest.raises(RuntimeError, match='connection failed'):
        restore_backup(backup, target, 'postgresql://test:fictional@127.0.0.1:9/raypage_test')
    assert {p.name for p in target.iterdir()} == {'service.lock','upload-worker.lock'}
    restore_backup(backup, target, restore_url)
    assert (target / 'uploads/document.pdf').is_file()


def test_restore_never_accepts_symlink_as_leftover_lock(tmp_path, restore_url):
    root, target = tmp_path / 'archive', tmp_path / 'restored'
    sample_archive(root)
    backup = tmp_path / 'backup.zip'
    create_backup(root, backup)
    target.mkdir()
    outside = tmp_path / 'outside'; outside.write_text('fictional unrelated file')
    (target / 'service.lock').symlink_to(outside)
    with pytest.raises(ValueError, match='empty'):
        restore_backup(backup, target, restore_url)
    assert outside.read_text() == 'fictional unrelated file'
