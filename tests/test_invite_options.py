"""Invitation policy, enrollment and address selection."""
from contextlib import closing

from fastapi.testclient import TestClient
import pyotp

from backend import mailer
from backend.db import connect
from backend.main import create_app
from backend.storage import postgres, snapshot
from conftest import PASSWORD


def enroll(client):
    body = {'current_password': PASSWORD}
    setup = client.post('/api/auth/mfa/setup', json=body).json()
    enabled = client.post('/api/auth/mfa/enable', json={
        **body, 'setup_id': setup['setup_id'], 'code': pyotp.TOTP(setup['secret']).now(),
    })
    return enabled.json()['recovery_codes']


def test_required_invite_blocks_documents_until_enrollment(app, client):
    wid = client.get('/api/workspaces').json()[0]['id']
    base = f'/api/workspaces/{wid}'
    data = {'email': 'new@example.org', 'role': 'viewer', 'require_mfa': True}
    invite = client.post(base + '/invites', json=data).json()
    assert client.get(base + '/invites').json()[0]['require_mfa']
    with TestClient(app, base_url='http://localhost') as guest:
        token = {'token': invite['token']}
        assert guest.post('/api/invites/inspect', json=token).json()['require_mfa']
        accepted = guest.post('/api/invites/accept', json={**token, 'password': PASSWORD})
        assert accepted.json()['user']['mfa_setup_required']
        assert guest.get('/api/auth/status').json()['user']['mfa_setup_required']
        guest.post('/api/auth/logout')
        login = {'email': data['email'], 'password': PASSWORD}
        assert guest.post('/api/auth/login', json=login).json()['mfa_setup_required']
        for route in ['/api/workspaces', '/api/documents', base + '/members']:
            assert guest.get(route).status_code == 403
        codes = enroll(guest)
        assert guest.get('/api/documents').status_code == 200
        assert guest.get('/api/auth/mfa').json()['required']
        factor = {'current_password': PASSWORD, 'code': codes[0]}
        assert guest.post('/api/auth/mfa/disable', json=factor).status_code == 403
        guest.post('/api/auth/logout')
        assert guest.post('/api/auth/login', json=login).json() == {'mfa_required': True}
        assert guest.post('/api/auth/login', json={**login, 'mfa_code': codes[1]}).status_code == 200
        uid = accepted.json()['user']['id']
        assert client.delete(base + '/members/' + uid).status_code == 200
        assert guest.post('/api/auth/mfa/disable', json=factor).status_code == 200


def test_existing_account_joins_only_after_enrollment(client, second_client):
    wid = client.get('/api/workspaces').json()[0]['id']
    url = f'/api/workspaces/{wid}/invites'
    data = {'email': 'b@example.org', 'require_mfa': True}
    assert client.post(url, json={**data, 'address': 'local'}).status_code == 422
    assert client.post(url, json={**data, 'address': 'https://other.example'}).status_code == 422
    invite = client.post(url, json=data).json()
    token = {'token': invite['token']}
    assert second_client.post('/api/invites/accept', json=token).status_code == 403
    assert second_client.get('/api/documents').status_code == 200
    enroll(second_client)
    assert second_client.post('/api/invites/accept', json=token).status_code == 200
    assert second_client.post('/api/invites/accept', json=token).status_code == 404


def test_selected_address_is_shared_by_smtp_and_copied_link(monkeypatch, tmp_path, fake_rag):
    local, public = 'http://192.168.1.100:8002', 'https://archive.example.org'
    for k, v in dict(APP_ORIGIN=public, COOKIE_SECURE='true', APP_LOCAL_ORIGIN=local,
                     APP_LOCAL_NETWORK='192.168.1.0/24', SMTP_HOST='smtp.example.org',
                     SMTP_FROM='owner@example.org').items():
        monkeypatch.setenv(k, v)
    messages = []
    monkeypatch.setattr(mailer, '_deliver', lambda config, recipient, message: messages.append(message.get_content()))
    with TestClient(create_app(tmp_path), base_url=public) as owner:
        owner.post('/api/auth/setup', json={'email': 'owner@example.org', 'password': PASSWORD})
        base = '/api/workspaces/' + owner.get('/api/workspaces').json()[0]['id']
        options = owner.get(base + '/invitation-options').json()
        assert options['local'] == local and options['public'] == public
        for address, expected in [('local', local), ('public', public)]:
            link = owner.post(base + '/invites', json={'email': 'new@example.org', 'address': address,
                                                        'send_email': True}).json()
            assert link['url'] == expected + '/#invite=' + link['token']
            assert link['url'] in messages[-1]


def test_upgrade_and_restore_schema_10(app, client, tmp_path):
    wid = client.get('/api/workspaces').json()[0]['id']
    client.post(f'/api/workspaces/{wid}/invites', json={'email': 'new@example.org'}).raise_for_status()
    with closing(connect(app.state.settings.database_url)) as conn:
        for table in ('workspace_members', 'workspace_invites'):
            conn.execute(f'ALTER TABLE {table} DROP COLUMN require_mfa')
        conn.execute('UPDATE raypage_schema SET version=10')
        directory = tmp_path / 'snapshot'
        directory.mkdir()
        tables = {}
        for table in postgres.table_names(10):
            fields = snapshot.columns(conn, table)
            with conn.raw.cursor().copy(snapshot.copy_query(table, fields, 'TO STDOUT')) as copy:
                (directory / (table + '.csv')).write_bytes(b''.join(copy))
            tables[table] = {'columns': fields, 'rows': conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]}
        postgres.initialize(conn)
        assert conn.execute('SELECT version FROM raypage_schema').fetchone()[0] == 11
        assert conn.execute('SELECT require_mfa FROM workspace_invites').fetchone()[0] is False
        conn.execute('BEGIN')
        conn.execute('TRUNCATE ' + ','.join(postgres.table_names()))
        snapshot.import_snapshot(conn, directory, {'schema_version': 10, 'tables': tables})
        for table in ('workspace_members', 'workspace_invites'):
            assert conn.execute(f'SELECT require_mfa FROM {table}').fetchone()[0] is False
        conn.rollback()
