import json

import pytest

from backend import inbox, upload_jobs
from backend.db import connect
from backend.ingest import IngestError
from conftest import make_pdf, upload

PDF = make_pdf(['Fiktiver Brief für einen Eingangsordnertest.'])


@pytest.fixture
def setup_inbox(app, client, tmp_path, monkeypatch):
    folder = (tmp_path / 'scanner').resolve()
    folder.mkdir()
    config = tmp_path / 'inboxes.json'
    config.write_text(json.dumps({'scanner': {'path': str(folder), 'label': 'Testscanner', 'owner_email': 'a@example.org'}}))
    monkeypatch.setenv('INBOX_CONFIG_FILE', str(config))
    workspace = client.get('/api/workspaces').json()[0]['id']
    base = f'/api/workspaces/{workspace}/inbox'
    assert client.put(base, json={'source_id': 'scanner'}).status_code == 200
    conn = connect(app.state.settings.database_url)
    yield folder, conn, inbox.Monitor(app.state.settings), base, workspace, config
    conn.close()


def count(conn, table):
    return conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]


def test_concurrent_account_disable_preserves_pause_notice(setup_inbox, second_client, monkeypatch):
    from backend.administration import set_operator, change_account
    _, conn, monitor, _, workspace, _ = setup_inbox
    uid = conn.execute("SELECT id FROM users WHERE email='a@example.org'").fetchone()[0]
    other = conn.execute("SELECT id FROM users WHERE email='b@example.org'").fetchone()[0]
    conn.begin_write()
    set_operator(conn, other, True)
    conn.commit()
    def scan(*args):
        conn.begin_write()
        change_account(conn, uid, True, actor_id=other)
        conn.commit()
        return None
    monkeypatch.setattr(monitor, 'scan', scan)
    monitor.tick(conn, 0)
    binding = conn.execute('SELECT enabled,notice FROM inbox_bindings WHERE workspace_id=?', (workspace,)).fetchone()
    assert binding['enabled'] == 0
    assert binding['notice'] == 'Der Eingangsordner wurde wegen einer Kontosperre pausiert.'


def test_stable_copy_and_restart_dedup_never_touch_sources(setup_inbox, app):
    folder, conn, monitor, _, _, _ = setup_inbox
    path = folder / 'brief.pdf'
    path.write_bytes(PDF)
    before = path.stat()
    monitor.tick(conn, 0)
    assert count(conn, 'upload_jobs') == 0
    monitor.tick(conn, 30)
    assert count(conn, 'upload_jobs') == 1
    assert count(conn, 'inbox_receipts') == 1
    job = conn.execute('SELECT * FROM upload_jobs').fetchone()
    assert (app.state.settings.data_dir / 'jobs' / (job['id'] + '.upload')).read_bytes() == PDF
    assert path.read_bytes() == PDF and path.stat().st_mtime_ns == before.st_mtime_ns
    path.rename(folder / 'renamed.pdf')
    monitor = inbox.Monitor(app.state.settings)
    monitor.tick(conn, 60); monitor.tick(conn, 90)
    assert count(conn, 'upload_jobs') == 1
    assert sorted(p.name for p in folder.iterdir()) == ['renamed.pdf']


def test_changed_file_waits_again_and_new_content_is_new_document(setup_inbox):
    folder, conn, monitor, _, _, _ = setup_inbox
    path = folder / 'brief.pdf'; path.write_bytes(PDF)
    monitor.tick(conn, 0)
    path.write_bytes(PDF + b'\n')
    monitor.tick(conn, 30)
    assert count(conn, 'upload_jobs') == 0
    monitor.tick(conn, 60)
    assert count(conn, 'upload_jobs') == 1
    path.write_bytes(make_pdf(['Anderer fiktiver Inhalt.']))
    monitor.tick(conn, 90); monitor.tick(conn, 120)
    assert count(conn, 'upload_jobs') == 2


def test_symlinks_subfolders_temporary_files_are_ignored(setup_inbox, tmp_path):
    folder, conn, monitor, _, _, _ = setup_inbox
    outside = tmp_path / 'private.pdf'; outside.write_bytes(PDF)
    (folder / 'link.pdf').symlink_to(outside)
    (folder / '.partial.pdf').write_bytes(PDF)
    (folder / 'brief.pdf.part').write_bytes(PDF)
    (folder / 'nested').mkdir(); (folder / 'nested' / 'brief.pdf').write_bytes(PDF)
    monitor.tick(conn, 0); monitor.tick(conn, 30)
    assert count(conn, 'upload_jobs') == 0


def test_bad_file_does_not_block_good_files(setup_inbox):
    folder, conn, monitor, base, _, _ = setup_inbox
    (folder / 'bad.pdf').write_bytes(b'Not a PDF')
    (folder / 'empty.pdf').touch()
    (folder / 'good.pdf').write_bytes(PDF)
    monitor.tick(conn, 0); monitor.tick(conn, 30)
    assert count(conn, 'upload_jobs') == 1
    assert conn.execute('SELECT error FROM inbox_bindings').fetchone()[0]


def test_scope_and_operator_grant(setup_inbox, client, second_client):
    _, conn, _, base, _, _ = setup_inbox
    assert second_client.get(base).status_code == 404
    assert second_client.put(base, json={'source_id':'scanner'}).status_code == 404
    other = second_client.get('/api/workspaces').json()[0]['id']
    other_base = f'/api/workspaces/{other}/inbox'
    assert second_client.get(other_base).json()['choices'] == []
    assert second_client.put(other_base, json={'source_id':'scanner'}).status_code == 404
    own_other = client.post('/api/workspaces', json={'name':'Other'}).json()['id']
    assert client.put(f'/api/workspaces/{own_other}/inbox', json={'source_id':'scanner'}).status_code == 409
    assert client.put(base, json={'source_id':'/etc'}).status_code == 404
    assert client.put(base, json={'source_id':'scanner','enabled':'false'}).status_code == 422


def test_pause_and_remove_do_not_delete_files_or_jobs(setup_inbox, client):
    folder, conn, monitor, base, _, _ = setup_inbox
    (folder / 'brief.pdf').write_bytes(PDF)
    monitor.tick(conn, 0)
    assert client.put(base, json={'source_id':'scanner','enabled':False}).status_code == 200
    monitor.tick(conn, 30)
    assert count(conn, 'upload_jobs') == 0
    client.put(base, json={'source_id':'scanner','enabled':True})
    monitor.tick(conn, 60); monitor.tick(conn, 90)
    assert count(conn, 'upload_jobs') == 1
    assert client.delete(base).status_code == 204
    assert count(conn, 'upload_jobs') == 1
    assert (folder / 'brief.pdf').read_bytes() == PDF


def test_authorization_rechecked_atomically_before_enqueue(setup_inbox, app, client):
    _, conn, _, base, _, _ = setup_inbox
    binding = conn.execute('SELECT * FROM inbox_bindings').fetchone()
    client.delete(base)
    with pytest.raises(IngestError):
        upload_jobs.enqueue(conn, app.state.settings, binding['workspace_id'], binding['user_id'], 'test-job', 'brief.pdf', PDF,
                            inbox=(binding,'fake-digest'))
    assert count(conn, 'upload_jobs') == 0 and count(conn, 'inbox_receipts') == 0
    assert not list((app.state.settings.data_dir / 'jobs').glob('*.upload'))


def test_existing_manual_upload_is_not_duplicated(setup_inbox, client):
    folder, conn, monitor, _, _, _ = setup_inbox
    assert upload(client, PDF).status_code == 200
    (folder / 'brief.pdf').write_bytes(PDF)
    monitor.tick(conn, 0); monitor.tick(conn, 30)
    assert count(conn, 'upload_jobs') == 0
    assert count(conn, 'inbox_receipts') == 1
    assert count(conn, 'documents') == 1


def test_deleted_archive_copy_is_not_reimported_and_source_survives(setup_inbox, app):
    folder, conn, monitor, _, _, _ = setup_inbox
    (folder / 'brief.pdf').write_bytes(PDF)
    monitor.tick(conn, 0); monitor.tick(conn, 30)
    worker = upload_jobs.Worker(app.state.settings)
    worker.process_next(conn)
    assert count(conn,'documents') == 1
    conn.execute('DELETE FROM documents')
    again = inbox.Monitor(app.state.settings)
    again.tick(conn, 60); again.tick(conn, 90)
    assert count(conn,'documents') == 0 and count(conn,'upload_jobs') == 1
    assert (folder / 'brief.pdf').read_bytes() == PDF


def test_changed_grant_or_missing_directory_cannot_import(setup_inbox):
    folder, conn, monitor, _, _, config = setup_inbox
    (folder / 'brief.pdf').write_bytes(PDF)
    monitor.tick(conn, 0)
    data = json.loads(config.read_text()); data['scanner']['owner_email'] = 'another@example.org'
    config.write_text(json.dumps(data))
    monitor.tick(conn, 30)
    assert count(conn,'upload_jobs') == 0
    assert conn.execute('SELECT error FROM inbox_bindings').fetchone()[0]
    config.write_text('{')
    monitor.tick(conn, 60)
    assert count(conn,'upload_jobs') == 0


def test_failed_processing_has_no_automatic_retry_loop(setup_inbox, app, monkeypatch):
    folder, conn, monitor, _, _, _ = setup_inbox
    (folder / 'brief.pdf').write_bytes(PDF)
    monitor.tick(conn, 0); monitor.tick(conn, 30)
    def fail(*args, **kwargs): raise IngestError(422,'Fiktiver Verarbeitungsfehler')
    monkeypatch.setattr(upload_jobs,'ingest',fail)
    upload_jobs.Worker(app.state.settings).process_next(conn)
    assert conn.execute('SELECT status FROM upload_jobs').fetchone()[0] == 'failed'
    again = inbox.Monitor(app.state.settings)
    again.tick(conn,60); again.tick(conn,90)
    assert count(conn,'upload_jobs') == 1
    assert (folder / 'brief.pdf').exists()


def test_failed_staging_rolls_back_receipt_and_can_retry(setup_inbox, monkeypatch):
    folder, conn, monitor, _, _, _ = setup_inbox
    (folder / 'brief.pdf').write_bytes(PDF)
    original = upload_jobs._write
    def fail(*args): raise OSError('synthetic disk failure')
    monkeypatch.setattr(upload_jobs, '_write', fail)
    monitor.tick(conn, 0); monitor.tick(conn, 30)
    assert count(conn,'inbox_receipts') == 0 and count(conn,'upload_jobs') == 0
    monkeypatch.setattr(upload_jobs, '_write', original)
    monitor.tick(conn, 60)
    assert count(conn,'inbox_receipts') == 1 and count(conn,'upload_jobs') == 1


def test_full_queue_defers_without_recording_or_losing_input(setup_inbox, app):
    folder, conn, monitor, _, _, _ = setup_inbox
    binding = conn.execute('SELECT * FROM inbox_bindings').fetchone()
    for number in range(30):
        upload_jobs.enqueue(conn, app.state.settings, binding['workspace_id'], binding['user_id'], f'fixture-{number}', 'manual.pdf', PDF)
    (folder / 'brief.pdf').write_bytes(PDF)
    monitor.tick(conn,0); monitor.tick(conn,30)
    assert count(conn,'inbox_receipts') == 0 and count(conn,'upload_jobs') == 30
    conn.execute("UPDATE upload_jobs SET status='failed' WHERE id='fixture-0'")
    monitor.tick(conn,60)
    assert count(conn,'inbox_receipts') == 1 and count(conn,'upload_jobs') == 31
    assert (folder / 'brief.pdf').read_bytes() == PDF


def test_missing_source_retains_existing_archive(setup_inbox, client):
    folder, conn, monitor, _, _, _ = setup_inbox
    assert upload(client, PDF).status_code == 200
    folder.rmdir()
    monitor.tick(conn,0)
    assert count(conn,'documents') == 1
    assert conn.execute('SELECT error FROM inbox_bindings').fetchone()[0]


def test_changed_operator_path_requires_explicit_reassignment(setup_inbox, tmp_path):
    _, conn, monitor, _, _, config = setup_inbox
    other = (tmp_path / 'other-source').resolve(); other.mkdir()
    (other / 'brief.pdf').write_bytes(PDF)
    data = json.loads(config.read_text()); data['scanner']['path'] = str(other)
    config.write_text(json.dumps(data))
    monitor.tick(conn,0); monitor.tick(conn,30)
    assert count(conn,'upload_jobs') == 0
    assert conn.execute('SELECT error FROM inbox_bindings').fetchone()[0]


def test_regranted_source_can_be_claimed_by_new_account(setup_inbox, second_client):
    _, conn, _, _, _, config = setup_inbox
    data=json.loads(config.read_text()); data['scanner']['owner_email']='b@example.org'
    config.write_text(json.dumps(data))
    other=second_client.get('/api/workspaces').json()[0]['id']
    base=f'/api/workspaces/{other}/inbox'
    assert second_client.get(base).json()['choices'][0]['id']=='scanner'
    assert second_client.put(base,json={'source_id':'scanner'}).status_code==200
    assert count(conn,'inbox_bindings')==1
    assert conn.execute('SELECT workspace_id FROM inbox_bindings').fetchone()[0]==other


def test_explicit_retry_reimports_unsaved_failure_only(setup_inbox, app, client, monkeypatch):
    folder,conn,monitor,base,_,_=setup_inbox
    (folder/'brief.pdf').write_bytes(PDF)
    monitor.tick(conn,0);monitor.tick(conn,30)
    original=upload_jobs.ingest
    def fail(*args,**kwargs): raise OSError('synthetic transient error')
    monkeypatch.setattr(upload_jobs,'ingest',fail)
    upload_jobs.Worker(app.state.settings).process_next(conn)
    row=client.get(base).json()['recent'][0]
    assert row['can_retry']
    assert client.post(base+'/retry',json={'sha256':row['sha256']}).status_code==200
    assert count(conn,'inbox_receipts')==0
    monitor.tick(conn,60)
    assert count(conn,'upload_jobs')==2
    monkeypatch.setattr(upload_jobs,'ingest',original)
    upload_jobs.Worker(app.state.settings).process_next(conn)
    assert count(conn,'documents')==1
    assert client.post(base+'/retry',json={'sha256':row['sha256']}).status_code==409


def test_inbox_quota_reserves_capacity_for_manual_upload(setup_inbox, app):
    folder,conn,monitor,_,_,_=setup_inbox
    binding=conn.execute('SELECT * FROM inbox_bindings').fetchone()
    for number in range(12):
        (folder/f'{number}.pdf').write_bytes(make_pdf([f'Fiktives Dokument {number}']))
    monitor.tick(conn,0);monitor.tick(conn,30)
    assert count(conn,'upload_jobs')==10
    state=conn.execute('SELECT * FROM inbox_bindings').fetchone()
    assert state['notice'] and state['error'] is None
    assert len(monitor.observed)==12
    upload_jobs.enqueue(conn,app.state.settings,binding['workspace_id'],binding['user_id'],'manual-slot','manual.pdf',PDF)
    assert count(conn,'upload_jobs')==11
    conn.execute("UPDATE upload_jobs SET status='failed'")
    monitor.tick(conn,60)
    assert count(conn,'inbox_receipts')==12


def test_read_errors_are_visible_and_cached_without_blocking_others(setup_inbox):
    folder,conn,monitor,base,_,_=setup_inbox
    (folder/'broken.pdf').write_bytes(b'Not a PDF')
    monitor.tick(conn,0);monitor.tick(conn,30)
    assert 'broken.pdf' in conn.execute('SELECT error FROM inbox_bindings').fetchone()[0]
    assert monitor.failures
    (folder/'broken.pdf').write_bytes(PDF)
    monitor.tick(conn,60);monitor.tick(conn,90)
    assert count(conn,'upload_jobs')==1
    assert not monitor.failures


def test_worker_cleans_orphan_staging_without_deleting_source(setup_inbox, app):
    import time
    folder,conn,_,_,_,_=setup_inbox
    source=folder/'brief.pdf';source.write_bytes(PDF)
    staging=app.state.settings.data_dir/'jobs';staging.mkdir(exist_ok=True)
    orphan=staging/'orphan.upload';orphan.write_bytes(PDF)
    # The fixture app already owns the worker lock; restart that worker to exercise recovery.
    worker=app.state.upload_worker;worker.stop();worker.start()
    deadline=time.monotonic()+3
    while orphan.exists() and time.monotonic()<deadline: time.sleep(.02)
    assert not orphan.exists()
    assert source.read_bytes()==PDF


@pytest.mark.parametrize('replacement', ['symlink', 'fifo'])
def test_entry_swap_between_stat_and_open_cannot_escape_or_block(setup_inbox, tmp_path, monkeypatch, replacement):
    import os
    folder,conn,monitor,_,_,_=setup_inbox
    path=folder/'brief.pdf';path.write_bytes(PDF)
    outside=tmp_path/'outside.pdf';outside.write_bytes(make_pdf(['Outside content']))
    monitor.tick(conn,0)
    original=os.open
    def swap(name, flags, *args, **kwargs):
        if name == 'brief.pdf' and kwargs.get('dir_fd') is not None:
            path.unlink()
            if replacement == 'symlink': path.symlink_to(outside)
            else: os.mkfifo(path)
        return original(name,flags,*args,**kwargs)
    monkeypatch.setattr(inbox.os,'open',swap)
    monitor.tick(conn,30)
    assert count(conn,'upload_jobs') == 0
    assert outside.read_bytes() != PDF


def test_archive_directory_cannot_be_used_as_source(setup_inbox, app, client):
    _,conn,monitor,base,_,config=setup_inbox
    data=json.loads(config.read_text());data['scanner']['path']=str(app.state.settings.data_dir)
    config.write_text(json.dumps(data))
    assert client.put(base,json={'source_id':'scanner'}).status_code==200
    monitor.tick(conn,0)
    assert 'Raypage-Archivs' in conn.execute('SELECT error FROM inbox_bindings').fetchone()[0]
    assert count(conn,'upload_jobs') == 0


def test_job_origin_and_review_status_follow_capture(setup_inbox, app, client):
    folder, conn, monitor, base, _, _ = setup_inbox
    (folder / 'brief.pdf').write_bytes(PDF)
    monitor.tick(conn, 0); monitor.tick(conn, 30)
    upload_jobs.Worker(app.state.settings).process_next(conn)
    job = client.get('/api/upload-jobs').json()[0]
    assert job['origin'] == 'inbox' and job['needs_review']
    event = conn.execute("SELECT actor_id,origin,document_id FROM admin_events WHERE action='document.created'").fetchone()
    assert tuple(event) == (conn.execute('SELECT user_id FROM upload_jobs WHERE id=?', (job['id'],)).fetchone()[0], 'inbox', job['result_document_id'])
    assert client.get(base).json()['recent'][0]['status'] == 'review'
    capture = client.post(f"/api/versions/{job['result_version_id']}/scan-import", json={
        'groups': [{'pages': [1]}], 'excluded_pages': [],
    }).json()
    assert client.get('/api/upload-jobs').json()[0]['needs_review']
    response = client.post(f"/api/scan-imports/{capture['id']}/items/{capture['items'][0]['id']}",
                           json={'designation': 'Fiktiver Brief'})
    assert response.status_code == 200
    assert client.get('/api/upload-jobs').json()[0]['needs_review'] is False
    assert client.get(base).json()['recent'][0]['status'] == 'done'
    client.post(f"/api/documents/{job['result_document_id']}/trash")
    assert client.get('/api/upload-jobs').json()[0]['needs_review'] is False
    assert client.get(base).json()['recent'][0]['status'] == 'unavailable'
    monitor.tick(conn, 60)
    assert count(conn, 'upload_jobs') == 1


def test_specific_rejection_reasons_survive_repeated_checks(setup_inbox, client):
    folder, conn, monitor, base, _, _ = setup_inbox
    (folder / 'empty.pdf').touch()
    (folder / 'broken.pdf').write_bytes(b'Not a PDF')
    monitor.tick(conn, 0); monitor.tick(conn, 30)
    error = client.get(base).json()['binding']['error']
    assert 'empty.pdf: Die Datei ist leer.' in error
    assert 'broken.pdf: Nur PDF-' in error
    monitor.tick(conn, 60)
    assert client.get(base).json()['binding']['error'] == error


def test_member_cannot_see_folder_status_or_owners_jobs(setup_inbox, client, second_client):
    folder, conn, monitor, base, workspace, _ = setup_inbox
    member = conn.execute("SELECT id FROM users WHERE email='b@example.org'").fetchone()[0]
    conn.execute("INSERT INTO workspace_members(workspace_id,user_id,role,created_at) VALUES(?,?,'member',?)",
                 (workspace, member, '2026-01-01T00:00:00+00:00'))
    (folder / 'brief.pdf').write_bytes(PDF)
    monitor.tick(conn, 0); monitor.tick(conn, 30)
    assert second_client.get(base).status_code == 403
    assert second_client.get('/api/upload-jobs', headers={'X-Workspace-ID': workspace}).json() == []
    assert client.get('/api/upload-jobs', headers={'X-Workspace-ID': workspace}).json()[0]['origin'] == 'inbox'
