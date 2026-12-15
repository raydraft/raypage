"""Credential replacement, revocation, recovery and upgrade regressions (fictional data)."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import zipfile

import pytest
from fastapi.testclient import TestClient

from backend import mailer
from backend.account_recovery import replace_password
from backend.db import connect
from backend.security import COOKIE_NAME, hash_password, token_hash
from backend.storage.postgres import initialize
from backend.storage.schema import SCHEMA_VERSION
from conftest import PASSWORD

NEW_PASSWORD = 'new-correct-horse-battery'


def reset_link(client, monkeypatch):
    calls = []
    monkeypatch.setattr(mailer, 'status', lambda: {'email_available': True})
    monkeypatch.setattr(mailer, 'send_password_reset', lambda *args: calls.append(args))
    result = client.post('/api/auth/password-reset/request', json={'email': 'A@Example.org'})
    assert result.status_code == 202 and result.json() == {'ok': True}
    assert len(calls) == 1
    return calls[0][1]


def login(client, password=PASSWORD, email='a@example.org'):
    return client.post('/api/auth/login', json={'email': email, 'password': password})


def test_password_change_rotates_current_session_and_revokes_old_credentials(client, second_client, monkeypatch):
    token = reset_link(client, monkeypatch)
    old_session = client.cookies.get(COOKIE_NAME)
    other = TestClient(client.app, base_url='http://localhost')
    assert login(other).status_code == 200
    result = client.post('/api/auth/password', json={'current_password': PASSWORD, 'new_password': NEW_PASSWORD})
    assert result.status_code == 200
    assert client.cookies.get(COOKIE_NAME) != old_session
    assert client.get('/api/documents').status_code == 200
    assert other.get('/api/documents').status_code == 401
    assert second_client.get('/api/documents').status_code == 200
    other.cookies.clear()
    other.cookies.set(COOKIE_NAME, old_session)
    assert other.get('/api/documents').status_code == 401
    assert login(other).status_code == 401
    assert login(other, NEW_PASSWORD).status_code == 200
    assert client.post('/api/auth/password-reset/complete', json={'token': token, 'new_password': PASSWORD}).status_code == 400


def test_revoke_others_keeps_current_and_other_accounts(client, second_client):
    other = TestClient(client.app, base_url='http://localhost')
    assert login(other).status_code == 200
    before = client.cookies.get(COOKIE_NAME)
    assert client.post('/api/auth/sessions/revoke-others', json={'current_password': 'wrong'}).status_code == 403
    assert other.get('/api/documents').status_code == 200
    assert client.post('/api/auth/sessions/revoke-others', json={'current_password': PASSWORD}).status_code == 200
    assert client.cookies.get(COOKIE_NAME) == before
    assert client.get('/api/documents').status_code == 200
    assert other.get('/api/documents').status_code == 401
    assert second_client.get('/api/documents').status_code == 200


@pytest.mark.parametrize('path,body,status', [
    ('password', {'current_password': 'wrong', 'new_password': NEW_PASSWORD}, 403),
    ('password', {'current_password': PASSWORD, 'new_password': 'short'}, 422),
    ('password', {'current_password': PASSWORD, 'new_password': 'x' * 257}, 422),
    ('sessions/revoke-others', {'current_password': 'wrong'}, 403),
])
def test_failed_changes_preserve_credentials(client, path, body, status):
    result = client.post('/api/auth/' + path, json=body)
    assert result.status_code == status
    assert PASSWORD not in result.text and NEW_PASSWORD not in result.text
    assert login(client).status_code == 200


def test_change_and_revocation_require_session_and_same_origin(client):
    body = {'current_password': PASSWORD, 'new_password': NEW_PASSWORD}
    assert client.post('/api/auth/password', json=body, headers={'Origin': 'https://evil.example'}).status_code == 403
    client.cookies.clear()
    assert client.post('/api/auth/password', json=body).status_code == 401
    assert client.post('/api/auth/sessions/revoke-others', json={'current_password': PASSWORD}).status_code == 401


def test_credential_guessing_is_limited(client):
    for _ in range(10):
        assert client.post('/api/auth/sessions/revoke-others', json={'current_password': 'wrong'}).status_code == 403
    assert client.post('/api/auth/password', json={'current_password': PASSWORD, 'new_password': NEW_PASSWORD}).status_code == 429
    assert login(client).status_code == 200


def test_reset_single_use_revokes_sessions_without_logging_in_or_affecting_other_account(client, second_client, monkeypatch):
    token = reset_link(client, monkeypatch)
    with closing(connect(client.app.state.settings.database_url)) as conn:
        row = conn.execute('SELECT token_hash FROM password_resets').fetchone()
        assert row[0] == token_hash(token) and row[0] != token
    result = second_client.post('/api/auth/password-reset/complete', json={'token': token, 'new_password': NEW_PASSWORD})
    assert result.status_code == 200 and 'set-cookie' not in result.headers
    assert client.get('/api/documents').status_code == 401
    assert second_client.get('/api/documents').status_code == 200
    assert second_client.post('/api/auth/password-reset/complete', json={'token': token, 'new_password': PASSWORD}).status_code == 400
    assert login(client).status_code == 401
    assert login(client, NEW_PASSWORD).status_code == 200


def test_expired_superseded_and_invalid_reset_links(client, monkeypatch):
    old = reset_link(client, monkeypatch)
    token = reset_link(client, monkeypatch)
    for candidate in (old, 'x' * 43):
        assert client.post('/api/auth/password-reset/complete', json={'token': candidate, 'new_password': NEW_PASSWORD}).status_code == 400
    with closing(connect(client.app.state.settings.database_url)) as conn:
        conn.execute("UPDATE password_resets SET expires_at='2000-01-01'")
    assert client.post('/api/auth/password-reset/complete', json={'token': token, 'new_password': NEW_PASSWORD}).status_code == 400
    assert login(client).status_code == 200


def test_unknown_account_delivery_failure_and_quota_have_generic_response(client, monkeypatch, caplog):
    monkeypatch.setattr(mailer, 'status', lambda: {'email_available': True})
    calls = []
    def fail(email, token):
        calls.append(token)
        raise mailer.MailError('secret SMTP response ' + email + token)
    monkeypatch.setattr(mailer, 'send_password_reset', fail)
    responses = [client.post('/api/auth/password-reset/request', json={'email': email})
                 for email in ['missing@example.org', *(['a@example.org'] * 5)]]
    assert all(r.status_code == 202 and r.json() == {'ok': True} for r in responses)
    assert len(calls) == 3
    assert 'secret SMTP' not in caplog.text and 'a@example.org' not in caplog.text
    assert all(token not in caplog.text for token in calls)
    with closing(connect(client.app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT COUNT(*) FROM password_resets').fetchone()[0] == 0
    assert login(client).status_code == 200


def test_reset_without_mail_does_not_change_password(client, monkeypatch):
    monkeypatch.setattr(mailer, 'status', lambda: {'email_available': False})
    monkeypatch.setattr(mailer, 'send_password_reset', lambda *args: pytest.fail('No mail expected'))
    assert client.get('/api/auth/recovery-options').json() == {'email_available': False}
    assert client.post('/api/auth/password-reset/request', json={'email': 'a@example.org'}).status_code == 202
    assert login(client).status_code == 200


def test_concurrent_reset_consumption_has_one_winner(client, monkeypatch):
    token = reset_link(client, monkeypatch)
    def consume(_):
        with closing(TestClient(client.app, base_url='http://localhost')) as other:
            return other.post('/api/auth/password-reset/complete', json={'token': token, 'new_password': NEW_PASSWORD}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(consume, range(2))) == [200, 400]


def test_login_cannot_recreate_session_after_concurrent_password_reset(client, monkeypatch):
    import backend.api.auth as auth
    original = auth.verify_password
    def racing_verify(password_hash, password):
        valid = original(password_hash, password)
        with closing(connect(client.app.state.settings.database_url)) as conn:
            conn.begin_write()
            uid = conn.execute('SELECT id FROM users WHERE email=?', ('a@example.org',)).fetchone()[0]
            replace_password(conn, uid, hash_password(NEW_PASSWORD))
            conn.commit()
        return valid
    monkeypatch.setattr(auth, 'verify_password', racing_verify)
    assert login(client).status_code == 401
    assert client.get('/api/documents').status_code == 401


def test_offline_recovery_requires_stopped_service_and_preserves_account(app):
    from scripts.reset_password import reset_password
    settings = app.state.settings
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
        uid = client.get('/api/auth/status').json()['user']['id']
        ws = client.get('/api/workspaces').json()
        token = client.cookies.get(COOKIE_NAME)
        with pytest.raises(ValueError):
            reset_password(settings.data_dir, settings.database_url, 'a@example.org', NEW_PASSWORD)
    with pytest.raises(ValueError, match='not found'):
        reset_password(settings.data_dir, settings.database_url, 'missing@example.org', NEW_PASSWORD)
    reset_password(settings.data_dir, settings.database_url, 'A@Example.org', NEW_PASSWORD)
    with TestClient(app, base_url='http://localhost') as client:
        client.cookies.set(COOKIE_NAME, token)
        assert client.get('/api/documents').status_code == 401
        client.cookies.clear()
        assert login(client).status_code == 401
        assert login(client, NEW_PASSWORD).json()['id'] == uid
        assert client.get('/api/workspaces').json() == ws


def test_schema_one_upgrade_retains_accounts_sessions_and_archive_binding(client):
    with closing(connect(client.app.state.settings.database_url)) as conn:
        binding = conn.execute('SELECT archive_id FROM raypage_schema').fetchone()[0]
        conn.execute('DROP TABLE password_resets')
        conn.execute('UPDATE raypage_schema SET version=1')
        initialize(conn)
        initialize(conn)
        assert conn.execute('SELECT version,archive_id FROM raypage_schema').fetchone() == (SCHEMA_VERSION, binding)
        assert conn.execute('SELECT COUNT(*) FROM password_resets').fetchone()[0] == 0
    assert client.get('/api/documents').status_code == 200


def test_restore_schema_one_postgres_backup(app, tmp_path):
    from scripts.backup import create_backup, restore_backup
    from scripts.test_database import isolated_database
    settings = app.state.settings
    with TestClient(app, base_url='http://localhost') as client:
        client.post('/api/auth/setup', json={'email': 'a@example.org', 'password': PASSWORD})
    source = tmp_path / 'current.zip'
    create_backup(settings.data_dir, source, settings.database_url)
    previous = tmp_path / 'previous.zip'
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(previous, 'w') as dst:
        metadata = json.loads(src.read('backup.json'))
        metadata['database']['schema_version'] = 1
        removed = {'workspace_defaults', 'workspace_token_calls', 'workspace_token_months', 'workspace_token_budgets', 'password_resets', 'account_controls', 'admin_events', 'user_mfa', 'mfa_recovery_codes'}
        for table in removed:
            del metadata['database']['tables'][table]
            del metadata['sha256'][f'db/tables/{table}.csv']
        import csv, hashlib, io
        replacement = {}
        for table in ('workspace_members', 'workspace_invites', 'messages'):
            name = f'db/tables/{table}.csv'
            fields = metadata['database']['tables'][table]['columns']
            excluded = {'require_mfa', 'role'} if table == 'workspace_invites' else {'require_mfa', 'checks'}
            retained = [i for i, field in enumerate(fields) if field not in excluded]
            metadata['database']['tables'][table]['columns'] = [fields[i] for i in retained]
            output = io.StringIO(newline='')
            csv.writer(output, lineterminator='\n').writerows([row[i] for i in retained] for row in csv.reader(io.StringIO(src.read(name).decode())))
            replacement[name] = output.getvalue().encode()
            metadata['sha256'][name] = hashlib.sha256(replacement[name]).hexdigest()
        for name in src.namelist():
            if name not in {'backup.json', *(f'db/tables/{table}.csv' for table in removed)}:
                dst.writestr(name, replacement.get(name, src.read(name)))
        dst.writestr('backup.json', json.dumps(metadata))
    with isolated_database() as url:
        restore_backup(previous, tmp_path / 'restored', url)
        with closing(connect(url)) as conn:
            assert conn.execute('SELECT email FROM users').fetchone()[0] == 'a@example.org'
            assert conn.execute('SELECT COUNT(*) FROM password_resets').fetchone()[0] == 0


def test_failed_password_transaction_keeps_previous_password_sessions_and_reset(client, monkeypatch):
    import backend.api.auth as auth
    token = reset_link(client, monkeypatch)
    def fail(conn, user_id, password_hash):
        replace_password(conn, user_id, password_hash)
        raise RuntimeError('fictional interruption before commit')
    with monkeypatch.context() as patch:
        patch.setattr(auth, 'replace_password', fail)
        with pytest.raises(RuntimeError, match='interruption'):
            client.post('/api/auth/password', json={'current_password': PASSWORD, 'new_password': NEW_PASSWORD})
    assert client.get('/api/documents').status_code == 200
    assert login(client).status_code == 200
    assert client.post('/api/auth/password-reset/complete', json={'token': token, 'new_password': NEW_PASSWORD}).status_code == 200


def test_reset_attempt_quota_does_not_consume_valid_token(client, monkeypatch):
    token = reset_link(client, monkeypatch)
    for _ in range(20):
        assert client.post('/api/auth/password-reset/complete', json={'token': 'x' * 43, 'new_password': NEW_PASSWORD}).status_code == 400
    assert client.post('/api/auth/password-reset/complete', json={'token': token, 'new_password': NEW_PASSWORD}).status_code == 429
    with closing(connect(client.app.state.settings.database_url)) as conn:
        assert conn.execute('SELECT token_hash FROM password_resets').fetchone()[0] == token_hash(token)
    assert login(client).status_code == 200


def test_public_quota_memory_is_bounded_without_forgetting_active_limits(monkeypatch):
    from backend.security import LoginLimiter
    import backend.security as security
    now = [1000.0]
    monkeypatch.setattr(security.time, 'monotonic', lambda: now[0])
    limiter = LoginLimiter(limit=1, window=300)
    for i in range(10000):
        assert limiter.consume(str(i))
    assert not limiter.consume('new-key')
    assert not limiter.consume('0')
    now[0] += 301
    assert limiter.consume('new-key')
    assert limiter.consume('0')


@pytest.mark.parametrize('action', ['password', 'sessions/revoke-others'])
def test_stolen_session_cannot_block_owner_credential_actions(client, action):
    with closing(TestClient(client.app, base_url='http://localhost')) as stolen:
        assert login(stolen).status_code == 200
        for _ in range(10):
            assert stolen.post('/api/auth/sessions/revoke-others', json={'current_password': 'wrong'}).status_code == 403
        assert stolen.post('/api/auth/sessions/revoke-others', json={'current_password': 'wrong'}).status_code == 429
        result = client.post('/api/auth/' + action, json={'current_password': PASSWORD, 'new_password': NEW_PASSWORD})
        assert result.status_code == 200
        assert client.get('/api/documents').status_code == 200
        assert stolen.get('/api/documents').status_code == 401


def test_invalid_addresses_do_not_exhaust_ip_quota(client, monkeypatch):
    calls = []
    monkeypatch.setattr(mailer, 'status', lambda: {'email_available': True})
    monkeypatch.setattr(mailer, 'send_password_reset', lambda *args: calls.append(args))
    for i in range(110):
        result = client.post('/api/auth/password-reset/request', json={'email': f'invalid-{i}'})
        assert result.status_code == 202 and result.json() == {'ok': True}
    assert client.post('/api/auth/password-reset/request', json={'email': 'a@example.org'}).status_code == 202
    assert len(calls) == 1


def test_unknown_accounts_across_ips_do_not_exhaust_outbound_quota(client, monkeypatch):
    calls = []
    monkeypatch.setattr(mailer, 'status', lambda: {'email_available': True})
    monkeypatch.setattr(mailer, 'send_password_reset', lambda *args: calls.append(args))
    for i in range(110):
        with closing(TestClient(client.app, base_url='http://localhost', client=(f'198.51.100.{i // 10 + 1}', 55000))) as stranger:
            result = stranger.post('/api/auth/password-reset/request', json={'email': f'missing-{i}@example.org'})
            assert result.status_code == 202 and result.json() == {'ok': True}
    assert client.post('/api/auth/password-reset/request', json={'email': 'a@example.org'}).status_code == 202
    assert len(calls) == 1 and calls[0][0] == 'a@example.org'


def test_outbound_quota_preserves_existing_token_and_logs_no_address(client, monkeypatch, caplog):
    from backend.security import LoginLimiter
    # Keep endpoint behavior intact, but reduce only the global mail budget.
    original = LoginLimiter.consume
    def small_budget(self, key):
        if self.limit == 100:
            self.limit = 1
        return original(self, key)
    monkeypatch.setattr(LoginLimiter, 'consume', small_budget)
    token = reset_link(client, monkeypatch)
    result = client.post('/api/auth/password-reset/request', json={'email': 'a@example.org'})
    assert result.status_code == 202 and result.json() == {'ok': True}
    assert 'mail quota exhausted' in caplog.text
    assert 'a@example.org' not in caplog.text and token not in caplog.text
    assert client.post('/api/auth/password-reset/complete', json={'token': token, 'new_password': NEW_PASSWORD}).status_code == 200


def test_ip_request_limit_and_disabled_smtp_do_not_spend_outbound_budget(client, second_client, monkeypatch):
    from backend.security import LoginLimiter
    original = LoginLimiter.consume
    outbound = []
    def track(self, key):
        if self.limit == 100:
            outbound.append(key)
        return original(self, key)
    monkeypatch.setattr(LoginLimiter, 'consume', track)
    monkeypatch.setattr(mailer, 'status', lambda: {'email_available': False})
    for i in range(10):
        client.post('/api/auth/password-reset/request', json={'email': ['a@example.org', 'b@example.org'][i % 2]})
    assert outbound == []
    monkeypatch.setattr(mailer, 'status', lambda: {'email_available': True})
    calls = []
    monkeypatch.setattr(mailer, 'send_password_reset', lambda *args: calls.append(args))
    # The original IP's budget is exhausted even though SMTP was unavailable.
    assert client.post('/api/auth/password-reset/request', json={'email': 'another@example.org'}).status_code == 202
    assert calls == [] and outbound == []
    with closing(TestClient(client.app, base_url='http://localhost', client=('198.51.100.200', 55000))) as fresh:
        # A fresh account address also needs its own unexhausted address budget.
        with closing(connect(client.app.state.settings.database_url)) as conn:
            conn.execute("UPDATE users SET email='fresh@example.org' WHERE email='b@example.org'")
        assert fresh.post('/api/auth/password-reset/request', json={'email': 'fresh@example.org'}).status_code == 202
    assert len(calls) == 1 and outbound == ['outbound']
