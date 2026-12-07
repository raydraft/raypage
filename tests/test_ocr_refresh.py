import hashlib
import json
import threading
import uuid

import pytest

from backend import extraction
from backend.db import connect, init_db
from backend.config import Settings
from conftest import make_pdf, upload
from test_upload_jobs import wait_for


def begin(client, vid, jid=None):
    return client.post(f'/api/versions/{vid}/ocr', json={'request_id': jid or str(uuid.uuid4())})


def finished(client):
    return wait_for(lambda: client.get('/api/upload-jobs').json(),
                    lambda jobs: bool(jobs) and jobs[0]['status'] in {'done', 'failed'})[0]


def fake_ocr(monkeypatch, text='unter Angabe Ihres Namens und der Mitgliedsnummer: 48261'):
    monkeypatch.setattr(extraction, '_image_coverage', lambda page: 1.0)
    monkeypatch.setattr(extraction, 'ocr_image', lambda png: [([[20, 20], [1000, 20], [1000, 55], [20, 55]], text, .99)])


def test_real_latin_model_preserves_german_spaces_umlauts_and_numbers(monkeypatch):
    import socket

    def deny_network(*args, **kwargs):
        raise AssertionError('Local OCR must not download models')

    monkeypatch.setattr(socket.socket, 'connect', deny_network)
    monkeypatch.setattr(extraction, '_ocr_engine', None)
    assert hashlib.sha256(extraction.OCR_MODEL_PATH.read_bytes()).hexdigest() == 'b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a'
    import pymupdf as fitz
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 80), 'unter Angabe Ihres Namens und der Mitgliedsnummer: 48261', fontsize=13)
    page.insert_text((50, 110), 'Grüße aus Köln. Äpfel, Öl und Überweisung.', fontsize=13)
    prep = extraction.prepare(doc.tobytes(), force_ocr=True)
    doc.close()
    text = ' '.join(u.text for u in prep.units[0])
    assert 'unter Angabe Ihres Namens und der Mitgliedsnummer: 48261' in text
    assert 'Grüße aus Köln' in text
    assert all(char in text for char in 'ÄÖÜ')
    assert prep.ocr_pages == 1


def test_real_ocr_returns_no_text_for_blank_page():
    import pymupdf as fitz
    with fitz.open() as doc:
        page = doc.new_page()
        assert extraction.ocr_image(page.get_pixmap().tobytes('png')) == []


def test_refresh_is_atomic_preserves_metadata_and_does_not_create_version(client, app, fake_rag, monkeypatch):
    original = upload(client, make_pdf(['Alter Text mit fehlenden Leerzeichen fuer einen fiktiven Brief.']), title='Eigener Titel').json()
    doc, vid = original['document'], original['version']['id']
    c = connect(app.state.settings.db_path)
    c.execute("UPDATE documents SET sender='Verein',designation='Mitgliedschaft',document_date='2026' WHERE id=?", (doc['id'],))
    before_doc = dict(c.execute('SELECT * FROM documents WHERE id=?', (doc['id'],)).fetchone())
    old_chunks = [tuple(r) for r in c.execute('SELECT * FROM chunks WHERE version_id=?', (vid,))]
    version = dict(c.execute('SELECT * FROM versions WHERE id=?', (vid,)).fetchone())
    from pathlib import Path
    original_bytes = Path(version['file_path']).read_bytes()
    entered, release = threading.Event(), threading.Event()
    fake_ocr(monkeypatch)
    def embed(texts):
        assert 'unter Angabe Ihres Namens' in texts[0]
        entered.set()
        assert release.wait(5)
        return [[1., 0.] for _ in texts]
    fake_rag._embed = embed
    jid = str(uuid.uuid4())
    try:
        response = begin(client, vid, jid)
        assert response.status_code == 202
        assert entered.wait(3)
        assert [tuple(r) for r in c.execute('SELECT * FROM chunks WHERE version_id=?', (vid,))] == old_chunks
        assert begin(client, vid, jid).json()['id'] == jid  # retry is idempotent
        assert begin(client, vid).status_code == 409  # no concurrent refresh of the same version
    finally:
        release.set()
    job = finished(client)
    assert job['status'] == 'done' and job['kind'] == 'ocr'
    assert not job['is_new_document']
    assert c.execute('SELECT COUNT(*) FROM versions').fetchone()[0] == 1
    assert dict(c.execute('SELECT * FROM documents WHERE id=?', (doc['id'],)).fetchone()) == before_doc
    assert Path(version['file_path']).read_bytes() == original_bytes
    chunks = c.execute('SELECT text,embedding,lines,embedding_space FROM chunks WHERE version_id=?', (vid,)).fetchall()
    assert chunks[0]['text'] == 'unter Angabe Ihres Namens und der Mitgliedsnummer: 48261'
    assert json.loads(chunks[0]['embedding']) == [1., 0.]
    from backend.inference import load_config
    assert chunks[0]['embedding_space'] == load_config().embedding_space
    assert json.loads(chunks[0]['lines'])[0]['text'] == chunks[0]['text']
    assert c.execute('SELECT archive_revision FROM workspaces WHERE id=?', (before_doc['workspace_id'],)).fetchone()[0] > 0
    assert c.execute('SELECT COUNT(*) FROM scan_imports').fetchone()[0] == 0
    c.close()


def test_refresh_failure_leaves_previous_text_and_embeddings_intact(client, app, monkeypatch):
    original = upload(client, make_pdf(['Vorher lesbarer Text fuer einen fiktiven Brief.'])).json()
    vid = original['version']['id']
    c = connect(app.state.settings.db_path)
    before = [tuple(r) for r in c.execute('SELECT * FROM chunks WHERE version_id=?', (vid,))]
    monkeypatch.setattr(extraction, 'prepare', lambda *args, **kwargs: extraction.Prepared(b'', 'application/pdf', 1, [[]]))
    assert begin(client, vid).status_code == 202
    assert finished(client)['status'] == 'failed'
    assert [tuple(r) for r in c.execute('SELECT * FROM chunks WHERE version_id=?', (vid,))] == before
    c.close()


def test_refresh_provider_failure_replaces_vectors_with_keyword_search(client, app, fake_rag, monkeypatch):
    vid = upload(client, make_pdf(['Vorher lesbarer Text fuer einen fiktiven Brief.'])).json()['version']['id']
    fake_ocr(monkeypatch)
    def fail(_):
        raise RuntimeError('private provider details')
    fake_rag._embed = fail
    begin(client, vid)
    job = finished(client)
    assert job['status'] == 'done' and 'Stichwort' in job['warning']
    assert 'private' not in job['warning']
    c = connect(app.state.settings.db_path)
    assert c.execute('SELECT index_status FROM versions WHERE id=?', (vid,)).fetchone()[0] == 'keyword_only'
    assert all(r[0] is None for r in c.execute('SELECT embedding FROM chunks WHERE version_id=?', (vid,)))
    c.close()


def test_refresh_is_scoped_and_revocation_before_commit_preserves_old_text(client, second_client, app, fake_rag, monkeypatch):
    vid = upload(client, make_pdf(['Vorher lesbarer Text fuer einen fiktiven Brief.'])).json()['version']['id']
    assert begin(second_client, vid).status_code == 404
    c = connect(app.state.settings.db_path)
    before = [tuple(r) for r in c.execute('SELECT * FROM chunks WHERE version_id=?', (vid,))]
    fake_ocr(monkeypatch)
    def revoke(texts):
        other = connect(app.state.settings.db_path)
        other.execute('DELETE FROM workspace_members')
        other.close()
        return [[1., 0.] for _ in texts]
    fake_rag._embed = revoke
    jid = begin(client, vid).json()['id']
    wait_for(lambda: c.execute('SELECT status FROM upload_jobs WHERE id=?', (jid,)).fetchone()[0], lambda s: s == 'failed')
    assert [tuple(r) for r in c.execute('SELECT * FROM chunks WHERE version_id=?', (vid,))] == before
    c.close()


def test_refresh_blocks_pending_capture_and_deleted_documents(client):
    result = upload(client, make_pdf(['Vorher lesbarer Text fuer einen fiktiven Brief.'])).json()
    vid = result['version']['id']
    assert client.post(f'/api/versions/{vid}/scan-import', json={'groups': [{'pages': [1]}], 'excluded_pages': []}).status_code == 200
    assert begin(client, vid).status_code == 409
    assert client.post('/api/documents/' + result['document']['id'] + '/trash').status_code == 200
    assert begin(client, vid).status_code == 404


def test_v4_migration_preserves_existing_jobs(tmp_path):
    settings = Settings(data_dir=tmp_path)
    init_db(settings)
    c = connect(settings.db_path)
    c.executescript("ALTER TABLE upload_jobs DROP COLUMN kind; PRAGMA user_version=4;")
    c.close()
    init_db(settings); init_db(settings)
    c = connect(settings.db_path)
    assert c.execute('PRAGMA user_version').fetchone()[0] == 8
    assert 'kind' in {r['name'] for r in c.execute('PRAGMA table_info(upload_jobs)')}
    c.close()
