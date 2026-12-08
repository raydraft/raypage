from contextlib import closing
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from backend.administration import AdministrationError, change_account, set_operator
from backend.db import connect
from backend.security import COOKIE_NAME, new_id, now_iso, token_hash
from conftest import PASSWORD, make_pdf


def account(client, email='b@example.org'):
    return next(row for row in client.get('/api/admin/accounts').json()['items'] if row['email'] == email)


def state(client, uid, disabled=True, **extra):
    return client.post(f'/api/admin/accounts/{uid}/state', json={
        'disabled': disabled, 'confirmed': True, 'current_password': PASSWORD, **extra})


def test_operator_scope_confirmation_and_self_protection(client, second_client):
    assert client.get('/api/admin/status').json() == {'is_operator': True, 'operator_setup_required': False}
    assert second_client.get('/api/admin/status').json() == {'is_operator': False, 'operator_setup_required': False}
    target = account(client)
    assert second_client.get('/api/admin/accounts').status_code == 403
    assert second_client.get('/api/admin/events').status_code == 403
    assert state(second_client, target['id']).status_code == 403
    assert state(client, target['id'], confirmed=False).status_code == 422
    assert state(client, target['id'], current_password='incorrect').status_code == 403
    assert state(client, account(client, 'a@example.org')['id']).status_code == 409
    workspace = second_client.get('/api/workspaces').json()[0]['id']
    assert client.get('/api/documents', headers={'X-Workspace-ID': workspace}).status_code == 404
    assert client.get(f'/api/workspaces/{workspace}/events').status_code == 404
    assert account(client)['disabled_at'] is None


def test_disable_revokes_sessions_resets_invites_and_unblock_requires_login(app, client, second_client):
    target = account(client)
    cookie = second_client.cookies.get(COOKIE_NAME)
    workspace = client.get('/api/workspaces').json()[0]['id']
    invite = client.post(f'/api/workspaces/{workspace}/invites', json={'email': target['email']}).json()
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute('INSERT INTO password_resets(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)',
                     (token_hash('fictional-reset-token-that-is-long-enough'), target['id'], now_iso(), '2099-01-01T00:00:00+00:00'))
    assert state(client, target['id']).json()['changed'] is True
    assert state(client, target['id']).json()['changed'] is False
    assert second_client.get('/api/documents').status_code == 401
    assert second_client.post('/api/auth/login', json={'email': target['email'], 'password': PASSWORD}).status_code == 401
    assert second_client.post('/api/auth/password-reset/complete', json={'token': 'fictional-reset-token-that-is-long-enough', 'new_password': PASSWORD}).status_code == 400
    assert second_client.post('/api/invites/accept', json={'token': invite['token'], 'password': PASSWORD}).status_code == 404
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM sessions WHERE user_id=?', (target['id'],)).fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM password_resets WHERE user_id=?', (target['id'],)).fetchone()[0] == 0
    assert state(client, target['id'], False).status_code == 200
    second_client.cookies.set(COOKIE_NAME, cookie)
    assert second_client.get('/api/documents').status_code == 401
    assert second_client.post('/api/auth/login', json={'email': target['email'], 'password': PASSWORD}).status_code == 200
    actions = [e['action'] for e in client.get('/api/admin/events').json()['items']]
    assert actions.count('account.disabled') == actions.count('account.enabled') == 1


def test_audit_failure_rolls_back_disable(app, client, second_client, monkeypatch):
    import backend.administration as administration
    target = account(client)
    def fail(*args, **kwargs):
        raise RuntimeError('fictional audit failure')
    monkeypatch.setattr(administration, 'record', fail)
    with pytest.raises(RuntimeError, match='fictional audit failure'):
        state(client, target['id'])
    assert account(client)['disabled_at'] is None
    assert second_client.get('/api/documents').status_code == 200


def test_workspace_audit_is_owner_scoped(client, second_client):
    workspace = client.post('/api/workspaces', json={'name': 'Shared'}).json()['id']
    url = f'/api/workspaces/{workspace}'
    invitation = client.post(url + '/invites', json={'email': 'b@example.org'}).json()
    member = second_client.post('/api/invites/accept', json={'token': invitation['token']}).json()['user']['id']
    assert second_client.get(url + '/events').status_code == 403
    assert client.delete(url + '/members/' + member).status_code == 200
    items = client.get(url + '/events').json()['items']
    assert [r['action'] for r in items] == ['member.removed', 'invitation.accepted', 'invitation.created']
    assert all(r['workspace_id'] == workspace for r in items)
    assert invitation['token'] not in json.dumps(items)
    assert PASSWORD not in json.dumps(items)


@pytest.mark.parametrize('operation', ['chat', 'upload', 'image'])
def test_disable_during_work_prevents_publication(app, client, second_client, fake_rag, monkeypatch, operation):
    from backend import extraction
    target = account(client)
    def disable():
        assert state(client, target['id']).status_code == 200
    pdf = make_pdf(['Fiktiver Beleg mit ausreichend Text zur vertraulichen Verarbeitung.'])
    before = set(app.state.settings.uploads_dir.iterdir())
    if operation == 'chat':
        fake_rag.hook = lambda *args: disable()
        response = second_client.post('/api/chat', json={'question': 'Vertrauliche Frage?'})
    elif operation == 'upload':
        original = extraction.prepare
        def prepare(*args, **kwargs):
            result = original(*args, **kwargs)
            disable()
            return result
        monkeypatch.setattr(extraction, 'prepare', prepare)
        response = second_client.post('/api/documents', files={'file': ('fictional.pdf', pdf)})
    else:
        doc = second_client.post('/api/documents', files={'file': ('fictional.pdf', pdf)}).json()
        original = extraction.render_page_png
        def render(*args, **kwargs):
            result = original(*args, **kwargs)
            disable()
            return result
        monkeypatch.setattr(extraction, 'render_page_png', render)
        response = second_client.get(f"/api/versions/{doc['version']['id']}/pages/1/image")
    assert response.status_code == 401
    assert 'Antwort [1]' not in response.text
    if operation != 'image':
        assert set(app.state.settings.uploads_dir.iterdir()) == before
        with closing(connect(app.state.settings.database_url)) as conn:
            assert conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0] == 0
            assert conn.execute('SELECT COUNT(*) FROM documents').fetchone()[0] == 0


def test_removed_then_readded_membership_does_not_revive_request(app, client, second_client, fake_rag):
    workspace = client.get('/api/workspaces').json()[0]['id']
    uid = account(client)['id']
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute("INSERT INTO workspace_members(workspace_id,user_id,role,created_at) VALUES(?,?,'member',?)", (workspace, uid, now_iso()))
    def revoke(*args):
        assert client.delete(f'/api/workspaces/{workspace}/members/{uid}').status_code == 200
        invitation = client.post(f'/api/workspaces/{workspace}/invites', json={'email': 'b@example.org'}).json()
        assert second_client.post('/api/invites/accept', json={'token': invitation['token']}).status_code == 200
    fake_rag.hook = revoke
    response = second_client.post('/api/chat', headers={'X-Workspace-ID': workspace}, json={'question': 'Frage?'})
    assert response.status_code == 404
    assert 'Antwort [1]' not in response.text


def test_cancelled_worker_does_not_resume_after_unblock(app, client, second_client, monkeypatch):
    from backend import extraction
    from test_upload_jobs import queue, wait_for
    import threading
    entered, release = threading.Event(), threading.Event()
    original = extraction.prepare
    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)
    monkeypatch.setattr(extraction, 'prepare', slow)
    uid = account(client)['id']
    try:
        job = queue(second_client).json()
        assert entered.wait(3)
        queued = queue(second_client).json()
        assert state(client, uid).status_code == 200
        assert not (app.state.settings.data_dir / 'jobs' / (queued['id'] + '.upload')).exists()
        assert state(client, uid, False).status_code == 200
    finally:
        release.set()
    with closing(connect(app.state.settings.database_url)) as conn:
        wait_for(lambda: (app.state.settings.data_dir / 'jobs' / (job['id'] + '.upload')).exists(), lambda exists: not exists)
        for jid in (job['id'], queued['id']):
            assert conn.execute('SELECT status FROM upload_jobs WHERE id=?', (jid,)).fetchone()[0] == 'failed'
        assert conn.execute('SELECT COUNT(*) FROM documents').fetchone()[0] == 0


@pytest.mark.parametrize('version', [1, 2])
def test_upgrade_does_not_promote_existing_accounts(app, client, version):
    from backend.storage.postgres import initialize
    with closing(connect(app.state.settings.database_url)) as conn:
        binding = conn.execute('SELECT archive_id FROM raypage_schema').fetchone()[0]
        conn.execute('DROP TABLE account_controls, admin_events')
        if version == 1:
            conn.execute('DROP TABLE password_resets')
        conn.execute('UPDATE raypage_schema SET version=?', (version,))
        initialize(conn)
        initialize(conn)
        assert conn.execute('SELECT version,archive_id FROM raypage_schema').fetchone() == (4, binding)
        assert conn.execute('SELECT COUNT(*) FROM account_controls').fetchone()[0] == 0
    assert client.get('/api/admin/status').json() == {'is_operator': False, 'operator_setup_required': True}
    assert client.get('/api/admin/accounts').status_code == 403


def test_host_grant_revokes_sessions_and_protects_last_operator(app, client, second_client):
    from scripts.manage_accounts import manage
    with pytest.raises(ValueError, match='running'):
        manage(app.state.settings.data_dir, app.state.settings.database_url, 'grant-operator', 'b@example.org')
    uid = account(client)['id']
    owner = account(client, 'a@example.org')['id']
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.begin_write()
        with pytest.raises(AdministrationError, match='letzten'):
            set_operator(conn, owner, False)
        with pytest.raises(AdministrationError, match='letzte'):
            change_account(conn, owner, True)
        conn.rollback()
        conn.begin_write()
        set_operator(conn, uid, True)
        conn.commit()
    assert second_client.get('/api/admin/accounts').status_code == 401
    assert second_client.post('/api/auth/login', json={'email': 'b@example.org', 'password': PASSWORD}).status_code == 200
    assert second_client.get('/api/admin/accounts').status_code == 200


@pytest.mark.parametrize('version', [2, 3, 4])
def test_backup_restore_administration_and_old_schema(app, tmp_path, version):
    from scripts.backup import create_backup, restore_backup
    from scripts.manage_accounts import manage
    from scripts.test_database import isolated_database
    settings = app.state.settings
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
    assert manage(settings.data_dir, settings.database_url, 'list')[0]['is_operator']
    source = tmp_path / 'current.zip'
    create_backup(settings.data_dir, source, settings.database_url)
    if version < 4:
        previous = tmp_path / 'previous.zip'
        with zipfile.ZipFile(source) as src, zipfile.ZipFile(previous, 'w') as dst:
            metadata = json.loads(src.read('backup.json'))
            metadata['database']['schema_version'] = version
            removed = set()
            replacement = {}
            if version == 2:
                for table in ('account_controls', 'admin_events'):
                    removed.add(f'db/tables/{table}.csv')
                    del metadata['database']['tables'][table]
                    del metadata['sha256'][f'db/tables/{table}.csv']
            else:
                import csv, hashlib, io
                name = 'db/tables/admin_events.csv'
                fields = metadata['database']['tables']['admin_events']['columns']
                assert fields[-2:] == ['invitation_id', 'invitation_email']
                metadata['database']['tables']['admin_events']['columns'] = fields[:-2]
                output = io.StringIO(newline='')
                csv.writer(output, lineterminator='\n').writerows(row[:-2] for row in csv.reader(io.StringIO(src.read(name).decode())))
                replacement[name] = output.getvalue().encode()
                metadata['sha256'][name] = hashlib.sha256(replacement[name]).hexdigest()
            for name in src.namelist():
                if name not in removed | {'backup.json'}:
                    dst.writestr(name, replacement.get(name, src.read(name)))
            dst.writestr('backup.json', json.dumps(metadata))
        source = previous
    with isolated_database() as url:
        restored = tmp_path / 'restored'
        restore_backup(source, restored, url)
        with closing(connect(url)) as conn:
            assert conn.execute('SELECT COUNT(*) FROM account_controls WHERE is_operator').fetchone()[0] == (1 if version >= 3 else 0)
            assert conn.execute('SELECT COUNT(*) FROM admin_events').fetchone()[0] == (1 if version >= 3 else 0)
        assert manage(restored, url, 'grant-operator', 'a@example.org')['ok']


def test_login_rechecks_disable_after_password_verification(app, client, second_client, monkeypatch):
    import backend.api.auth as auth
    uid = account(client)['id']
    original = auth.verify_password
    def verify(*args):
        result = original(*args)
        with closing(connect(app.state.settings.database_url)) as conn:
            conn.begin_write()
            change_account(conn, uid, True)
            conn.commit()
        return result
    monkeypatch.setattr(auth, 'verify_password', verify)
    assert second_client.post('/api/auth/login', json={'email': 'b@example.org', 'password': PASSWORD}).status_code == 401
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM sessions WHERE user_id=?', (uid,)).fetchone()[0] == 0


def test_disabled_account_receives_generic_recovery_response_without_mail(client, second_client, monkeypatch):
    from backend import mailer
    monkeypatch.setattr(mailer, 'status', lambda: {'email_available': True})
    monkeypatch.setattr(mailer, 'send_password_reset', lambda *args: pytest.fail('Disabled account must not get a reset link'))
    assert state(client, account(client)['id']).status_code == 200
    response = second_client.post('/api/auth/password-reset/request', json={'email': 'b@example.org'})
    assert response.status_code == 202 and response.json() == {'ok': True}


def test_disable_before_file_headers_prevents_original_download(client, second_client, monkeypatch):
    from starlette.responses import FileResponse
    uid = account(client)['id']
    result = second_client.post('/api/documents', files={'file': ('fictional.pdf', make_pdf(['Vertraulicher fiktiver Beleg.']))}).json()
    original = FileResponse.__call__
    async def delayed(response, scope, receive, send):
        assert state(client, uid).status_code == 200
        return await original(response, scope, receive, send)
    monkeypatch.setattr(FileResponse, '__call__', delayed)
    response = second_client.get(f"/api/versions/{result['version']['id']}/file")
    assert response.status_code == 401
    assert response.headers['content-type'].startswith('application/json')
    assert not response.content.startswith(b'%PDF')


def test_reindex_revoked_during_provider_call_keeps_existing_vectors(app, client, second_client, monkeypatch):
    import importlib.util
    from types import SimpleNamespace
    from pathlib import Path
    # conftest substitutes backend.rag for route imports; load the real implementation explicitly.
    spec = importlib.util.spec_from_file_location('backend.administration_test_rag', Path(__file__).parents[1] / 'backend/rag.py')
    rag = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rag)
    uid = account(client)['id']
    result = second_client.post('/api/documents', files={'file': ('fictional.pdf', make_pdf(['Ein fiktiver Beleg mit genug Text für die Suche.']))}).json()
    vid = result['version']['id']
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute("UPDATE chunks SET embedding='[0.5,0.5]',embedding_space='fictional-space' WHERE version_id=?", (vid,))
    monkeypatch.setattr(rag, 'load_config', lambda: SimpleNamespace(embedding_space='fictional-space'))
    def embed(texts):
        assert state(client, uid).status_code == 200
        return [[1., 0.] for _ in texts]
    monkeypatch.setattr(rag, '_embed', embed)
    import sys
    monkeypatch.setitem(sys.modules, 'backend.rag', rag)
    response = second_client.post(f'/api/versions/{vid}/reindex')
    assert response.status_code == 401
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT index_status FROM versions WHERE id=?', (vid,)).fetchone()[0] == 'ready'
        assert all(r[0] == '[0.5,0.5]' for r in conn.execute('SELECT embedding FROM chunks WHERE version_id=?', (vid,)))


def test_account_and_event_pagination(app, client):
    from backend.administration import record
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.begin_write()
        for n in range(105):
            uid = new_id()
            conn.execute('INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)',
                         (uid, f'fictional-{n}@example.org', 'unused', now_iso()))
            record(conn, 'operator.granted', target_id=uid, actor_kind='host')
        conn.commit()
    for path, parameter in [('accounts', 'after'), ('events', 'before')]:
        first = client.get(f'/api/admin/{path}').json()
        assert len(first['items']) == 100
        second = client.get(f"/api/admin/{path}?{parameter}={first['next_cursor']}").json()
        assert len(second['items']) == 6 and second['next_cursor'] is None
        assert len({r['id'] for r in first['items'] + second['items']}) == 106


def test_invitation_history_keeps_recipient_and_links_acceptance(client, second_client):
    wid = client.get('/api/workspaces').json()[0]['id']
    base = f'/api/workspaces/{wid}'
    first = client.post(base + '/invites', json={'email': 'b@example.org'}).json()
    invite = client.post(base + '/invites', json={'email': 'b@example.org'}).json()
    assert second_client.post('/api/invites/accept', json={'token': invite['token']}).status_code == 200
    events = client.get(base + '/events').json()['items']
    assert [row['action'] for row in events] == ['invitation.accepted', 'invitation.created', 'invitation.revoked', 'invitation.created']
    assert [row['invitation_id'] for row in events] == [invite['id'], invite['id'], first['id'], first['id']]
    assert all(row['invitation_email'] == 'b@example.org' for row in events)
    assert first['token'] not in json.dumps(events) and invite['token'] not in json.dumps(events)


def test_disable_records_each_automatic_invitation_revocation(client, second_client):
    uid = account(client)['id']
    own = client.get('/api/workspaces').json()[0]['id']
    other = second_client.get('/api/workspaces').json()[0]['id']
    addressed = client.post(f'/api/workspaces/{own}/invites', json={'email': 'b@example.org'}).json()
    created = second_client.post(f'/api/workspaces/{other}/invites', json={'email': 'future@example.org'}).json()
    assert state(client, uid).status_code == 200
    assert client.post(f'/api/workspaces/{own}/invites', json={'email': 'b@example.org'}).status_code == 409
    own_events = client.get(f'/api/workspaces/{own}/events').json()['items']
    assert own_events[0]['action'] == 'invitation.revoked'
    assert own_events[0]['invitation_id'] == addressed['id']
    assert own_events[0]['invitation_email'] == 'b@example.org'
    assert own_events[0]['actor_id'] is None and own_events[0]['actor_email'] is None
    assert own_events[0]['actor_kind'] == 'host'
    assert state(client, uid, False).status_code == 200
    assert second_client.post('/api/auth/login', json={'email': 'b@example.org', 'password': PASSWORD}).status_code == 200
    events = second_client.get(f'/api/workspaces/{other}/events').json()['items']
    assert events[0]['action'] == 'invitation.revoked'
    assert events[0]['invitation_id'] == created['id']
    assert events[0]['invitation_email'] == 'future@example.org'


def test_disabled_operator_can_be_demoted_before_enabling(app, client, second_client):
    uid = account(client)['id']
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.begin_write()
        set_operator(conn, uid, True)
        conn.commit()
    assert state(client, uid).status_code == 200
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.begin_write()
        with pytest.raises(AdministrationError):
            set_operator(conn, uid, True)
        assert set_operator(conn, uid, False)
        conn.commit()
    assert state(client, uid, False).json()['account']['is_operator'] is False
    assert second_client.post('/api/auth/login', json={'email': 'b@example.org', 'password': PASSWORD}).status_code == 200
    assert second_client.get('/api/admin/accounts').status_code == 403


def test_password_attempt_budget_is_shared_across_account_actions(client, second_client):
    uid = account(client)['id']
    for _ in range(5):
        assert state(client, uid, current_password='incorrect').status_code == 403
        assert client.post('/api/auth/sessions/revoke-others', json={'current_password': 'incorrect'}).status_code == 403
    assert state(client, uid).status_code == 429


def test_successful_admin_actions_do_not_exhaust_password_budget(client, second_client):
    uid = account(client)['id']
    for n in range(12):
        assert state(client, uid, disabled=n % 2 == 0).status_code == 200


def test_schema_three_upgrade_preserves_existing_roles_and_events(app, client):
    from backend.storage.postgres import initialize
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute('ALTER TABLE admin_events DROP COLUMN invitation_id, DROP COLUMN invitation_email')
        conn.execute('UPDATE raypage_schema SET version=3')
        initialize(conn)
        initialize(conn)
        assert conn.execute('SELECT version FROM raypage_schema').fetchone()[0] == 4
        assert conn.execute('SELECT is_operator FROM account_controls').fetchone()[0]
        assert conn.execute('SELECT action,invitation_id,invitation_email FROM admin_events').fetchone() == ('operator.granted', None, None)


def test_purge_finishes_metadata_after_session_revocation(app, client, second_client, monkeypatch):
    from backend import document_lifecycle as lifecycle
    uid = account(client)['id']
    doc = second_client.post('/api/documents', data={'title': 'Fiktiver Beleg'},
                             files={'file': ('fictional.pdf', make_pdf(['Fiktiver Beleg zum endgültigen Löschen.']))}).json()['document']['id']
    assert second_client.post(f'/api/documents/{doc}/trash').status_code == 200
    original = lifecycle.remove_files
    def remove(*args):
        result = original(*args)
        assert result == 0
        assert state(client, uid).status_code == 200
        return result
    monkeypatch.setattr(lifecycle, 'remove_files', remove)
    response = second_client.request('DELETE', f'/api/documents/{doc}/permanent', json={'confirm_title': 'Fiktiver Beleg'})
    assert response.status_code == 401  # Response publication still enforces the revoked session.
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT 1 FROM documents WHERE id=?', (doc,)).fetchone() is None
        assert conn.execute('SELECT COUNT(*) FROM chunks').fetchone()[0] == 0


@pytest.mark.parametrize('path', ['/api/admin/accounts?after=', '/api/admin/events?before='])
def test_cursor_rejects_out_of_range_integer(client, path):
    assert client.get(path + str(2**63)).status_code == 422


def test_cleanup_failure_does_not_fail_committed_account_or_membership_action(client, second_client, monkeypatch):
    from backend import upload_jobs
    uid = account(client)['id']
    wid = client.get('/api/workspaces').json()[0]['id']
    invite = client.post(f'/api/workspaces/{wid}/invites', json={'email': 'b@example.org'}).json()
    assert second_client.post('/api/invites/accept', json={'token': invite['token']}).status_code == 200
    def fail(*args):
        raise RuntimeError('fictional cleanup failure after commit')
    monkeypatch.setattr(upload_jobs, 'cleanup_finished_jobs', fail)
    assert client.delete(f'/api/workspaces/{wid}/members/{uid}').status_code == 200
    result = state(client, uid)
    assert result.status_code == 200 and result.json()['account']['disabled_at']


def test_offline_cleanup_failure_does_not_fail_committed_disable(app, monkeypatch):
    from scripts.manage_accounts import manage
    from backend import upload_jobs
    from backend.security import hash_password
    settings = app.state.settings
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
    with closing(connect(settings.database_url)) as conn:
        conn.execute('INSERT INTO users(id,email,password_hash,created_at) VALUES(?,?,?,?)',
                     (new_id(), 'b@example.org', hash_password(PASSWORD), now_iso()))
    def fail(*args):
        raise RuntimeError('fictional cleanup failure')
    monkeypatch.setattr(upload_jobs, 'cleanup_finished_jobs', fail)
    assert manage(settings.data_dir, settings.database_url, 'disable', 'b@example.org')['changed']
    assert next(row for row in manage(settings.data_dir, settings.database_url, 'list') if row['email'] == 'b@example.org')['disabled_at']


def test_idle_cleanup_skips_write_lock_when_no_staging_files(app, client, monkeypatch):
    from backend.upload_jobs import cleanup_finished_jobs
    with closing(connect(app.state.settings.database_url)) as conn:
        monkeypatch.setattr(conn, 'begin_write', lambda: pytest.fail('Empty staging must not contend with writes'))
        cleanup_finished_jobs(conn, app.state.settings.data_dir)


def test_replacement_does_not_record_expired_invitation_as_revoked(app, client):
    wid = client.get('/api/workspaces').json()[0]['id']
    base = f'/api/workspaces/{wid}'
    first = client.post(base + '/invites', json={'email': 'future@example.org'}).json()
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute("UPDATE workspace_invites SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (first['id'],))
    assert client.post(base + '/invites', json={'email': 'future@example.org'}).status_code == 200
    assert [row['action'] for row in client.get(base + '/events').json()['items']] == ['invitation.created', 'invitation.created']


def test_cleanup_lock_timeout_rolls_back_and_keeps_connection_usable(app, client):
    from backend.upload_jobs import try_cleanup_finished_jobs
    with closing(connect(app.state.settings.database_url)) as holder, closing(connect(app.state.settings.database_url)) as cleaner:
        cleaner.execute("SET lock_timeout = '20ms'")
        holder.begin_write()
        try:
            path = app.state.settings.data_dir / 'jobs' / (new_id() + '.upload')
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'fictional staging')
            try_cleanup_finished_jobs(cleaner, app.state.settings.data_dir)
            assert not cleaner.in_transaction
            assert cleaner.execute('SELECT 1').fetchone()[0] == 1
            assert path.exists()  # No deletion without acquiring the lock.
        finally:
            holder.rollback()
