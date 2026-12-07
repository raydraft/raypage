"""Failure cases against real PostgreSQL, with fictional documents only."""
from contextlib import closing
from pathlib import Path
import threading
import uuid

import psycopg
import pytest

from backend.db import connect
from backend.storage.postgres import Connection
from backend.storage.transactions import CommitUncertain
from backend.storage.lease import LeaseLost, maintenance_lock
from conftest import make_pdf, upload


def lose_commit(monkeypatch, committed=True):
    execute = Connection.execute
    state = []
    def failure(self, query, args=None):
        if query == 'COMMIT' and not state:
            state.append(True)
            if committed:
                execute(self, query, args)
            else:
                self.raw.close()  # server rolls back, reply never reaches caller
            raise psycopg.OperationalError('fictional lost commit acknowledgement')
        return execute(self, query, args)
    monkeypatch.setattr(Connection, 'execute', failure)
    return state


@pytest.mark.parametrize('committed', [False, True])
def test_uncertain_upload_keeps_files(client, app, monkeypatch, committed):
    with monkeypatch.context() as patch:
        injected = lose_commit(patch, committed)
        response = upload(client, make_pdf(['A fictional document with enough text for extraction.']))
    assert injected and response.status_code == 503
    with closing(connect(app.state.settings.database_url)) as conn:
        rows = conn.execute('SELECT file_path FROM versions').fetchall()
    assert len(rows) == int(committed)
    assert all(Path(r[0]).is_file() for r in rows)
    assert len(list(app.state.settings.uploads_dir.glob('*.pdf'))) == 1


@pytest.mark.parametrize('committed', [False, True])
def test_enqueue_retry_uses_same_request_id_and_preserves_input(client, app, monkeypatch, committed):
    app.state.upload_worker.stop()
    jid = str(uuid.uuid4())
    pdf = make_pdf(['Fictional queued document with sufficient text.'])
    def enqueue():
        return client.post('/api/upload-jobs', data={'request_id':jid}, files={'file':('fictional.pdf',pdf,'application/pdf')})
    with monkeypatch.context() as patch:
        lose_commit(patch, committed)
        assert enqueue().status_code == 503
    assert (app.state.settings.data_dir / 'jobs' / (jid+'.upload')).read_bytes() == pdf
    assert enqueue().status_code == 202
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM upload_jobs').fetchone()[0] == 1
        assert app.state.upload_worker.process_next(conn)
        assert conn.execute('SELECT status FROM upload_jobs WHERE id=?',(jid,)).fetchone()[0] == 'done'
        assert conn.execute('SELECT COUNT(*) FROM versions').fetchone()[0] == 1


@pytest.mark.parametrize('committed', [False, True])
def test_worker_recovers_uncertain_document_commit(client, app, monkeypatch, committed):
    worker = app.state.upload_worker
    worker.stop()
    jid = str(uuid.uuid4())
    pdf = make_pdf(['Fictional durable worker input with sufficient text.'])
    assert client.post('/api/upload-jobs', data={'request_id':jid}, files={'file':('fictional.pdf',pdf,'application/pdf')}).status_code == 202
    with closing(connect(app.state.settings.database_url, guard=app.state.database_lease.check)) as conn:
        with monkeypatch.context() as patch:
            lose_commit(patch, committed)
            with pytest.raises(CommitUncertain):
                worker.process_next(conn)
    assert (app.state.settings.data_dir / 'jobs' / (jid+'.upload')).read_bytes() == pdf
    with closing(connect(app.state.settings.database_url, guard=app.state.database_lease.check)) as conn:
        conn.execute("UPDATE upload_jobs SET status='queued' WHERE status='running'")
        assert worker.process_next(conn)
        assert conn.execute('SELECT status FROM upload_jobs WHERE id=?',(jid,)).fetchone()[0] == 'done'
        rows = conn.execute('SELECT file_path FROM versions').fetchall()
        assert len(rows) == 1 and Path(rows[0][0]).read_bytes() == pdf
    assert not (app.state.settings.data_dir / 'jobs' / (jid+'.upload')).exists()


@pytest.mark.parametrize('legacy', [False, True])
@pytest.mark.parametrize('failure', ['commit', 'lease'])
def test_uncertain_scan_commit_preserves_parts(client, app, monkeypatch, legacy, failure):
    scan = upload(client, make_pdf(['Fictional first document with sufficient text.','Fictional second document with sufficient text.'])).json()
    vid = scan['version']['id']
    if legacy:
        endpoint = f'/api/versions/{vid}/scan-commit'
        body = {'groups':[{'pages':[1],'title':'First'},{'pages':[2],'title':'Second'}],'excluded_pages':[]}
    else:
        plan = client.post(f'/api/versions/{vid}/scan-import', json={'groups':[{'pages':[1]},{'pages':[2]}],'excluded_pages':[]}).json()
        endpoint = f"/api/scan-imports/{plan['id']}/items/{plan['items'][0]['id']}"
        body = {'designation':'First'}
    with monkeypatch.context() as patch:
        if failure == 'commit':
            lose_commit(patch)
        else:
            def lost(self):
                raise LeaseLost('fictional lost lease before write')
            patch.setattr(Connection, 'begin_write', lost)
        assert client.post(endpoint,json=body).status_code == 503
    with closing(connect(app.state.settings.database_url)) as conn:
        paths = conn.execute('SELECT file_path FROM versions').fetchall()
        assert len(paths) == ((3 if legacy else 2) if failure == 'commit' else 1)
        assert all(Path(p[0]).is_file() for p in paths)
    assert client.post(endpoint,json=body).status_code == (409 if legacy and failure == 'commit' else 200)


def test_lease_loss_blocks_health_requests_and_new_writes(client, app):
    lease = app.state.database_lease
    guarded = connect(app.state.settings.database_url, guard=lease.check)
    with closing(connect(app.state.settings.database_url)) as admin:
        pid = lease.conn.raw.info.backend_pid
        assert admin.execute('SELECT pg_terminate_backend(?)',(pid,)).fetchone()[0]
    try:
        assert client.get('/api/health').status_code == 503
        assert client.get('/api/documents').status_code == 503
        with pytest.raises(LeaseLost):
            guarded.execute("UPDATE users SET email='changed@example.test'")
        assert not guarded.in_transaction
    finally:
        guarded.close()
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT email FROM users').fetchone()[0] == 'a@example.org'
        with maintenance_lock(conn):
            assert lease.healthy is False  # no transparent reconnect while maintenance owns DB


def test_lease_handover_waits_for_inflight_transaction(client, app):
    conn = connect(app.state.settings.database_url, guard=app.state.database_lease.check)
    conn.begin_write()
    with closing(connect(app.state.settings.database_url)) as admin:
        admin.execute('SELECT pg_terminate_backend(?)',(app.state.database_lease.conn.raw.info.backend_pid,))
    attempting, acquired = threading.Event(), threading.Event()
    errors = []
    def maintenance():
        try:
            with closing(connect(app.state.settings.database_url)) as other:
                attempting.set()
                with maintenance_lock(other):
                    acquired.set()
        except Exception as exc:
            errors.append(type(exc).__name__)
    thread = threading.Thread(target=maintenance)
    thread.start()
    try:
        assert attempting.wait(5)
        assert not acquired.wait(.1)
    finally:
        conn.rollback()
        conn.close()
        thread.join(5)
    assert acquired.is_set() and not errors and not thread.is_alive()


def test_nul_input_is_rejected_without_driver_details(client):
    response = client.post('/api/workspaces', json={'name':'fictional\x00name'})
    assert response.status_code == 422
    assert 'fictional' not in response.text


def test_nul_upload_title_rejected_before_writing_files(client, app):
    response = upload(client, make_pdf(['Fictional document with enough text.']), title='bad\x00title')
    assert response.status_code == 422
    assert not list(app.state.settings.uploads_dir.glob('*.pdf'))


def test_commit_cancellation_preserves_files_and_closes_connection(postgres_url, monkeypatch):
    from backend.storage.transactions import commit_files, CommitInterrupted
    with closing(connect(postgres_url)) as conn:
        conn.begin_write()
        execute = conn.execute
        def interrupted(query, args=None):
            execute(query, args)
            raise KeyboardInterrupt()
        monkeypatch.setattr(conn, 'execute', interrupted)
        with pytest.raises(CommitInterrupted):
            commit_files(conn)
        assert conn.raw.closed


def test_extracted_nul_is_removed_without_changing_original(client, app, monkeypatch):
    from backend import extraction
    original = extraction._pdf_units
    def with_nul(page):
        units = original(page)
        return [extraction.Unit(u.text+'\x00',u.rect,u.block) for u in units]
    monkeypatch.setattr(extraction,'_pdf_units',with_nul)
    pdf = make_pdf(['Fictional extracted text with sufficient characters.'])
    response = upload(client,pdf).json()
    assert client.get(f"/api/versions/{response['version']['id']}/file").content == pdf
    with closing(connect(app.state.settings.database_url)) as conn:
        assert all('\x00' not in row[0] for row in conn.execute('SELECT text FROM chunks'))
