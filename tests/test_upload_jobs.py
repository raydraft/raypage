import threading
import time
import uuid

import pytest

from backend import extraction, upload_jobs
from backend.config import Settings
from backend.db import connect, init_db
from backend.ingest import ingest
from conftest import make_pdf, upload


PDF = make_pdf(['Ein fiktiver Brief mit ausreichend Text fuer den Import-Test.'])


def queue(client, data=PDF, jid=None, **fields):
    return client.post('/api/upload-jobs', files={'file': ('brief.pdf', data, 'application/pdf')},
                       data={'request_id': jid or str(uuid.uuid4()), **fields})


def wait_for(get, predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = get()
        if predicate(value):
            return value
        time.sleep(.02)
    raise AssertionError(f'Job did not reach expected state: {value}')


def finished(client):
    return wait_for(lambda: client.get('/api/upload-jobs').json(),
                    lambda jobs: bool(jobs) and all(j['status'] in {'done', 'failed'} for j in jobs))


def test_upload_returns_before_processing_and_progress_survives_new_request(client, app, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original = extraction.prepare

    def slow(data, progress=None):
        progress('ocr', 1, 3)
        entered.set()
        assert release.wait(5)
        return original(data, progress)

    monkeypatch.setattr(extraction, 'prepare', slow)
    try:
        response = queue(client)
        assert response.status_code == 202
        assert entered.wait(3)
        jobs = client.get('/api/upload-jobs').json()
        assert len(jobs) == 1
        assert (jobs[0]['status'], jobs[0]['stage'], jobs[0]['page'], jobs[0]['total_pages']) == ('running', 'ocr', 1, 3)
        assert client.get('/api/documents').json() == []
        assert client.delete('/api/upload-jobs/' + jobs[0]['id']).status_code == 409
    finally:
        release.set()
    job = finished(client)[0]
    assert job['status'] == 'done' and job['available'] and job['is_new_document']
    assert len(client.get('/api/documents').json()) == 1
    assert not list((app.state.settings.data_dir / 'jobs').glob('*.upload'))
    assert client.delete('/api/upload-jobs/' + job['id']).status_code == 409
    assert client.get('/api/documents').json()[0]['capture_required']
    assert client.post('/api/documents/' + job['result_document_id'] + '/trash').status_code == 200
    assert client.delete('/api/upload-jobs/' + job['id']).status_code == 200
    assert client.get('/api/upload-jobs').json() == []
    assert len(client.get('/api/documents?trashed=true').json()) == 1


def test_repeated_upload_request_does_not_duplicate_document(client):
    jid = str(uuid.uuid4())
    assert queue(client, jid=jid).status_code == 202
    first = finished(client)[0]
    response = queue(client, jid=jid)
    assert response.status_code == 202
    assert response.json()['result_version_id'] == first['result_version_id']
    assert len(client.get('/api/documents').json()) == 1


def test_jobs_are_private_and_workspace_scoped(client, second_client, app):
    job = queue(client).json()
    finished(client)
    conn = connect(app.state.settings.db_path)
    record = conn.execute('SELECT * FROM upload_jobs WHERE id=?', (job['id'],)).fetchone()
    other = conn.execute("SELECT id FROM users WHERE email='b@example.org'").fetchone()[0]
    conn.execute("INSERT INTO workspace_members VALUES(?,?, 'member','now')", (record['workspace_id'], other))
    conn.close()
    headers = {'X-Workspace-ID': record['workspace_id']}
    assert second_client.get('/api/upload-jobs', headers=headers).json() == []
    assert second_client.delete('/api/upload-jobs/' + job['id'], headers=headers).status_code == 404
    response = second_client.post('/api/upload-jobs', headers=headers, files={'file': ('brief.pdf', PDF)}, data={'request_id': job['id']})
    assert response.status_code == 404
    new_ws = client.post('/api/workspaces', json={'name': 'Separat'}).json()['id']
    assert client.get('/api/upload-jobs', headers={'X-Workspace-ID': new_ws}).json() == []
    assert client.delete('/api/upload-jobs/' + job['id'], headers={'X-Workspace-ID': new_ws}).status_code == 404


@pytest.mark.parametrize('data', [b'', b'not a PDF', b'%PDF-' + b'x' * (25 * 1024 * 1024)])
def test_rejects_bad_upload_before_queuing(client, data):
    assert queue(client, data).status_code == 422
    assert client.get('/api/upload-jobs').json() == []


def test_broken_pdf_fails_and_next_job_continues(client, app):
    assert queue(client, b'%PDF-broken').status_code == 202
    assert queue(client).status_code == 202
    jobs = finished(client)
    assert {j['status'] for j in jobs} == {'failed', 'done'}
    assert len(client.get('/api/documents').json()) == 1
    assert not list((app.state.settings.data_dir / 'jobs').glob('*.upload'))


def test_new_version_and_duplicate_keep_existing_version(client):
    doc = upload(client, PDF).json()['document']
    different = make_pdf(['Eine korrigierte Fassung mit einem anderen Inhalt fuer den Test.'])
    assert queue(client, different, document_id=doc['id']).status_code == 202
    job = finished(client)[0]
    assert job['status'] == 'done' and not job['is_new_document']
    assert len(client.get(f"/api/documents/{doc['id']}/versions").json()) == 2
    queue(client, different, document_id=doc['id'])
    assert any(j['status'] == 'failed' for j in finished(client))
    assert len(client.get(f"/api/documents/{doc['id']}/versions").json()) == 2


def test_revocation_during_ocr_prevents_commit(client, app, monkeypatch):
    original = extraction.prepare
    def revoke(data, progress=None):
        result = original(data, progress)
        c = connect(app.state.settings.db_path)
        c.execute('DELETE FROM workspace_members')
        c.close()
        return result
    monkeypatch.setattr(extraction, 'prepare', revoke)
    job = queue(client).json()
    c = connect(app.state.settings.db_path)
    row = wait_for(lambda: c.execute('SELECT * FROM upload_jobs WHERE id=?', (job['id'],)).fetchone(),
                   lambda r: r['status'] == 'failed')
    assert row['result_document_id'] is None
    assert c.execute('SELECT COUNT(*) FROM documents').fetchone()[0] == 0
    assert client.get('/api/upload-jobs').status_code == 404
    c.close()


@pytest.mark.parametrize('saved', [False, True])
def test_worker_recovers_after_restart_without_duplicates(tmp_path, fake_rag, saved):
    settings = Settings(data_dir=tmp_path / 'recovery')
    init_db(settings)
    c = connect(settings.db_path)
    c.execute("INSERT INTO users VALUES('u','u@example.invalid','hash','now')")
    c.execute("INSERT INTO workspaces(id,name,created_at) VALUES('w','W','now')")
    c.execute("INSERT INTO workspace_members VALUES('w','u','owner','now')")
    jid = str(uuid.uuid4())
    upload_jobs.enqueue(c, settings, 'w', 'u', jid, 'brief.pdf', PDF)
    c.execute("UPDATE upload_jobs SET status='running' WHERE id=?", (jid,))
    if saved:
        ingest(c, settings, 'w', 'u', 'brief.pdf', PDF, job_id=jid)
        # A committed document must not require the staging file on recovery.
        (settings.data_dir / 'jobs' / (jid + '.upload')).unlink()
    worker = upload_jobs.Worker(settings)
    worker.start()
    try:
        job = wait_for(lambda: c.execute('SELECT * FROM upload_jobs WHERE id=?', (jid,)).fetchone(),
                       lambda r: r['status'] == 'done')
        assert job['result_document_id']
        assert c.execute('SELECT COUNT(*) FROM documents').fetchone()[0] == 1
        assert c.execute('SELECT COUNT(*) FROM versions').fetchone()[0] == 1
    finally:
        worker.stop()
        c.close()


def test_v3_migration_adds_jobs_without_changing_documents(tmp_path):
    settings = Settings(data_dir=tmp_path)
    init_db(settings)
    c = connect(settings.db_path)
    c.executescript('DROP TABLE upload_jobs; PRAGMA user_version=3;')
    c.close()
    init_db(settings); init_db(settings)
    c = connect(settings.db_path)
    assert c.execute('PRAGMA user_version').fetchone()[0] == 8
    assert c.execute('SELECT COUNT(*) FROM upload_jobs').fetchone()[0] == 0
    assert c.execute('PRAGMA foreign_key_check').fetchall() == []
    c.close()
