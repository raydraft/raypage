"""Direct LAN access alongside a public HTTPS origin."""
import pyotp
import pytest
from fastapi.testclient import TestClient

from backend.config import load_settings
from backend.main import create_app
from backend.security import COOKIE_NAME
from conftest import PASSWORD

PUBLIC = 'https://archive.example.org'
LAN = 'http://192.168.1.100:8002'
LOGIN = {'email': 'owner@example.org', 'password': PASSWORD}


@pytest.fixture
def dual(monkeypatch):
    for name, value in dict(APP_ORIGIN=PUBLIC, COOKIE_SECURE='true', APP_LOCAL_ORIGIN=LAN,
                            APP_LOCAL_NETWORK='192.168.1.0/24', TRUSTED_PROXIES='192.168.1.2/32').items():
        monkeypatch.setenv(name, value)


def test_separate_logins_and_public_invitation(dual, tmp_path, fake_rag):
    app = create_app(tmp_path)
    with TestClient(app, base_url=LAN, client=('192.168.1.7', 3210)) as client:
        local = client.post('/api/auth/setup', json=LOGIN, headers={'Origin': LAN})
        assert local.status_code == 200 and 'Secure' not in local.headers['set-cookie']
        ws = client.get('/api/workspaces').json()[0]['id']
        invite = client.post(f'/api/workspaces/{ws}/invites', json={'email': 'new@example.org'})
        assert invite.json()['url'].startswith(PUBLIC + '/#invite=')
        remote = client.post(PUBLIC + '/api/auth/login', json=LOGIN, headers={'Origin': PUBLIC})
        assert remote.status_code == 200 and 'Secure' in remote.headers['set-cookie']
        assert client.get(PUBLIC + '/api/documents').status_code == 200
        for url, other in [(PUBLIC, local), (LAN, remote)]:
            forged = {'Cookie': f'{COOKIE_NAME}={other.cookies[COOKIE_NAME]}'}
            assert client.get(url + '/api/auth/status', headers=forged).json()['user'] is None
        assert 'Secure' in client.post(PUBLIC + '/api/auth/logout').headers['set-cookie']
        assert client.get('/api/documents').status_code == 200
        assert 'Secure' not in client.post('/api/auth/logout').headers['set-cookie']
        assert client.get('/api/documents').status_code == 401
        assert client.post('/api/auth/login', json=LOGIN).status_code == 200
        assert client.get('http://127.0.0.1:8000/api/health').status_code == 200


def test_mfa_rotation_applies_to_both_addresses(dual, tmp_path, fake_rag):
    with TestClient(create_app(tmp_path), base_url=LAN, client=('192.168.1.7', 3210)) as client:
        client.post('/api/auth/setup', json=LOGIN).raise_for_status()
        client.post(PUBLIC + '/api/auth/login', json=LOGIN).raise_for_status()
        password = {'current_password': PASSWORD}
        setup = client.post('/api/auth/mfa/setup', json=password).json()
        enabled = client.post('/api/auth/mfa/enable', json={
            **password, 'setup_id': setup['setup_id'], 'code': pyotp.TOTP(setup['secret']).now(),
        })
        assert 'Secure' not in enabled.headers['set-cookie']
        assert client.get('/api/auth/mfa').json()['enabled']
        assert client.get(PUBLIC + '/api/documents').status_code == 401
        assert client.post(PUBLIC + '/api/auth/login', json=LOGIN).json() == {'mfa_required': True}
        code = enabled.json()['recovery_codes'][0]
        login = client.post(PUBLIC + '/api/auth/login', json={**LOGIN, 'mfa_code': code})
        assert 'Secure' in login.headers['set-cookie']
        assert client.get(PUBLIC + '/api/documents').status_code == 200


def test_lan_requires_direct_peer_and_exact_origin(dual, tmp_path, fake_rag):
    app = create_app(tmp_path)
    with TestClient(app, base_url=LAN, client=('192.168.1.7', 3210)) as client:
        for key, value in [('Host', '192.168.1.100:8002'), ('Origin', LAN)]:
            assert client.get('/', headers=[(key, value)] * 2).status_code == 400
        for header in ['Forwarded', 'X-Forwarded-For', 'CF-Connecting-IP', 'Via', 'X-Real-IP', 'True-Client-IP']:
            assert client.get('/', headers={header: '192.168.1.7'}).status_code == 403
        for host in ['192.168.1.100', '192.168.1.100:8001', 'localhost', 'archive.example.org:8002']:
            assert client.get('/api/auth/status', headers={'Host': host}).status_code == 400
        for url, origin in [(LAN, PUBLIC), (PUBLIC, LAN), (PUBLIC, 'http://archive.example.org')]:
            assert client.post(url + '/api/auth/logout', headers={'Origin': origin}).status_code == 403
    for peer in ['192.168.1.2', '198.51.100.1', '172.18.0.2']:
        with TestClient(app, base_url=LAN, client=(peer, 3210)) as client:
            assert client.get('/').status_code == 403
            assert client.get('/', headers={'X-Forwarded-For': '192.168.1.7'}).status_code == 403
            assert client.get(PUBLIC + '/api/auth/status').status_code == 200


@pytest.mark.parametrize('name,value', [
    ('APP_LOCAL_NETWORK', '192.168.1.1/24'), ('TRUSTED_PROXIES', '192.168.1.0/24'),
    ('APP_LOCAL_ORIGIN', 'http://192.168.1.100:80'), ('APP_ORIGIN', PUBLIC + ':443'),
    ('APP_ORIGIN', 'https://192.168.1.100'), ('RAYPAGE_DEV', 'true'),
    ('APP_ORIGIN', ''), ('APP_ORIGIN', 'http://archive.example.org'), ('COOKIE_SECURE', 'false'),
    ('APP_LOCAL_ORIGIN', ''), ('APP_LOCAL_ORIGIN', LAN + '/app'), ('APP_LOCAL_ORIGIN', 'http://example.org'),
    ('APP_LOCAL_NETWORK', ''), ('APP_LOCAL_NETWORK', '0.0.0.0/0'), ('APP_LOCAL_NETWORK', '10.0.0.0/8'),
])
def test_bad_dual_configuration_fails_closed(dual, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="APP_LOCAL"):
        load_settings()


def test_lan_password_rotation_and_invite_acceptance(dual, tmp_path, fake_rag):
    with TestClient(create_app(tmp_path), base_url=LAN, client=('192.168.1.7', 3210)) as client:
        client.post('/api/auth/setup', json=LOGIN).raise_for_status()
        client.post(PUBLIC + '/api/auth/login', json=LOGIN).raise_for_status()
        changed = client.post('/api/auth/password', json={
            'current_password': PASSWORD, 'new_password': PASSWORD + '-new',
        })
        assert 'Secure' not in changed.headers['set-cookie']
        assert client.get(PUBLIC + '/api/documents').status_code == 401
        ws = client.get('/api/workspaces').json()[0]['id']
        invite = client.post(f'/api/workspaces/{ws}/invites', json={'email': 'new@example.org'})
        client.post('/api/auth/logout').raise_for_status()
        accepted = client.post('/api/invites/accept', json={'token': invite.json()['token'], 'password': PASSWORD})
        assert 'Secure' not in accepted.headers['set-cookie']
        assert client.get('/api/auth/status').json()['user']['email'] == 'new@example.org'


def test_login_log_matches_proxy_limits(dual, tmp_path, fake_rag, caplog):
    caplog.set_level("INFO", logger="uvicorn.error.raypage.login")
    with TestClient(create_app(tmp_path), base_url=PUBLIC, client=('192.168.1.2', 3210)) as client:
        client.post('/api/auth/setup', json=LOGIN).raise_for_status()

        def attempt(address, email):
            return client.post('/api/auth/login', headers={'X-Forwarded-For': address},
                               json={**LOGIN, 'email': email}).status_code

        for _ in range(5):
            assert attempt('203.0.113.12, 198.51.100.1', 'unknown@example.org') == 401
        assert attempt('198.51.100.1', LOGIN['email']) == 429
        assert attempt('2001:db8::2', 'unknown@example.org') == 429
        assert attempt('2001:db8::2', LOGIN['email']) == 200
        assert attempt('invalid-private-input', LOGIN['email']) == 200
        assert client.post('/api/auth/login', json=LOGIN).status_code == 200
    messages = [r.getMessage() for r in caplog.records if r.name == 'uvicorn.error.raypage.login']
    assert messages == [
        *['LOGIN FAILED client=198.51.100.1 proxy=192.168.1.2 reason=credentials'] * 5,
        'LOGIN BLOCKED client=198.51.100.1 proxy=192.168.1.2 reason=ip_rate_limit',
        'LOGIN BLOCKED client=2001:db8::2 proxy=192.168.1.2 reason=email_rate_limit',
        'LOGIN SUCCESS client=2001:db8::2 proxy=192.168.1.2 reason=authenticated',
        *['LOGIN SUCCESS client=192.168.1.2 proxy=192.168.1.2 reason=authenticated'] * 2,
    ]


def test_login_log_ignores_untrusted_forwarding(dual, tmp_path, fake_rag, caplog):
    caplog.set_level("INFO", logger="uvicorn.error.raypage.login")
    with TestClient(create_app(tmp_path), base_url=PUBLIC, client=('192.0.2.10', 3210)) as client:
        client.post('/api/auth/setup', json=LOGIN).raise_for_status()
        client.post('/api/auth/login', json=LOGIN, headers={'X-Forwarded-For': '203.0.113.1'}).raise_for_status()
    assert 'LOGIN SUCCESS client=192.0.2.10 proxy=- reason=authenticated' in caplog.messages
    assert '203.0.113.1' not in caplog.text
