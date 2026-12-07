"""Database compatibility and transfer tests use fictional archives only."""
from contextlib import closing
import hashlib
import json
import threading

import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings, load_settings
from backend.db import connect, init_db
from backend.main import create_app
from backend.storage.binding import MARKER
from backend.storage.postgres import Connection, parameters, initialize, table_names
from backend.storage.transfer import import_sqlite
from scripts.backup import create_backup, restore_backup, cleanup_orphans
from conftest import PASSWORD, make_pdf, upload


def test_database_url_validation_and_redaction(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "mysql://private-test-password@example.invalid/archive")
    with pytest.raises(ValueError) as error:
        load_settings(tmp_path)
    assert "private-test-password" not in str(error.value)
    settings = Settings(tmp_path, database_url="postgresql://user:private-test-password@localhost/archive")
    assert "private-test-password" not in repr(settings)
    with pytest.raises(ValueError, match='PostgreSQL URL'):
        create_backup(tmp_path, tmp_path.parent / 'invalid-backup.zip', 'invalid-database-target')


def test_parameter_markers_preserve_literals_and_comments():
    assert parameters("SELECT '?' AS literal, ? AS value, '50%' AS percent -- ?\n") == (
        "SELECT '?' AS literal, %s AS value, '50%%' AS percent -- ?\n")
    assert parameters("SELECT 'it''s ?', ? /* ? */") == "SELECT 'it''s ?', %s /* ? */"


def test_postgres_parameters_rows_and_constraint_rollback(postgres_url):
    with closing(connect(postgres_url)) as conn:
        initialize(conn)
        value = "'; DROP TABLE users; -- ? 50% Grüße"
        row = conn.execute("SELECT ?::text AS value, '?' AS question, '50%' AS percent", (value,)).fetchone()
        assert row[0] == row['value'] == value
        assert dict(row) == {'value': value, 'question': '?', 'percent': '50%'}
        conn.begin_write()
        conn.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES('u','u@example.test','hash','now')")
        with pytest.raises(psycopg.IntegrityError):
            conn.execute("INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES('t','missing','now','later')")
        with pytest.raises(psycopg.InternalError, match='aborted'):
            conn.execute('COMMIT')
        conn.execute("ROLLBACK")
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        conn.execute("INSERT INTO users(id,email,password_hash,created_at) VALUES('next','next@example.test','hash','now')")
        assert not conn.in_transaction


def fictional_sqlite(root, monkeypatch):
    from legacy_archive import make_archive
    pdf = make_pdf(["Fictional document for database migration verification."])
    record = make_archive(root, pdf, PASSWORD)
    return pdf, record['did'], record['vid'], record['cookies']


def test_migration_login_files_vectors_chats_and_portable_backup(postgres_url, tmp_path, monkeypatch, fake_rag):
    root = tmp_path / 'archive'
    pdf, did, vid, cookies = fictional_sqlite(root, monkeypatch)
    before = hashlib.sha256((root / 'db/app.db').read_bytes()).digest()
    counts = import_sqlite(root, postgres_url)
    assert counts['documents'] == 1 and counts['messages'] == 2
    assert hashlib.sha256((root / 'db/app.db').read_bytes()).digest() == before
    assert len(fake_rag.calls['index']) == 0  # migration never reindexes
    assert (root / MARKER).exists()
    with closing(connect(postgres_url)) as conn:
        assert conn.execute('SELECT embedding FROM chunks WHERE version_id=?', (vid,)).fetchone()[0] == '[0.1, 0.2, 0.3]'
        assert [r[0] for r in conn.execute('SELECT role FROM messages ORDER BY created_at,rowid')] == ['user','assistant']
        conn.execute("INSERT INTO conversations(id,user_id,title,created_at,workspace_id) SELECT 'new',user_id,'New','now',workspace_id FROM conversations LIMIT 1")
        assert conn.execute("SELECT rowid FROM conversations WHERE id='new'").fetchone()[0] > 1
    app = create_app(root)
    with TestClient(app, base_url='http://localhost') as client:
        client.cookies.update(cookies)
        assert client.get('/api/auth/status').json()['user']['email'] == 'migration@example.test'
        assert client.get(f'/api/versions/{vid}/file').content == pdf
        with pytest.raises(ValueError, match='running'):
            create_backup(root, tmp_path / 'live.zip', postgres_url)
    with pytest.raises(ValueError, match='PostgreSQL'):
        cleanup_orphans(root, delete=True)
    backup = tmp_path / 'archive.zip'
    create_backup(root, backup, postgres_url)
    restored = tmp_path / 'restored'
    from scripts.test_database import isolated_database
    with isolated_database() as restored_url:
        restore_backup(backup, restored, restored_url)
        assert (restored / MARKER).exists()
        assert not (restored / 'db/app.db').exists()
        with monkeypatch.context() as env:
            env.setenv('DATABASE_URL', restored_url)
            with TestClient(create_app(restored), base_url='http://localhost') as client:
                assert client.post('/api/auth/login', json={'email':'migration@example.test','password':PASSWORD}).status_code == 200
                assert client.get(f'/api/versions/{vid}/file').content == pdf
    with pytest.raises(ValueError, match='already bound'):
        import_sqlite(root, postgres_url)


def test_failed_transfer_rolls_back_without_touching_source(postgres_url, tmp_path, monkeypatch, fake_rag):
    root = tmp_path / 'archive'
    fictional_sqlite(root, monkeypatch)
    before = (root / 'db/app.db').read_bytes()
    original = Connection.executemany
    def fail_chunks(self, sql, args):
        if 'INSERT INTO "chunks"' in sql:
            raise RuntimeError('fictional interrupted transfer')
        return original(self, sql, args)
    with monkeypatch.context() as patch:
        patch.setattr(Connection, 'executemany', fail_chunks)
        with pytest.raises(RuntimeError, match='interrupted'):
            import_sqlite(root, postgres_url)
    assert (root / 'db/app.db').read_bytes() == before
    assert not (root / MARKER).exists()
    with closing(connect(postgres_url)) as conn:
        assert all(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] == 0 for table in table_names())
    assert import_sqlite(root, postgres_url)['documents'] == 1


def test_transfer_refuses_populated_target_and_finish_verifies_copy(postgres_url, tmp_path, monkeypatch, fake_rag):
    root = tmp_path / 'archive'
    fictional_sqlite(root, monkeypatch)
    import_sqlite(root, postgres_url)
    (root / MARKER).unlink()  # simulate interruption after commit, before binding
    with pytest.raises(ValueError, match='empty'):
        import_sqlite(root, postgres_url)
    assert import_sqlite(root, postgres_url, finish=True)['documents'] == 1
    (root / MARKER).unlink()
    with closing(connect(postgres_url)) as conn:
        conn.execute("UPDATE documents SET title='Changed after migration'")
    with pytest.raises(ValueError, match='verification'):
        import_sqlite(root, postgres_url, finish=True)
    assert not (root / MARKER).exists()


def test_backend_switch_never_silently_opens_another_archive(postgres_url, tmp_path, monkeypatch, fake_rag):
    root = tmp_path / 'sqlite'
    fictional_sqlite(root, monkeypatch)
    with pytest.raises(ValueError, match='migrate_database'):
        create_app(root)
    import_sqlite(root, postgres_url)
    with pytest.raises(ValueError, match='matching data directory'):
        create_app(tmp_path / 'wrong-files')
    marker = json.loads((root / MARKER).read_text())
    marker['archive_id'] = 'another-database'
    (root / MARKER).write_text(json.dumps(marker))
    with pytest.raises(ValueError, match='different archive'):
        create_app(root)


def test_postgres_serializes_setup_and_rejects_second_service(postgres_url, tmp_path, fake_rag):
    app = create_app(tmp_path / 'archive')
    with TestClient(app, base_url='http://localhost') as client:
        with pytest.raises(ValueError, match='running'):
            create_app(tmp_path / 'archive')
        responses = []
        barrier = threading.Barrier(2)
        def setup(email):
            barrier.wait()
            responses.append(client.post('/api/auth/setup', json={'email': email, 'password': PASSWORD}).status_code)
        threads = [threading.Thread(target=setup, args=(f'user{i}@example.test',)) for i in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(timeout=10)
        assert sorted(responses) == [200, 409]


def test_import_preserves_versions_partial_capture_and_recovers_pending_job(postgres_url, tmp_path, monkeypatch, fake_rag):
    from backend.security import new_id
    from backend.storage import legacy_sqlite as legacy
    from backend.scan_capture import shape
    from legacy_archive import make_archive, insert
    from test_upload_jobs import wait_for
    root = tmp_path / 'archive'
    pending = make_pdf(['Fictional pending upload retained during database migration.'])
    record = make_archive(root, make_pdf(['Fictional first version.']), PASSWORD, pending=pending)
    did, uid, wid = record['did'], record['uid'], record['wid']
    vid, child, child_vid, capture_id, first, second = [new_id() for _ in range(6)]
    with closing(legacy.connect(root / 'db/app.db')) as conn:
        for document, version, number, pages in [(did,vid,2,['Fictional first part.','Fictional second part.']),
                                                 (child,child_vid,1,['Fictional first part.'])]:
            if document == child:
                insert(conn,'documents',id=child,user_id=uid,workspace_id=wid,title='First part',designation='First part',created_at='2026')
            data = make_pdf(pages)
            path = root / 'uploads' / (version + '.pdf'); path.write_bytes(data)
            insert(conn,'versions',id=version,document_id=document,number=number,filename='fictional.pdf',file_path=str(path),
                   mime_type='application/pdf',sha256=hashlib.sha256(data).hexdigest(),page_count=len(pages),created_at='2026',index_status='ready')
            for page, text in enumerate(pages,1):
                insert(conn,'chunks',id=new_id(),version_id=version,page=page,text=text,boxes='[]')
        insert(conn,'scan_imports',id=capture_id,workspace_id=wid,source_version_id=vid,plan=json.dumps({'groups':[[1],[2]],'excluded':[]}),created_at='2026')
        insert(conn,'scan_items',id=first,import_id=capture_id,position=1,pages='[1]',saved_at='2026',document_id=child)
        insert(conn,'scan_items',id=second,import_id=capture_id,position=2,pages='[2]')
        state = shape(conn,wid,uid,capture_id)
    counts = import_sqlite(root, postgres_url)
    assert counts['versions'] == 3 and counts['scan_items'] == 2
    assert (root / 'jobs' / (record['jid'] + '.upload')).read_bytes() == pending
    with TestClient(create_app(root), base_url='http://localhost') as client:
        client.cookies.update(record['cookies'])
        assert client.get(f'/api/versions/{vid}/scan-import').json() == state
        result = client.post(f'/api/scan-imports/{capture_id}/items/{second}', json={'designation':'Second fictional part'})
        assert result.status_code == 200 and result.json()['import']['complete']
        with closing(connect(postgres_url)) as conn:
            assert [r[0] for r in conn.execute('SELECT number FROM versions WHERE document_id=? ORDER BY number',(did,))] == [1,2]
            job = wait_for(lambda: conn.execute('SELECT * FROM upload_jobs WHERE id=?',(record['jid'],)).fetchone(),
                           lambda row: row['status'] in {'done','failed'})
            assert job['status'] == 'done'
            assert client.get(f"/api/versions/{job['result_version_id']}/file").content == pending


def test_missing_database_url_never_creates_sqlite(tmp_path, monkeypatch):
    monkeypatch.delenv('DATABASE_URL')
    with pytest.raises(ValueError, match='required'):
        create_app(tmp_path)
    assert not (tmp_path / 'db/app.db').exists()
    with pytest.raises(ValueError, match='PostgreSQL'):
        connect(tmp_path / 'db/app.db')


def test_legacy_schema_upgrade_uses_private_copy(postgres_url, tmp_path, monkeypatch):
    from backend.storage import legacy_sqlite as legacy
    root=tmp_path/'legacy'
    fictional_sqlite(root,monkeypatch)
    with closing(legacy.connect(root/'db/app.db')) as source:
        source.execute('ALTER TABLE chunks DROP COLUMN embedding_space')
        source.execute('PRAGMA user_version=5')
    before=(root/'db/app.db').read_bytes()
    import_sqlite(root,postgres_url)
    assert (root/'db/app.db').read_bytes() == before
    with closing(connect(postgres_url)) as conn:
        assert conn.execute('SELECT index_status FROM versions').fetchone()[0] == 'keyword_only'
        assert conn.execute('SELECT embedding_space FROM chunks').fetchone()[0] is None


def test_oldest_import_can_finish_after_binding_interruption(postgres_url, tmp_path, monkeypatch):
    from backend.storage import legacy_sqlite as legacy
    from legacy_archive import make_archive
    root = tmp_path / 'oldest'
    record = make_archive(root, make_pdf(['Fictional document before workspaces.']), PASSWORD)
    with closing(legacy.connect(root / 'db/app.db')) as conn:
        conn.execute('PRAGMA foreign_keys=OFF')
        for index in ('ux_documents_ws_demo', 'ix_documents_ws', 'ix_conv_user', 'ix_documents_ws_deleted'):
            conn.execute(f'DROP INDEX {index}')
        for table in ('workspace_invites', 'workspace_members', 'workspace_bootstrap', 'workspaces'):
            conn.execute(f'DROP TABLE {table}')
        for table, fields in [('documents', ['workspace_id', 'deleted_at', 'purge_pending', 'sender', 'designation', 'document_date']),
                              ('conversations', ['workspace_id']), ('chunks', ['lines', 'embedding_space'])]:
            for field in fields:
                conn.execute(f'ALTER TABLE {table} DROP COLUMN {field}')
        conn.execute('PRAGMA user_version=0')
    original = (root / 'db/app.db').read_bytes()
    import_sqlite(root, postgres_url)
    (root / MARKER).unlink()  # commit succeeded, binding was not published
    assert import_sqlite(root, postgres_url, finish=True)['documents'] == 1
    assert (root / 'db/app.db').read_bytes() == original
    with closing(connect(postgres_url)) as conn:
        workspace = conn.execute('SELECT workspace_id FROM documents WHERE id=?', (record['did'],)).fetchone()[0]
        assert conn.execute('SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?',
                            (workspace, record['uid'])).fetchone()[0] == 'owner'
        assert conn.execute('SELECT workspace_id FROM conversations').fetchone()[0] == workspace
        assert conn.execute('SELECT lines FROM chunks').fetchone()[0] == '[]'


def test_database_errors_do_not_escape_to_server_logs(app, client, caplog):
    @app.get('/api/test-database-error')
    def failure():
        with closing(connect(app.state.settings.database_url)) as conn:
            conn.execute('SELECT ?::integer', ('fictional-sensitive-document-content',))
    app.router.routes.insert(0, app.router.routes.pop())  # before the SPA catch-all
    # raise_server_exceptions=True also verifies the original driver error never
    # escapes the HTTP exception middleware to Uvicorn's traceback logger.
    response = client.get('/api/test-database-error')
    assert response.status_code == 500
    assert response.json() == {'detail': 'Interner Fehler.'}
    assert 'fictional-sensitive-document-content' not in caplog.text


def test_legacy_nul_preflight_and_explicit_cleanup(postgres_url, tmp_path, monkeypatch):
    from backend.storage import legacy_sqlite as legacy
    root = tmp_path / 'legacy'
    fictional_sqlite(root, monkeypatch)
    with closing(legacy.connect(root / 'db/app.db')) as conn:
        conn.execute('UPDATE chunks SET text=?',('fictional\x00text',))
    original = (root / 'db/app.db').read_bytes()
    with pytest.raises(ValueError, match=r'chunks.text \(1 rows\).*--strip-nul') as error:
        import_sqlite(root, postgres_url)
    assert 'fictional' not in str(error.value)
    import_sqlite(root, postgres_url, strip_nul=True)
    assert (root / 'db/app.db').read_bytes() == original
    with closing(connect(postgres_url)) as conn:
        assert conn.execute('SELECT text FROM chunks').fetchone()[0] == 'fictionaltext'
        assert conn.execute('SELECT embedding FROM chunks').fetchone()[0] == '[0.1, 0.2, 0.3]'
    (root / MARKER).unlink()
    assert import_sqlite(root, postgres_url, finish=True, strip_nul=True)['chunks'] == 1


def test_legacy_nul_cleanup_never_changes_identifiers(postgres_url, tmp_path, monkeypatch):
    from backend.storage import legacy_sqlite as legacy
    root = tmp_path / 'legacy'
    fictional_sqlite(root, monkeypatch)
    with closing(legacy.connect(root / 'db/app.db')) as conn:
        conn.execute('UPDATE users SET email=?',('fictional\x00@example.test',))
    with pytest.raises(ValueError, match='users.email.*cannot be cleaned'):
        import_sqlite(root, postgres_url, strip_nul=True)
    assert not (root / MARKER).exists()


def test_legacy_nul_cleaner_leaves_binary_values_unchanged():
    import sqlite3
    from backend.storage.legacy_text import clean_nul
    with closing(sqlite3.connect(':memory:', isolation_level=None)) as source:
        source.execute('CREATE TABLE chunks(text TEXT)')
        source.executemany('INSERT INTO chunks(text) VALUES(?)', [('fictional\x00text',), (b'fictional\x00bytes',)])
        clean_nul(source, [('chunks', 'text', 1)])
        assert source.execute('SELECT text FROM chunks ORDER BY rowid').fetchall() == [('fictionaltext',), (b'fictional\x00bytes',)]


def test_startup_refuses_crashed_restore_staging(tmp_path):
    root = tmp_path / 'archive'
    (root / '.raypage-restore-fictional').mkdir(parents=True)
    with pytest.raises(ValueError, match='interrupted restore'):
        create_app(root)


def test_import_pending_purge_keeps_recoverable_state(postgres_url, tmp_path, monkeypatch):
    from backend.storage import legacy_sqlite as legacy
    root = tmp_path / 'legacy'
    fictional_sqlite(root, monkeypatch)
    with closing(legacy.connect(root / 'db/app.db')) as conn:
        conn.execute("UPDATE documents SET purge_pending=1,deleted_at='now'")
        for row in conn.execute('SELECT file_path FROM versions'):
            from pathlib import Path
            Path(row[0]).unlink()
    import_sqlite(root, postgres_url)
    with closing(connect(postgres_url)) as conn:
        assert conn.execute('SELECT purge_pending FROM documents').fetchone()[0] == 1
