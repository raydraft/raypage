"""Authorization boundaries, role transitions and upgrade compatibility."""
from contextlib import closing

import pytest

from backend.db import connect
from backend.security import new_id
from conftest import PASSWORD, make_pdf
from test_administration import account


def shared(client, second_client, role='member'):
    wid = client.post('/api/workspaces', json={'name': 'Shared roles'}).json()['id']
    invite = client.post(f'/api/workspaces/{wid}/invites', json={'email': 'b@example.org', 'role': role}).json()
    inspected = second_client.post('/api/invites/inspect', json={'token': invite['token']}).json()
    assert inspected['role'] == role
    accepted = second_client.post('/api/invites/accept', json={'token': invite['token']})
    assert accepted.status_code == 200
    return wid, accepted.json()['user']['id']


def change(client, wid, uid, role, **extra):
    return client.put(f'/api/workspaces/{wid}/members/{uid}/role', json={
        'role': role, 'confirmed': True, 'current_password': PASSWORD, **extra})


def test_viewer_reads_and_chats_but_cannot_mutate(app, client, second_client, fake_rag):
    wid, uid = shared(client, second_client, 'viewer')
    headers = {'X-Workspace-ID': wid}
    uploaded = client.post('/api/documents', headers=headers, files={'file': ('fictional.pdf', make_pdf(['A fictional private document.']))}).json()
    doc, version = uploaded['document']['id'], uploaded['version']['id']
    for path in ('/documents', f'/documents/{doc}/versions', f'/versions/{version}/pages/1', f'/versions/{version}/file'):
        assert second_client.get('/api' + path, headers=headers).status_code == 200
    assert second_client.post('/api/chat', headers=headers, json={'question': 'Question?'}).status_code == 200
    before = set(app.state.settings.uploads_dir.iterdir())
    for path, body in [('/demo', {}), (f'/documents/{doc}/trash', {}), (f'/documents/{doc}/restore', {}),
                       (f'/versions/{version}/ocr', {'request_id': new_id()}), (f'/versions/{version}/reindex', {}),
                       (f'/versions/{version}/title-suggestion', {'pages': [1]}),
                       (f'/versions/{version}/scan-import', {'groups': [{'pages': [1]}], 'excluded_pages': []}),
                       (f'/versions/{version}/scan-preview', {}),
                       (f'/versions/{version}/scan-commit', {'groups': [{'pages': [1], 'title': 'No'}], 'excluded_pages': []}),
                       (f'/scan-imports/{new_id()}/items/{new_id()}', {'designation': 'No'})]:
        assert second_client.post('/api' + path, headers=headers, json=body).status_code == 403, path
    for path in ('/documents', '/upload-jobs'):
        assert second_client.post('/api' + path, headers=headers, files={'file': ('fictional.pdf', make_pdf(['No']))}).status_code == 403
    assert second_client.get(f'/api/versions/{version}/scan-import', headers=headers).status_code == 403
    assert second_client.delete(f'/api/documents/{doc}/permanent', headers=headers).status_code == 403
    assert second_client.get(f'/api/workspaces/{wid}/events').status_code == 403
    assert second_client.post(f'/api/workspaces/{wid}/invites', json={'email': 'x@example.org'}).status_code == 403
    assert set(app.state.settings.uploads_dir.iterdir()) == before
    assert change(client, wid, uid, 'member').status_code == 200
    assert second_client.post(f'/api/documents/{doc}/trash', headers=headers).status_code == 200
    assert second_client.post(f'/api/documents/{doc}/restore', headers=headers).status_code == 200


def test_role_change_requires_owner_credentials_and_records_transition(client, second_client):
    wid, uid = shared(client, second_client)
    own = account(client, 'a@example.org')['id']
    assert change(second_client, wid, own, 'viewer').status_code == 403
    assert change(client, wid, uid, 'viewer', confirmed=False).status_code == 422
    assert change(client, wid, uid, 'viewer', current_password='incorrect').status_code == 403
    assert change(client, wid, own, 'viewer').status_code == 409
    foreign = second_client.get('/api/workspaces').json()[0]['id']
    assert change(client, foreign, uid, 'viewer').status_code == 404
    assert change(client, wid, uid, 'owner').status_code == 200
    assert second_client.get(f'/api/workspaces/{wid}/events').status_code == 200
    assert change(client, wid, uid, 'viewer').json()['changed']
    assert not change(client, wid, uid, 'viewer').json()['changed']
    rows = client.get(f'/api/workspaces/{wid}/events?action=member.role_changed').json()['items']
    assert [(r['previous_role'], r['new_role']) for r in rows] == [('owner', 'viewer'), ('member', 'owner')]
    assert all(r['actor_id'] == own and r['target_id'] == uid for r in rows)
    assert PASSWORD not in str(rows)
    assert client.post(f'/api/workspaces/{wid}/invites', json={'email': 'x@example.org', 'role': 'owner'}).status_code == 422


def test_owner_demotion_revokes_pending_invitations(client, second_client):
    wid, uid = shared(client, second_client)
    assert change(client, wid, uid, 'owner').status_code == 200
    invite = second_client.post(f'/api/workspaces/{wid}/invites', json={'email': 'x@example.org'}).json()
    assert change(client, wid, uid, 'member').status_code == 200
    assert client.post('/api/invites/inspect', json={'token': invite['token']}).status_code == 404


def test_operator_grant_requires_credentials_and_fresh_login(client, second_client):
    uid = account(client)['id']
    owner = account(client, 'a@example.org')['id']
    path = f'/api/admin/accounts/{uid}/operator'
    body = {'is_operator': True, 'confirmed': True, 'current_password': PASSWORD}
    assert second_client.post(path, json=body).status_code == 403
    assert client.post(path, json={**body, 'confirmed': False}).status_code == 422
    assert client.post(path, json={**body, 'current_password': 'incorrect'}).status_code == 403
    assert client.post(f'/api/admin/accounts/{owner}/operator', json={**body, 'is_operator': False}).status_code == 409
    assert client.post(path, json=body).json()['account']['is_operator']
    assert second_client.get('/api/admin/accounts').status_code == 401
    assert second_client.post('/api/auth/login', json={'email': 'b@example.org', 'password': PASSWORD}).status_code == 200
    assert second_client.get('/api/admin/accounts').status_code == 200
    wid = client.get('/api/workspaces').json()[0]['id']
    assert second_client.get('/api/documents', headers={'X-Workspace-ID': wid}).status_code == 404
    assert client.post(path, json={**body, 'is_operator': False}).status_code == 200
    assert second_client.get('/api/admin/accounts').status_code == 401
    rows = client.get('/api/admin/events').json()['items']
    assert rows[0]['action'] == 'operator.revoked' and rows[0]['actor_id'] == owner


def test_audit_failure_rolls_back_role_change(app, client, second_client, monkeypatch):
    import backend.administration as administration
    wid, uid = shared(client, second_client)
    def fail(*args, **kwargs):
        raise RuntimeError('fictional audit failure')
    monkeypatch.setattr(administration, 'record', fail)
    with pytest.raises(RuntimeError, match='fictional audit failure'):
        change(client, wid, uid, 'viewer')
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?', (wid, uid)).fetchone()[0] == 'member'


def test_demotion_during_upload_prevents_publication(app, client, second_client, monkeypatch):
    from backend import extraction
    wid, uid = shared(client, second_client)
    original = extraction.prepare
    def prepare(*args, **kwargs):
        result = original(*args, **kwargs)
        assert change(client, wid, uid, 'viewer').status_code == 200
        return result
    monkeypatch.setattr(extraction, 'prepare', prepare)
    response = second_client.post('/api/documents', headers={'X-Workspace-ID': wid}, files={'file': ('fictional.pdf', make_pdf(['A private document.']))})
    assert response.status_code == 403
    assert client.get('/api/documents', headers={'X-Workspace-ID': wid}).json() == []
    assert list(app.state.settings.uploads_dir.iterdir()) == []


def test_schema_six_upgrade_preserves_members_and_invites(app, client, second_client):
    from backend.storage.postgres import initialize
    from backend.storage.schema import SCHEMA_VERSION
    wid, uid = shared(client, second_client)
    invite = client.post(f'/api/workspaces/{wid}/invites', json={'email': 'future@example.org'}).json()
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute('ALTER TABLE workspace_invites DROP COLUMN role')
        conn.execute('ALTER TABLE admin_events DROP COLUMN previous_role, DROP COLUMN new_role')
        conn.execute('ALTER TABLE workspace_members DROP CONSTRAINT workspace_members_role_check')
        conn.execute("ALTER TABLE workspace_members ADD CONSTRAINT workspace_members_role_check CHECK(role IN ('owner','member'))")
        conn.execute('UPDATE raypage_schema SET version=6')
        initialize(conn)
        initialize(conn)
        assert conn.execute('SELECT version FROM raypage_schema').fetchone()[0] == SCHEMA_VERSION
        assert conn.execute('SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?', (wid, uid)).fetchone()[0] == 'member'
        assert conn.execute('SELECT role FROM workspace_invites WHERE id=?', (invite['id'],)).fetchone()[0] == 'member'
    assert change(client, wid, uid, 'viewer').status_code == 200


def test_demotion_cancels_running_and_queued_jobs_even_after_repromotion(app, client, second_client, monkeypatch):
    import threading
    from backend import extraction
    from test_upload_jobs import wait_for
    wid, uid = shared(client, second_client)
    entered, release = threading.Event(), threading.Event()
    original = extraction.prepare
    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return original(*args, **kwargs)
    monkeypatch.setattr(extraction, 'prepare', slow)
    def queue():
        result = second_client.post('/api/upload-jobs', headers={'X-Workspace-ID': wid}, data={'request_id': new_id()}, files={'file': ('fictional.pdf', make_pdf(['A private document.']))})
        assert result.status_code == 202
        return result.json()
    try:
        running = queue()
        assert entered.wait(5)
        queued = queue()
        assert change(client, wid, uid, 'viewer').status_code == 200
        assert change(client, wid, uid, 'member').status_code == 200
    finally:
        release.set()
    with closing(connect(app.state.settings.database_url)) as conn:
        wait_for(lambda: (app.state.settings.data_dir / 'jobs' / (running['id'] + '.upload')).exists(), lambda exists: not exists)
        for job in (running, queued):
            assert conn.execute('SELECT status FROM upload_jobs WHERE id=?', (job['id'],)).fetchone()[0] == 'failed'
        assert conn.execute('SELECT COUNT(*) FROM documents WHERE workspace_id=?', (wid,)).fetchone()[0] == 0


def test_rbac_backup_roundtrip(app, tmp_path):
    from fastapi.testclient import TestClient
    from scripts.backup import create_backup, restore_backup
    from scripts.test_database import isolated_database
    settings = app.state.settings
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as reader:
        owner.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
        wid = owner.get('/api/workspaces').json()[0]['id']
        invite = owner.post(f'/api/workspaces/{wid}/invites', json={'email': 'b@example.org', 'role': 'viewer'}).json()
        uid = reader.post('/api/invites/accept', json={'token': invite['token'], 'password': PASSWORD}).json()['user']['id']
        change(owner, wid, uid, 'member')
        change(owner, wid, uid, 'viewer')
        owner.post(f'/api/workspaces/{wid}/invites', json={'email': 'future@example.org', 'role': 'viewer'})
    backup = tmp_path / 'rbac.zip'
    create_backup(settings.data_dir, backup, settings.database_url)
    with isolated_database() as url:
        restore_backup(backup, tmp_path / 'restored', url)
        with closing(connect(url)) as conn:
            assert conn.execute('SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?', (wid, uid)).fetchone()[0] == 'viewer'
            assert conn.execute('SELECT role FROM workspace_invites').fetchone()[0] == 'viewer'
            assert [tuple(row) for row in conn.execute("SELECT previous_role,new_role FROM admin_events WHERE action='member.role_changed' ORDER BY rowid")] == [('viewer', 'member'), ('member', 'viewer')]


def test_disabled_member_cannot_be_promoted(client, second_client):
    from test_administration import state
    wid, uid = shared(client, second_client)
    assert state(client, uid).status_code == 200
    assert change(client, wid, uid, 'owner').status_code == 409
    assert client.post(f'/api/admin/accounts/{uid}/operator', json={'is_operator': True, 'confirmed': True, 'current_password': PASSWORD}).status_code == 409


def test_disabled_coowner_can_be_demoted_and_removed(client, second_client):
    from test_administration import state
    wid, uid = shared(client, second_client)
    assert change(client, wid, uid, 'owner').status_code == 200
    assert state(client, uid).status_code == 200
    assert change(client, wid, uid, 'member').status_code == 200
    assert client.delete(f'/api/workspaces/{wid}/members/{uid}').status_code == 200


def test_operator_noop_and_unknown_account(client, second_client):
    body = {'is_operator': False, 'confirmed': True, 'current_password': PASSWORD}
    response = client.post(f"/api/admin/accounts/{account(client)['id']}/operator", json=body)
    assert response.status_code == 200 and not response.json()['changed']
    assert not response.json()['account']['is_operator']
    assert client.post(f'/api/admin/accounts/{new_id()}/operator', json=body).status_code == 409
    assert second_client.get('/api/auth/status').json()['user'] is not None


def test_reader_can_dismiss_capture_job_without_changing_document(client, second_client):
    from test_upload_jobs import wait_for
    wid, uid = shared(client, second_client)
    headers = {'X-Workspace-ID': wid}
    response = second_client.post('/api/upload-jobs', headers=headers, data={'request_id': new_id()},
                                  files={'file': ('fictional.pdf', make_pdf(['A private document.']))})
    jid = response.json()['id']
    jobs = wait_for(lambda: second_client.get('/api/upload-jobs', headers=headers).json(),
                    lambda jobs: bool(jobs) and jobs[0]['status'] == 'done')
    assert jobs[0]['needs_review']
    assert second_client.delete(f'/api/upload-jobs/{jid}', headers=headers).status_code == 409
    assert change(client, wid, uid, 'viewer').status_code == 200
    before = client.get('/api/documents', headers=headers).json()
    assert second_client.delete(f'/api/upload-jobs/{jid}', headers=headers).status_code == 200
    assert second_client.get('/api/upload-jobs', headers=headers).json() == []
    docs = client.get('/api/documents', headers=headers).json()
    assert len(docs) == 1 and docs == before
    assert change(client, wid, uid, 'member').status_code == 200
    assert second_client.get('/api/upload-jobs', headers=headers).json()[0]['needs_review']


def test_role_changes_share_password_attempt_budget(client, second_client):
    wid, uid = shared(client, second_client)
    for _ in range(10):
        assert change(client, wid, uid, 'viewer', current_password='incorrect').status_code == 403
    assert change(client, wid, uid, 'viewer').status_code == 429
    assert client.post(f'/api/admin/accounts/{uid}/operator', json={
        'is_operator': True, 'confirmed': True, 'current_password': PASSWORD}).status_code == 429


def admin_change(client, wid, uid, role, **extra):
    return client.put(f'/api/admin/workspaces/{wid}/members/{uid}/role', json={
        'role': role, 'confirmed': True, 'current_password': PASSWORD, **extra})


@pytest.fixture
def foreign_roles(app, client, second_client):
    from fastapi.testclient import TestClient
    wid = second_client.get('/api/workspaces').json()[0]['id']
    owner = account(client)['id']
    invite = second_client.post(f'/api/workspaces/{wid}/invites', json={
        'email': 'c@example.org', 'role': 'viewer'}).json()
    with TestClient(app, base_url='http://localhost') as guest:
        response = guest.post('/api/invites/accept', json={'token': invite['token'], 'password': PASSWORD})
        assert response.status_code == 200
        yield wid, owner, response.json()['user']['id']


def test_operator_manages_foreign_roles_without_archive_access(client, second_client, foreign_roles):
    wid, owner, member = foreign_roles
    actor = account(client, 'a@example.org')['id']
    listing = client.get('/api/admin/workspace-roles')
    assert listing.status_code == 200 and listing.headers['cache-control'] == 'no-store'
    assert next(w for w in listing.json() if w['id'] == wid)['owner_emails'] == ['b@example.org']
    assert {m['id'] for m in client.get(f'/api/admin/workspaces/{wid}/members').json()} == {owner, member}
    assert second_client.get('/api/admin/workspace-roles').status_code == 403
    assert second_client.get(f'/api/admin/workspaces/{wid}/members').status_code == 403
    assert admin_change(second_client, wid, member, 'member').status_code == 403
    assert admin_change(client, wid, member, 'member', confirmed=False).status_code == 422
    assert admin_change(client, wid, member, 'member', current_password='incorrect').status_code == 403
    assert admin_change(client, wid, owner, 'member').status_code == 409  # Last owner.
    assert admin_change(client, wid, actor, 'owner').status_code == 409  # Cannot join via role changes.
    assert admin_change(client, wid, member, 'member').json()['changed']
    assert not admin_change(client, wid, member, 'member').json()['changed']
    assert admin_change(client, wid, member, 'owner').status_code == 200
    invite = second_client.post(f'/api/workspaces/{wid}/invites', json={'email': 'pending@example.org'}).json()
    assert admin_change(client, wid, owner, 'viewer').status_code == 200
    assert client.post('/api/invites/inspect', json={'token': invite['token']}).status_code == 404
    rows = client.get('/api/admin/events').json()['items']
    event = next(r for r in rows if r['action'] == 'member.role_changed')
    assert (event['actor_id'], event['target_id'], event['workspace_id']) == (actor, owner, wid)
    assert (event['previous_role'], event['new_role']) == ('owner', 'viewer')
    assert PASSWORD not in str(rows)
    assert wid not in {w['id'] for w in client.get('/api/workspaces').json()}
    for path in ('/api/documents', '/api/conversations'):
        assert client.get(path, headers={'X-Workspace-ID': wid}).status_code == 404
    assert client.post('/api/chat', headers={'X-Workspace-ID': wid}, json={'question': 'Private?'}).status_code == 404
    assert client.get(f'/api/workspaces/{wid}/members').status_code == 404
    assert client.get(f'/api/workspaces/{wid}/events').status_code == 404
    assert change(client, wid, member, 'viewer').status_code == 404
    own = client.get('/api/workspaces').json()[0]['id']
    response = admin_change(client, own, actor, 'viewer')
    assert response.status_code == 409 and 'eigene Workspace-Rolle' in response.json()['detail']
    assert client.get(f'/api/admin/workspaces/{new_id()}/members').status_code == 404


def test_operator_foreign_role_change_is_atomic(app, client, foreign_roles, monkeypatch):
    import backend.administration as administration
    wid, _, member = foreign_roles
    def fail(*args, **kwargs):
        raise RuntimeError('fictional audit failure')
    monkeypatch.setattr(administration, 'record', fail)
    with pytest.raises(RuntimeError, match='fictional audit failure'):
        admin_change(client, wid, member, 'member')
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?', (wid, member)).fetchone()[0] == 'viewer'


@pytest.mark.parametrize('revocation', ['operator', 'session', 'password'])
def test_operator_role_change_rechecks_authority_before_write(app, client, foreign_roles, monkeypatch, revocation):
    import backend.api.admin as admin
    from backend.security import hash_password
    wid, _, member = foreign_roles
    actor = account(client, 'a@example.org')['id']
    original = admin.verify_password
    def verify(*args):
        verified = original(*args)
        with closing(connect(app.state.settings.database_url)) as conn:
            if revocation == 'operator':
                conn.execute('UPDATE account_controls SET is_operator=FALSE WHERE user_id=?', (actor,))
            elif revocation == 'session':
                conn.execute('DELETE FROM sessions WHERE user_id=?', (actor,))
            else:
                conn.execute('UPDATE users SET password_hash=? WHERE id=?', (hash_password('replacement-password'), actor))
        return verified
    monkeypatch.setattr(admin, 'verify_password', verify)
    response = admin_change(client, wid, member, 'member')
    assert response.status_code == (403 if revocation == 'operator' else 401)
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?', (wid, member)).fetchone()[0] == 'viewer'
        assert conn.execute("SELECT COUNT(*) FROM admin_events WHERE action='member.role_changed'").fetchone()[0] == 0


def test_operator_cannot_promote_disabled_foreign_member(client, foreign_roles):
    from test_administration import state
    wid, _, member = foreign_roles
    assert state(client, member).status_code == 200
    assert admin_change(client, wid, member, 'owner').status_code == 409


def test_operator_roles_share_password_attempt_budget(client, foreign_roles):
    wid, _, member = foreign_roles
    for _ in range(10):
        assert admin_change(client, wid, member, 'member', current_password='incorrect').status_code == 403
    assert admin_change(client, wid, member, 'member').status_code == 429
    assert client.post(f'/api/admin/accounts/{member}/operator', json={
        'is_operator': True, 'confirmed': True, 'current_password': PASSWORD}).status_code == 429


def test_operator_preserves_disabled_sole_owner(client, foreign_roles):
    from test_administration import state
    wid, owner, member = foreign_roles
    assert state(client, owner).status_code == 200
    response = admin_change(client, wid, owner, 'viewer')
    assert response.status_code == 409 and 'letzte Eigentümer' in response.json()['detail']
    # Recovery remains possible by promoting another active member first.
    assert admin_change(client, wid, member, 'owner').status_code == 200
    assert admin_change(client, wid, owner, 'viewer').status_code == 200


def test_operator_preserves_last_active_owner_with_disabled_coowner(client, foreign_roles):
    from test_administration import state
    wid, owner, member = foreign_roles
    assert admin_change(client, wid, member, 'owner').status_code == 200
    assert state(client, member).status_code == 200
    response = admin_change(client, wid, owner, 'viewer')
    assert response.status_code == 409 and 'letzte aktive Eigentümer' in response.json()['detail']


def test_operator_can_manage_roles_as_reader_but_cannot_promote_self(client, second_client, foreign_roles):
    wid, owner, member = foreign_roles
    actor = account(client, 'a@example.org')['id']
    invite = second_client.post(f'/api/workspaces/{wid}/invites', json={
        'email': 'a@example.org', 'role': 'viewer'}).json()
    assert client.post('/api/invites/accept', json={'token': invite['token']}).status_code == 200
    assert change(client, wid, member, 'member').status_code == 403
    assert admin_change(client, wid, member, 'member').status_code == 200
    response = admin_change(client, wid, actor, 'owner')
    assert response.status_code == 409 and 'eigene Workspace-Rolle' in response.json()['detail']
    assert client.post('/api/documents', headers={'X-Workspace-ID': wid}, files={
        'file': ('fictional.pdf', make_pdf(['No editor access.']))}).status_code == 403


@pytest.mark.parametrize('listing', ['workspaces', 'members'])
def test_operator_role_lists_recheck_revocation_before_response(app, client, foreign_roles, monkeypatch, listing):
    import backend.api.admin as admin
    wid, _, _ = foreign_roles
    actor = account(client, 'a@example.org')['id']
    original = admin.JSONResponse
    def response(*args, **kwargs):
        result = original(*args, **kwargs)
        with closing(connect(app.state.settings.database_url)) as conn:
            conn.execute('UPDATE account_controls SET is_operator=FALSE WHERE user_id=?', (actor,))
        return result
    monkeypatch.setattr(admin, 'JSONResponse', response)
    path = '/api/admin/workspace-roles' if listing == 'workspaces' else f'/api/admin/workspaces/{wid}/members'
    result = client.get(path)
    assert result.status_code == 403
    assert 'b@example.org' not in result.text and 'c@example.org' not in result.text
