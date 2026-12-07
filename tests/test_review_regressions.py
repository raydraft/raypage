"""Regression scenarios from the full review; all documents are fictional."""
import json
import sqlite3
import sys
import threading
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import extraction, inbox, rag as real_rag
from backend.db import connect
from backend.ingest import IngestError
from backend.main import create_app
from conftest import make_pdf, upload, PASSWORD
from test_upload_jobs import queue, finished, wait_for
from test_inbox import setup_inbox


@pytest.mark.parametrize('new_version', [False, True])
def test_upload_during_answer_invalidates_snapshot(client, fake_rag, new_version):
    original = upload(client, make_pdf(['Fiktiver Vertrag erste Fassung.'])).json()
    def update(conn, workspace):
        response = upload(client, make_pdf(['Fiktiver Vertrag korrigierte Fassung.']),
                          **({'document_id': original['document']['id']} if new_version else {}))
        assert response.status_code == 200
    fake_rag.hook = update
    assert client.post('/api/chat', json={'question': 'Welche Fassung gilt?'}).status_code == 409
    assert client.get('/api/conversations').json() == []


def test_worker_recovers_transient_failure_and_health_reports_it(client, app, monkeypatch):
    worker = app.state.upload_worker
    original = worker.process_next
    failed, allow = threading.Event(), threading.Event()
    def transient(conn):
        if not failed.is_set():
            failed.set()
            raise sqlite3.OperationalError('synthetic failure')
        if not allow.is_set():
            raise sqlite3.OperationalError('synthetic failure')
        return original(conn)
    monkeypatch.setattr(worker, 'process_next', transient)
    worker.wake.set()
    assert failed.wait(3)
    wait_for(lambda: client.get('/api/health').status_code, lambda status: status == 503)
    assert worker.thread.is_alive()
    assert queue(client).status_code == 202
    allow.set()
    assert finished(client)[0]['status'] == 'done'
    assert client.get('/api/health').json()['worker_ready']


def test_staging_cleanup_failure_does_not_block_following_jobs(client, monkeypatch):
    from pathlib import Path
    original = Path.unlink
    def fail_staging(path, *args, **kwargs):
        if path.suffix == '.upload':
            raise PermissionError('synthetic cleanup failure')
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', fail_staging)
    assert queue(client).status_code == 202
    assert queue(client, make_pdf(['Zweiter fiktiver Brief.'])).status_code == 202
    assert all(job['status'] == 'done' for job in finished(client))
    assert client.get('/api/health').status_code == 200


def test_worker_replays_job_when_failure_status_could_not_be_written(client, app, monkeypatch):
    from backend import upload_jobs
    original_connect, original_ingest = upload_jobs.connect, upload_jobs.ingest
    faults = {'ingest': 0, 'status': 0}
    class Connection:
        def __init__(self, real): self.real = real
        def __getattr__(self, name): return getattr(self.real, name)
        def execute(self, sql, *args):
            if "SET status='failed'" in sql and faults['status'] == 0:
                faults['status'] += 1
                raise sqlite3.OperationalError('synthetic status write failure')
            return self.real.execute(sql, *args)
    def ingest(*args, **kwargs):
        if faults['ingest'] == 0:
            faults['ingest'] += 1
            raise RuntimeError('synthetic first attempt')
        return original_ingest(*args, **kwargs)
    worker = app.state.upload_worker
    worker.stop()
    monkeypatch.setattr(upload_jobs, 'connect', lambda path: Connection(original_connect(path)))
    monkeypatch.setattr(upload_jobs, 'ingest', ingest)
    worker.start()
    assert queue(client).status_code == 202
    assert finished(client)[0]['status'] == 'done'
    assert faults == {'ingest': 1, 'status': 1}
    assert len(client.get('/api/documents').json()) == 1


def test_shared_capture_is_scoped_and_purged_source_cannot_resume(client, second_client, app):
    original = upload(client, make_pdf(['Erster fiktiver Brief.', 'Zweiter fiktiver Brief.'])).json()
    vid, did = original['version']['id'], original['document']['id']
    c = connect(app.state.settings.db_path)
    wid = c.execute('SELECT workspace_id FROM documents WHERE id=?',(did,)).fetchone()[0]
    member = c.execute("SELECT id FROM users WHERE email='b@example.org'").fetchone()[0]
    c.execute("INSERT INTO workspace_members VALUES(?,?,'member','now')", (wid,member))
    headers = {'X-Workspace-ID':wid}
    capture = client.post('/api/versions/'+vid+'/scan-import', json={'groups':[{'pages':[1]},{'pages':[2]}],'excluded_pages':[]}).json()
    assert second_client.post(f"/api/scan-imports/{capture['id']}/items/{capture['items'][0]['id']}",
                              headers=headers,json={'designation':'Erster Brief'}).status_code == 200
    assert client.post('/api/documents/'+did+'/trash').status_code == 200
    assert client.request('DELETE','/api/documents/'+did+'/permanent',json={'confirm_title':original['document']['title']}).status_code == 200
    assert second_client.post(f"/api/scan-imports/{capture['id']}/items/{capture['items'][1]['id']}",
                              headers=headers,json={'designation':'Zweiter Brief'}).status_code == 404
    assert len(client.get('/api/documents').json()) == 1
    c.close()


def test_unreviewed_jobs_survive_old_dismissals_and_history_limit(client, app):
    queue(client)
    job = finished(client)[0]
    c = connect(app.state.settings.db_path)
    row = c.execute('SELECT * FROM upload_jobs WHERE id=?', (job['id'],)).fetchone()
    c.execute("UPDATE upload_jobs SET dismissed_at='old' WHERE id=?", (job['id'],))
    for _ in range(110):
        c.execute("INSERT INTO upload_jobs(id,workspace_id,user_id,filename,status,stage,created_at,updated_at) "
                  "VALUES(?,?,?,'fixture','failed','failed','9999','9999')",
                  (str(uuid.uuid4()), row['workspace_id'], row['user_id']))
    assert any(j['id'] == job['id'] and j['needs_review'] for j in client.get('/api/upload-jobs').json())
    assert client.delete('/api/upload-jobs/' + job['id']).status_code == 409
    assert client.get('/api/documents').json()[0]['capture_required']
    c.close()


def test_new_version_retires_old_review_job(client):
    queue(client)
    job = finished(client)[0]
    assert job['needs_review']
    response = upload(client, make_pdf(['Korrigierte fiktive Fassung.']), document_id=job['result_document_id'])
    assert response.status_code == 200
    assert client.get('/api/upload-jobs').json()[0]['needs_review'] is False
    assert client.get('/api/documents').json()[0]['capture_required'] is False
    assert client.delete('/api/upload-jobs/' + job['id']).status_code == 200


@pytest.mark.parametrize('change_source', [False, True])
def test_suggestion_only_invalidated_by_own_source_change(client, app, monkeypatch, change_source):
    from backend import title_suggestions
    original = upload(client, make_pdf(['Fiktiver Verein Mitgliedschaft 2026.'])).json()
    vid = original['version']['id']
    def generate(text):
        if change_source:
            c = connect(app.state.settings.db_path)
            c.execute("UPDATE chunks SET text='Geänderter fiktiver Text' WHERE version_id=?", (vid,))
            c.close()
        else:
            assert upload(client, make_pdf(['Ein unabhängiger fiktiver Brief.'])).status_code == 200
        return {'designation': 'Mitgliedschaft'}
    monkeypatch.setattr(title_suggestions, 'generate_fields', generate)
    response = client.post('/api/versions/' + vid + '/title-suggestion', json={'pages':[1]})
    assert response.status_code == (409 if change_source else 200)
    if not change_source:
        assert response.json()['fields']['designation'] == 'Mitgliedschaft'


def test_ocr_job_preserves_native_text_with_wrong_fake_ocr(client, app, fake_rag, monkeypatch):
    original = upload(client, make_pdf(['Fiktive Rechnung 123,45 Euro.'])).json()
    vid = original['version']['id']
    monkeypatch.setattr(extraction, '_ocr_units', lambda page: [extraction.Unit('Falscher Betrag 12845 Euro.', (.1,.1,.8,.2), 0)])
    fake_rag._embed = lambda texts: [[1.0, 0.0] for _ in texts]
    assert client.post('/api/versions/' + vid + '/ocr', json={'request_id':str(uuid.uuid4())}).status_code == 202
    assert finished(client)[0]['status'] == 'done'
    c = connect(app.state.settings.db_path)
    text = ' '.join(r[0] for r in c.execute('SELECT text FROM chunks WHERE version_id=?', (vid,)))
    assert '123,45' in text and '12845' not in text
    c.close()


def test_v8_migration_scrubs_deleted_jobs_but_preserves_live_ones(client, app):
    from backend.db import migrate
    document = upload(client, make_pdf(['Fiktives erhaltenes Dokument.'])).json()
    c = connect(app.state.settings.db_path)
    row = c.execute('SELECT * FROM documents WHERE id=?', (document['document']['id'],)).fetchone()
    for jid, saved, target, result in [('saved-deleted','now',None,None), ('failed-deleted',None,'deleted-id',None),
                                       ('live',None,row['id'],None)]:
        c.execute("INSERT INTO upload_jobs(id,workspace_id,user_id,filename,title,note,status,target_document_id,result_document_id,saved_at,created_at,updated_at) "
                  "VALUES(?,?,?,'Originalname','Titel','Notiz','failed',?,?,?,'now','now')",
                  (jid,row['workspace_id'],row['user_id'],target,result,saved))
        c.execute("INSERT INTO inbox_receipts(workspace_id,sha256,filename,created_at,job_id) VALUES(?,?,'Originalname','now',?)",
                  (row['workspace_id'],jid,jid))
    c.execute('PRAGMA user_version=7')
    migrate(c); migrate(c)
    for jid in ['saved-deleted','failed-deleted']:
        assert tuple(c.execute('SELECT filename,title,note FROM upload_jobs WHERE id=?',(jid,)).fetchone()) == ('Gelöschtes Dokument',None,None)
        assert c.execute('SELECT filename FROM inbox_receipts WHERE job_id=?',(jid,)).fetchone()[0] == 'Gelöschtes Dokument'
    assert c.execute("SELECT filename FROM upload_jobs WHERE id='live'").fetchone()[0] == 'Originalname'
    c.close()


def test_refresh_preserves_native_text_and_renews_scanned_text_layer(monkeypatch):
    import pymupdf as fitz
    native = make_pdf(['Fiktive Rechnung 123,45 Euro.'])
    monkeypatch.setattr(extraction, '_ocr_units', lambda page: [extraction.Unit('Neue Scanerkennung', (.1,.1,.8,.2), 0)])
    prepared = extraction.prepare(native, refresh_scans=True)
    assert '123,45' in ' '.join(u.text for u in prepared.units[0])
    assert prepared.ocr_pages == 0
    with fitz.open(stream=native, filetype='pdf') as source, fitz.open() as scan:
        page = scan.new_page()
        page.insert_image(page.rect, stream=source[0].get_pixmap().tobytes('png'))
        page.insert_text((40, 100), 'Alte falsche OCR ' * 15, fontsize=5)
        prepared = extraction.prepare(scan.tobytes(), refresh_scans=True)
    assert prepared.ocr_pages == 1
    assert prepared.units[0][0].text == 'Neue Scanerkennung'


@pytest.mark.parametrize('error', [IngestError(404, 'Kein Zugriff mehr.'), sqlite3.OperationalError('synthetic lock')])
def test_progress_failure_preserves_cause(error):
    def fail(*args):
        raise error
    with pytest.raises(type(error)) as got:
        extraction.prepare(make_pdf(['Fiktiver lesbarer Text.']), progress=fail)
    assert got.value is error


def test_split_status_and_purge_scrub_metadata_keep_dedup(setup_inbox, client, app):
    folder, c, monitor, base, wid, _ = setup_inbox
    (folder / 'Fiktiver Stapel.pdf').write_bytes(make_pdf(['Fiktiver Brief eins.', 'Fiktiver Brief zwei.']))
    monitor.tick(c, 0); monitor.tick(c, 30)
    # Wake the real queue after the deterministic stability observations.
    app.state.upload_worker.wake.set()
    job = finished(client)[0]
    capture = client.post(f"/api/versions/{job['result_version_id']}/scan-import", json={
        'groups': [{'pages': [1]}, {'pages': [2]}], 'excluded_pages': [],
    }).json()
    for item in capture['items']:
        assert client.post(f"/api/scan-imports/{capture['id']}/items/{item['id']}",
                           json={'designation': 'Fiktiver Brief'}).status_code == 200
    assert client.get(base).json()['recent'][0]['status'] == 'split'
    assert client.get('/api/upload-jobs').json()[0]['split_complete']
    original = client.get('/api/documents?trashed=true').json()[0]
    assert client.request('DELETE', f"/api/documents/{original['id']}/permanent",
                          json={'confirm_title': original['title']}).status_code == 200
    assert c.execute('SELECT filename FROM inbox_receipts').fetchone()[0] == 'Gelöschtes Dokument'
    stored = c.execute('SELECT filename,title,note FROM upload_jobs WHERE id=?', (job['id'],)).fetchone()
    assert tuple(stored) == ('Gelöschtes Dokument', None, None)
    monitor.tick(c, 60)
    assert c.execute('SELECT COUNT(*) FROM upload_jobs').fetchone()[0] == 1


def test_restart_cache_avoids_reading_known_files_but_detects_change(setup_inbox, monkeypatch):
    folder, c, monitor, _, _, _ = setup_inbox
    path = folder / 'brief.pdf'; path.write_bytes(make_pdf(['Fiktiver Brief.']))
    monitor.tick(c, 0); monitor.tick(c, 30)
    restarted = inbox.Monitor(monitor.settings)
    original_open = inbox.os.open
    def guard(name, *args, **kwargs):
        assert name != 'brief.pdf', 'Unchanged receipted content must not be read again'
        return original_open(name, *args, **kwargs)
    with monkeypatch.context() as mp:
        mp.setattr(inbox.os, 'open', guard)
        restarted.tick(c, 60); restarted.tick(c, 90)
    path.write_bytes(make_pdf(['Fiktiver Brief mit neuem Inhalt.']))
    restarted.tick(c, 120); restarted.tick(c, 150)
    assert c.execute('SELECT COUNT(*) FROM inbox_receipts').fetchone()[0] == 2


def test_real_worker_detects_inbox_and_processes_without_manual_tick(setup_inbox, app, client, monkeypatch):
    folder, c, _, _, _, _ = setup_inbox
    monkeypatch.setattr(inbox, 'INTERVAL', .02)
    app.state.upload_worker.inbox.next_check = 0
    path = folder / 'worker.pdf'
    content = make_pdf(['Fiktiver Eingang im echten Hintergrundablauf.'])
    path.write_bytes(content)
    app.state.upload_worker.wake.set()
    jobs = finished(client)
    assert jobs[0]['origin'] == 'inbox' and jobs[0]['needs_review']
    assert path.read_bytes() == content


@pytest.mark.parametrize('unit', [{}, [], None])
def test_malformed_calculation_units_do_not_crash(unit):
    assert real_rag._calculations([{'operation': 'sum', 'unit': unit}], [], [], set()) == (set(), [])


def test_chunked_body_limit_without_content_length(client):
    response = client.post('/api/chat', content=iter([b'{' + b' ' * 600000, b' ' * 600000 + b'}']),
                           headers={'Content-Type': 'application/json'})
    assert response.status_code == 413


def test_multipart_concurrency_limit_releases_slots(tmp_path):
    import asyncio
    from backend.security import GuardMiddleware
    from backend.config import Settings
    async def scenario():
        release = asyncio.Event()
        async def app(scope, receive, send):
            await release.wait()
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b''})
        guard = GuardMiddleware(app, Settings(tmp_path))
        async def request():
            statuses = []
            async def receive(): return {'type':'http.request','body':b'','more_body':False}
            async def send(message):
                if message['type'] == 'http.response.start': statuses.append(message['status'])
            await guard({'type':'http','method':'POST','path':'/api/upload-jobs','scheme':'http',
                         'headers':[(b'host',b'localhost')]}, receive, send)
            return statuses[0]
        active = [asyncio.create_task(request()) for _ in range(4)]
        await asyncio.sleep(0)
        assert await request() == 429
        release.set()
        assert await asyncio.gather(*active) == [200] * 4
        assert await request() == 200
    asyncio.run(scenario())


def test_dev_origin_requires_explicit_opt_in(tmp_path, fake_rag, monkeypatch):
    monkeypatch.setenv('RAYPAGE_DEV', 'true')
    with TestClient(create_app(tmp_path / 'dev'), base_url='http://localhost') as client:
        assert client.post('/api/auth/logout', headers={'Origin': 'http://localhost:5173'}).status_code == 200


@pytest.mark.parametrize('trusted', [False, True])
def test_forwarded_client_addresses_only_from_explicit_proxy(tmp_path, fake_rag, monkeypatch, trusted):
    monkeypatch.setenv('TRUSTED_PROXIES', '192.0.2.1/32' if trusted else '')
    app = create_app(tmp_path / 'proxy')
    with TestClient(app, base_url='http://localhost', client=('192.0.2.1', 1234)) as client:
        for i in range(5):
            assert client.post('/api/auth/login', headers={'X-Forwarded-For': '198.51.100.1'},
                               json={'email': f'bad{i}@example.test', 'password': PASSWORD}).status_code == 401
        response = client.post('/api/auth/login', headers={'X-Forwarded-For': '198.51.100.2'},
                               json={'email': 'new@example.test', 'password': PASSWORD})
        assert response.status_code == (401 if trusted else 429)


def test_forged_left_proxy_chain_cannot_bypass_ip_limit(tmp_path, fake_rag, monkeypatch):
    monkeypatch.setenv('TRUSTED_PROXIES', '192.0.2.1/32')
    with TestClient(create_app(tmp_path / 'chain'), base_url='http://localhost', client=('192.0.2.1',1234)) as client:
        for i in range(6):
            response = client.post('/api/auth/login', headers={'X-Forwarded-For': f'203.0.113.{i+1}, 198.51.100.5'},
                                   json={'email':f'bad{i}@example.test','password':PASSWORD})
            assert response.status_code == (401 if i < 5 else 429)


@pytest.mark.parametrize('network', ['0.0.0.0/0','::/0','*'])
def test_proxy_configuration_rejects_trust_all(network, tmp_path, monkeypatch):
    from backend.config import load_settings
    monkeypatch.setenv('TRUSTED_PROXIES', network)
    with pytest.raises(ValueError):
        load_settings(tmp_path)


def test_real_rag_pipeline_with_simulated_http_provider(client, monkeypatch):
    monkeypatch.setitem(sys.modules, 'backend.rag', real_rag)
    monkeypatch.setenv('AI_PROVIDER', 'openai')
    monkeypatch.setenv('AI_BASE_URL', 'http://127.0.0.1:9/v1')
    monkeypatch.setenv('AI_CHAT_MODEL', 'fictional-chat')
    monkeypatch.setenv('AI_EMBEDDING_MODEL', 'fictional-embedding')
    monkeypatch.delenv('AI_EMBEDDING_BASE_URL', raising=False)
    calls = []
    def provider(url, **kwargs):
        calls.append(url)
        body = kwargs['json']
        if url.endswith('/embeddings'):
            result = {'data': [{'index': i, 'embedding': [1.0, 0.0]} for i in range(len(body['input']))]}
        else:
            result = {'choices': [{'message': {'content': json.dumps({'paragraphs': [{
                'text': 'Die Stromkosten betragen 100 Euro.',
                'sources': [{'id': 1, 'quote': 'Stromkosten betragen 100 Euro.'}],
            }]})}}]}
        return httpx.Response(200, json=result, request=httpx.Request('POST', url))
    monkeypatch.setattr(httpx, 'post', provider)
    document = upload(client, make_pdf(['Die Stromkosten betragen 100 Euro.'])).json()
    response = client.post('/api/chat', json={'question': 'Wie hoch sind die Stromkosten?'})
    assert response.status_code == 200
    result = response.json()
    assert result['citations'][0]['document_id'] == document['document']['id']
    assert '100 Euro' in result['answer']
    messages = client.get(f"/api/conversations/{result['conversation_id']}/messages").json()
    assert messages[-1]['citations'][0]['quote'] == 'Stromkosten betragen 100 Euro.'
    assert any(url.endswith('/embeddings') for url in calls) and any(url.endswith('/chat/completions') for url in calls)
