from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import json
import time

from fastapi.testclient import TestClient
import pyotp
import pytest

from backend import mfa
from backend.db import connect
from backend.security import COOKIE_NAME, new_id, now_iso, token_hash
from conftest import PASSWORD


@pytest.fixture
def clock(monkeypatch):
    value = [int(time.time())]
    monkeypatch.setattr(mfa, 'time', SimpleNamespace(time=lambda: value[0]))
    return value


def enroll(client, clock):
    result = client.post('/api/auth/mfa/setup', json={'current_password': PASSWORD})
    assert result.status_code == 200, result.text
    setup = result.json()
    enabled = client.post('/api/auth/mfa/enable', json={'current_password': PASSWORD, 'setup_id': setup['setup_id'],
                                                       'code': pyotp.TOTP(setup['secret']).at(clock[0])})
    assert enabled.status_code == 200, enabled.text
    return setup, enabled.json()['recovery_codes']


def login(client, code=None, password=PASSWORD):
    return client.post('/api/auth/login', json={'email': 'a@example.org', 'password': password, 'mfa_code': code})


def test_totp_matches_rfc_and_rejects_reuse(clock):
    # RFC 6238 SHA-1 vector at 59 seconds, truncated to six digits.
    clock[0] = 59
    secret = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
    assert mfa.matching_counter(secret, '287082') == 1
    assert mfa.matching_counter(secret, '287082', 1) is None
    assert mfa.matching_counter(secret, '２８７０８２') is None
    assert mfa.matching_counter(secret, '1234567') is None
    clock[0] = 120
    assert mfa.matching_counter(secret, '287082') is None


def test_enrollment_requires_password_session_and_confirmation(app, client, second_client, clock):
    assert client.get('/api/auth/mfa').json() == {'enabled': False, 'recovery_codes_remaining': 0}
    assert client.post('/api/auth/mfa/setup', json={'current_password': 'wrong'}).status_code == 403
    setup = client.post('/api/auth/mfa/setup', json={'current_password': PASSWORD}).json()
    payload = {'current_password': PASSWORD, 'setup_id': setup['setup_id'], 'code': pyotp.TOTP(setup['secret']).at(clock[0])}
    assert setup['qr_image'].startswith('data:image/svg+xml;base64,')
    assert second_client.post('/api/auth/mfa/enable', json=payload).status_code == 409
    assert client.post('/api/auth/mfa/enable', json={**payload, 'code': 'bad'}).status_code == 403
    assert client.get('/api/auth/mfa').json()['enabled'] is False
    assert client.post('/api/auth/mfa/setup/cancel', json={'setup_id': setup['setup_id']}).status_code == 200
    assert client.post('/api/auth/mfa/enable', json=payload).status_code == 409
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM user_mfa').fetchone()[0] == 0


def test_expired_replaced_or_other_session_setup_cannot_enable(app, client, clock):
    first = client.post('/api/auth/mfa/setup', json={'current_password': PASSWORD}).json()
    second = client.post('/api/auth/mfa/setup', json={'current_password': PASSWORD}).json()
    payload = {'current_password': PASSWORD, 'setup_id': first['setup_id'], 'code': pyotp.TOTP(first['secret']).at(clock[0])}
    assert client.post('/api/auth/mfa/enable', json=payload).status_code == 409
    with TestClient(app, base_url='http://localhost') as other:
        assert login(other).status_code == 200
        payload.update(setup_id=second['setup_id'], code=pyotp.TOTP(second['secret']).at(clock[0]))
        assert other.post('/api/auth/mfa/enable', json=payload).status_code == 409
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute("UPDATE user_mfa SET setup_expires_at='2000-01-01T00:00:00+00:00'")
    assert client.post('/api/auth/mfa/enable', json=payload).status_code == 409


def test_login_needs_both_factors_and_codes_are_single_use(app, client, clock):
    old = client.cookies.get(COOKIE_NAME)
    setup, codes = enroll(client, clock)
    assert client.cookies.get(COOKIE_NAME) != old
    assert len(set(codes)) == 10
    with closing(connect(app.state.settings.database_url)) as conn:
        row = conn.execute('SELECT * FROM user_mfa').fetchone()
        assert setup['secret'] not in row['secret']
        stored = [dict(r) for r in conn.execute('SELECT * FROM mfa_recovery_codes')]
        assert all(code not in json.dumps(stored) for code in codes)
        assert conn.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 1
    assert client.get('/api/auth/mfa').json() == {'enabled': True, 'recovery_codes_remaining': 10}
    client.post('/api/auth/logout')
    required = login(client)
    assert required.json() == {'mfa_required': True}
    assert COOKIE_NAME not in required.cookies
    assert client.get('/api/auth/status').json()['user'] is None
    assert client.get('/api/documents').status_code == 401
    assert login(client, pyotp.TOTP(setup['secret']).at(clock[0])).status_code == 401
    clock[0] += 30
    code = pyotp.TOTP(setup['secret']).at(clock[0])
    assert login(client, code).json()['email'] == 'a@example.org'
    client.post('/api/auth/logout')
    assert login(client, code).status_code == 401
    assert login(client, codes[0].lower()).status_code == 200
    assert client.get('/api/auth/mfa').json()['recovery_codes_remaining'] == 9
    client.post('/api/auth/logout')
    assert login(client, codes[0]).status_code == 401
    assert login(client, codes[1], password='wrong').status_code == 401
    assert login(client, codes[1]).status_code == 200


def test_mfa_activation_and_disable_revoke_other_sessions(app, client, clock):
    with TestClient(app, base_url='http://localhost') as other:
        assert login(other).status_code == 200
        _, codes = enroll(client, clock)
        assert other.get('/api/documents').status_code == 401
        assert login(other, codes[0]).status_code == 200
        payload = {'current_password': PASSWORD, 'code': codes[1]}
        assert client.post('/api/auth/mfa/disable', json={**payload, 'current_password': 'wrong'}).status_code == 403
        assert client.post('/api/auth/mfa/disable', json={**payload, 'code': 'bad'}).status_code == 403
        assert client.get('/api/auth/mfa').json()['enabled'] is True
        assert client.post('/api/auth/mfa/disable', json=payload).status_code == 200
        assert other.get('/api/documents').status_code == 401
        assert client.get('/api/auth/mfa').json() == {'enabled': False, 'recovery_codes_remaining': 0}
        assert login(other).json()['email'] == 'a@example.org'


def test_recovery_replacement_invalidates_previous_codes(client, clock):
    _, codes = enroll(client, clock)
    result = client.post('/api/auth/mfa/recovery-codes', json={'current_password': PASSWORD, 'code': codes[0]})
    assert result.status_code == 200
    replacement = result.json()['recovery_codes']
    assert set(replacement).isdisjoint(codes)
    client.post('/api/auth/logout')
    assert login(client, codes[1]).status_code == 401
    assert login(client, replacement[0]).status_code == 200


def test_recovery_code_is_consumed_once_under_concurrent_login(app, client, clock):
    _, codes = enroll(client, clock)
    def attempt():
        with TestClient(app, base_url='http://localhost') as other:
            return login(other, codes[0]).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: attempt(), range(2))) == [200, 401]


def test_correct_password_does_not_reset_factor_limit(app, client, clock, caplog):
    caplog.set_level("INFO", logger="uvicorn.error.raypage.login")
    _, codes = enroll(client, clock)
    client.post('/api/auth/logout')
    for _ in range(5):
        assert login(client).json() == {'mfa_required': True}
        assert login(client, 'wrong').status_code == 401
    assert login(client, codes[0]).status_code == 429
    app.state.limiter.reset('ip:testclient', 'mail:a@example.org')
    assert login(client, codes[0]).status_code == 429  # Independent per-account factor budget.
    assert any(m.endswith('reason=mfa_rate_limit') for m in caplog.messages)


def test_password_reset_and_invitation_cannot_bypass_mfa(app, client, second_client, clock):
    _, codes = enroll(client, clock)
    uid = client.get('/api/auth/status').json()['user']['id']
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute('INSERT INTO password_resets(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)',
                     (token_hash('fictional-mfa-password-reset-token'), uid, now_iso(), '2099-01-01T00:00:00+00:00'))
    changed = 'new-mfa-account-password'
    assert client.post('/api/auth/password-reset/complete', json={'token': 'fictional-mfa-password-reset-token', 'new_password': changed}).status_code == 200
    assert client.get('/api/documents').status_code == 401
    assert login(client, password=changed).json() == {'mfa_required': True}
    workspace = second_client.get('/api/workspaces').json()[0]['id']
    invitation = second_client.post(f'/api/workspaces/{workspace}/invites', json={'email': 'a@example.org'}).json()
    assert client.post('/api/invites/accept', json={'token': invitation['token'], 'password': changed}).status_code == 409
    assert login(client, codes[0], password=changed).status_code == 200
    assert client.post('/api/invites/accept', json={'token': invitation['token']}).status_code == 200


def test_missing_key_fails_closed_and_is_not_replaced(app, client, second_client, clock):
    setup, _ = enroll(client, clock)
    key = app.state.settings.data_dir / 'security/mfa.key'
    key.unlink()
    assert second_client.post('/api/auth/mfa/setup', json={'current_password': PASSWORD}).status_code == 503
    assert not key.exists()
    clock[0] += 30
    client.post('/api/auth/logout')
    assert login(client, pyotp.TOTP(setup['secret']).at(clock[0])).status_code == 503
    assert client.get('/api/auth/status').json()['user'] is None
    assert second_client.get('/api/documents').status_code == 200


def test_failed_session_creation_does_not_consume_recovery_code(app, client, clock, monkeypatch):
    from backend.api import auth
    _, codes = enroll(client, clock)
    client.post('/api/auth/logout')
    original = auth.create_session
    def fail(*args):
        raise RuntimeError('fictional session failure')
    monkeypatch.setattr(auth, 'create_session', fail)
    with pytest.raises(RuntimeError, match='fictional session failure'):
        login(client, codes[0])
    monkeypatch.setattr(auth, 'create_session', original)
    assert login(client, codes[0]).status_code == 200


def test_schema_five_upgrade_preserves_existing_events(app, client, clock):
    from backend.storage.postgres import initialize
    from backend.storage.schema import ADMIN_ACTIONS, DOCUMENT_ACTIONS
    with closing(connect(app.state.settings.database_url)) as conn:
        before = [dict(row) for row in conn.execute('SELECT * FROM admin_events')]
        conn.execute('DROP TABLE mfa_recovery_codes, user_mfa')
        conn.execute('ALTER TABLE admin_events DROP CONSTRAINT admin_events_action_check')
        conn.execute('ALTER TABLE admin_events ADD CONSTRAINT admin_events_action_check CHECK(action IN (' +
                     ','.join("'" + a + "'" for a in ADMIN_ACTIONS + DOCUMENT_ACTIONS) + '))')
        conn.execute('UPDATE raypage_schema SET version=5')
        initialize(conn)
        initialize(conn)
        from backend.storage.schema import SCHEMA_VERSION
        assert conn.execute('SELECT version FROM raypage_schema').fetchone()[0] == SCHEMA_VERSION
        assert [dict(row) for row in conn.execute('SELECT * FROM admin_events')] == before
    assert client.get('/api/auth/mfa').json()['enabled'] is False
    enroll(client, clock)
    assert client.get('/api/admin/events').json()['items'][0]['action'] == 'mfa.enabled'


def test_mfa_backup_restores_key_and_single_use_credentials(app, tmp_path, clock, monkeypatch):
    from scripts.backup import create_backup, restore_backup
    from scripts.test_database import isolated_database
    from backend.main import create_app
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
        setup, codes = enroll(client, clock)
        client.post('/api/auth/logout')
        assert login(client, codes[0]).status_code == 200
    settings = app.state.settings
    backup = tmp_path / 'mfa.zip'
    create_backup(settings.data_dir, backup, settings.database_url)
    from scripts.scheduled_backup import verify_backup
    from backend.storage.schema import SCHEMA_VERSION
    assert verify_backup(backup) == SCHEMA_VERSION
    with isolated_database() as url:
        root = tmp_path / 'restored'
        restore_backup(backup, root, url)
        assert (root / 'security/mfa.key').read_bytes() == (settings.data_dir / 'security/mfa.key').read_bytes()
        monkeypatch.setenv('DATABASE_URL', url)
        restored = create_app(root)
        with TestClient(restored, base_url='http://localhost') as client:
            assert login(client).json() == {'mfa_required': True}
            assert login(client, codes[0]).status_code == 401
            assert login(client, codes[1]).status_code == 200
            assert client.get('/api/auth/mfa').json()['recovery_codes_remaining'] == 8
            client.post('/api/auth/logout')
            clock[0] += 30
            assert login(client, pyotp.TOTP(setup['secret']).at(clock[0])).status_code == 200
    (settings.data_dir / 'security/mfa.key').unlink()
    with pytest.raises(ValueError, match='MFA key'):
        create_backup(settings.data_dir, tmp_path / 'missing-key.zip', settings.database_url)
    assert not (tmp_path / 'missing-key.zip').exists()


def test_offline_password_recovery_preserves_mfa_and_host_can_reset_separately(app, clock, monkeypatch):
    from scripts.reset_password import reset_password
    from scripts.manage_accounts import manage
    from backend.security import create_session, verify_password
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
        enroll(client, clock)
    settings = app.state.settings
    changed_password = 'fictional-new-offline-password'
    reset_password(settings.data_dir, settings.database_url, 'a@example.org', changed_password)
    with closing(connect(settings.database_url)) as conn:
        assert conn.execute('SELECT enabled_at FROM user_mfa').fetchone()[0]
        user = conn.execute('SELECT id,password_hash FROM users').fetchone()
        saved_hash = user['password_hash']
        assert verify_password(saved_hash, changed_password)
        assert not verify_password(saved_hash, PASSWORD)
        create_session(conn, settings, user['id'])
        conn.execute('INSERT INTO password_resets(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)',
                     (token_hash('fictional-offline-reset'), user['id'], now_iso(), '2099-01-01T00:00:00+00:00'))
        assert conn.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] > 0
    assert manage(settings.data_dir, settings.database_url, 'list')[0]['mfa_enabled'] is True
    from scripts import manage_accounts
    original = manage_accounts.record
    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('fictional host audit failure')
    monkeypatch.setattr(manage_accounts, 'record', fail)
    with pytest.raises(RuntimeError, match='fictional host audit failure'):
        manage(settings.data_dir, settings.database_url, 'reset-mfa', 'a@example.org')
    with closing(connect(settings.database_url)) as conn:
        assert conn.execute('SELECT enabled_at FROM user_mfa').fetchone()[0]
        assert conn.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] > 0
        assert conn.execute('SELECT COUNT(*) FROM password_resets').fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM admin_events WHERE action='mfa.reset'").fetchone()[0] == 0
    monkeypatch.setattr(manage_accounts, 'record', original)
    manage(settings.data_dir, settings.database_url, 'reset-mfa', 'a@example.org')
    assert manage(settings.data_dir, settings.database_url, 'reset-mfa', 'a@example.org')['changed'] is False
    with closing(connect(settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM user_mfa').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM mfa_recovery_codes').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM password_resets').fetchone()[0] == 0
        assert conn.execute('SELECT password_hash FROM users').fetchone()[0] == saved_hash
        events = conn.execute("SELECT target_id,actor_id,actor_kind,workspace_id FROM admin_events WHERE action='mfa.reset'").fetchall()
        assert [tuple(row) for row in events] == [(user['id'], None, 'host', None)]
    with TestClient(app, base_url='http://localhost') as client:
        assert login(client, password=changed_password).status_code == 200
        event = client.get('/api/admin/events').json()['items'][0]
        assert event['action'] == 'mfa.reset' and event['actor_kind'] == 'host' and event['target_id'] == user['id']
        workspace = client.get('/api/workspaces').json()[0]['id']
        assert not any(row['action'].startswith('mfa.') for row in client.get(f'/api/workspaces/{workspace}/events').json()['items'])


@pytest.mark.parametrize('pending', [False, True])
def test_host_reset_without_active_mfa_preserves_sessions_and_reset_links(app, clock, pending):
    from scripts.manage_accounts import manage
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
        if pending:
            assert client.post('/api/auth/mfa/setup', json={'current_password': PASSWORD}).status_code == 200
    settings = app.state.settings
    with closing(connect(settings.database_url)) as conn:
        uid = conn.execute('SELECT id FROM users').fetchone()[0]
        conn.execute('INSERT INTO password_resets(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)',
                     (token_hash('fictional-host-no-mfa-reset'), uid, now_iso(), '2099-01-01T00:00:00+00:00'))
        sessions = [tuple(row) for row in conn.execute('SELECT * FROM sessions')]
        assert sessions
    assert manage(settings.data_dir, settings.database_url, 'reset-mfa', 'a@example.org')['changed'] is pending
    with closing(connect(settings.database_url)) as conn:
        assert [tuple(row) for row in conn.execute('SELECT * FROM sessions')] == sessions
        assert conn.execute('SELECT COUNT(*) FROM password_resets').fetchone()[0] == 1
        assert conn.execute('SELECT COUNT(*) FROM user_mfa').fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM admin_events WHERE action='mfa.reset'").fetchone()[0] == 0


def test_mfa_events_are_operator_only_and_contain_no_secrets(client, second_client, clock):
    uid = client.get('/api/auth/status').json()['user']['id']
    setup, codes = enroll(client, clock)
    assert client.post('/api/auth/mfa/recovery-codes', json={'current_password': PASSWORD, 'code': 'wrong'}).status_code == 403
    replacement = client.post('/api/auth/mfa/recovery-codes', json={'current_password': PASSWORD, 'code': codes[0]}).json()['recovery_codes']
    assert client.post('/api/auth/mfa/disable', json={'current_password': PASSWORD, 'code': replacement[0]}).status_code == 200
    response = client.get('/api/admin/events')
    events = [row for row in response.json()['items'] if row['action'].startswith('mfa.')]
    assert [row['action'] for row in events] == ['mfa.disabled', 'mfa.recovery_codes_replaced', 'mfa.enabled']
    assert all(row['actor_id'] == row['target_id'] == uid and row['actor_kind'] == 'account' and
               row['workspace_id'] is None and row['created_at'] for row in events)
    assert all(value not in response.text for value in [PASSWORD, setup['secret'], *codes, *replacement])
    assert second_client.get('/api/admin/events').status_code == 403
    for owner in (client, second_client):
        workspace = owner.get('/api/workspaces').json()[0]['id']
        assert not any(row['action'].startswith('mfa.') for row in owner.get(f'/api/workspaces/{workspace}/events').json()['items'])
        assert owner.get(f'/api/workspaces/{workspace}/events', params={'action': 'mfa.enabled'}).status_code == 422


@pytest.mark.parametrize('action', ['enable', 'disable', 'recovery-codes'])
def test_failed_mfa_audit_rolls_back_the_change(app, client, clock, monkeypatch, action):
    from backend.api import mfa as api_mfa
    if action == 'enable':
        setup = client.post('/api/auth/mfa/setup', json={'current_password': PASSWORD}).json()
        body = {'current_password': PASSWORD, 'setup_id': setup['setup_id'], 'code': pyotp.TOTP(setup['secret']).at(clock[0])}
    else:
        _, codes = enroll(client, clock)
        body = {'current_password': PASSWORD, 'code': codes[0]}
    original = api_mfa.record
    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('fictional audit failure')
    monkeypatch.setattr(api_mfa, 'record', fail)
    with pytest.raises(RuntimeError, match='fictional audit failure'):
        client.post('/api/auth/mfa/' + action, json=body)
    status = client.get('/api/auth/mfa').json()
    assert status == {'enabled': action != 'enable', 'recovery_codes_remaining': 0 if action == 'enable' else 10}
    with closing(connect(app.state.settings.database_url)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM admin_events WHERE action LIKE 'mfa.%'").fetchone()[0] == (0 if action == 'enable' else 1)
    monkeypatch.setattr(api_mfa, 'record', original)
    assert client.post('/api/auth/mfa/' + action, json=body).status_code == 200


@pytest.mark.parametrize('terminal,confirmation', [(False, 'a@example.org'), (True, 'different@example.org')])
def test_host_mfa_reset_requires_terminal_and_matching_confirmation(monkeypatch, capsys, terminal, confirmation):
    from scripts import manage_accounts
    monkeypatch.setattr(manage_accounts.sys, 'argv', ['manage_accounts.py', 'reset-mfa', '--email', 'a@example.org'])
    monkeypatch.setattr(manage_accounts.sys.stdin, 'isatty', lambda: terminal)
    monkeypatch.setattr('builtins.input', lambda _: confirmation)
    def forbidden(*args, **kwargs):
        pytest.fail('Refused confirmation must not access the archive')
    monkeypatch.setattr(manage_accounts, 'load_settings', forbidden)
    monkeypatch.setattr(manage_accounts, 'manage', forbidden)
    with pytest.raises(SystemExit) as exc:
        manage_accounts.main()
    assert exc.value.code == 2
    assert ('Confirmation did not match' if terminal else 'interactive terminal') in capsys.readouterr().err


def test_key_publication_never_leaves_a_partial_key(tmp_path, monkeypatch):
    original = mfa.os.link
    def fail(*args):
        raise OSError('fictional publication failure')
    monkeypatch.setattr(mfa.os, 'link', fail)
    with pytest.raises(OSError, match='fictional publication failure'):
        mfa.cipher(tmp_path, create=True)
    assert list((tmp_path / 'security').iterdir()) == []
    monkeypatch.setattr(mfa.os, 'link', original)
    key = mfa.cipher(tmp_path, create=True)
    assert key.decrypt(key.encrypt(b'fixture')) == b'fixture'


@pytest.mark.parametrize('wrong_key', [False, True])
def test_missing_key_does_not_prevent_startup_or_recovery_code_login(app, clock, caplog, wrong_key):
    from backend.main import create_app
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
        setup, codes = enroll(client, clock)
    path = app.state.settings.data_dir / 'security/mfa.key'
    if wrong_key:
        path.write_bytes(mfa.Fernet.generate_key())
    else:
        path.unlink()
    restarted = create_app(app.state.settings.data_dir)
    assert 'MFA key' in caplog.text and 'restore the matching archive backup' in caplog.text
    with TestClient(restarted, base_url='http://localhost') as client:
        caplog.clear()
        clock[0] += 30
        assert login(client, pyotp.TOTP(setup['secret']).at(clock[0])).status_code == 503
        assert 'MFA key' in caplog.text
        assert setup['secret'] not in caplog.text and codes[0] not in caplog.text
        assert login(client, codes[0]).status_code == 200
        assert client.post('/api/auth/mfa/disable', json={'current_password': PASSWORD, 'code': codes[1]}).status_code == 200


def test_startup_discards_expired_unconfirmed_enrollment(app, clock):
    from backend.main import create_app
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
        client.post('/api/auth/mfa/setup', json={'current_password': PASSWORD})
    with closing(connect(app.state.settings.database_url)) as conn:
        conn.execute("UPDATE user_mfa SET setup_expires_at='2000-01-01T00:00:00+00:00'")
    (app.state.settings.data_dir / 'security/mfa.key').unlink()
    restarted = create_app(app.state.settings.data_dir)
    with TestClient(restarted, base_url='http://localhost') as client:
        assert login(client).status_code == 200
        assert client.post('/api/auth/mfa/setup', json={'current_password': PASSWORD}).status_code == 200


def test_login_log_distinguishes_factor_and_omits_secrets(client, clock, caplog):
    _, codes = enroll(client, clock)
    caplog.set_level("INFO", logger="uvicorn.error.raypage.login")
    assert login(client).json() == {'mfa_required': True}
    assert login(client, 'wrong-code').status_code == 401
    assert login(client, codes[0]).status_code == 200
    messages = [r.getMessage() for r in caplog.records if r.name == 'uvicorn.error.raypage.login']
    assert [m.split()[1] for m in messages] == ['PENDING', 'FAILED', 'SUCCESS']
    assert messages[1].endswith('reason=mfa')
    for secret in (PASSWORD, 'a@example.org', 'wrong-code', codes[0], client.cookies.get(COOKIE_NAME)):
        assert secret not in '\n'.join(messages)
