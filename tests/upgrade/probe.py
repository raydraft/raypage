"""Run inside an isolated test network, with only synthetic accounts and a public PDF."""
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

action, origin, password, expected = sys.argv[1:5]
inbox = "--inbox" in sys.argv[5:]
host = urlsplit(origin).netloc
cookie = ''
owner = 'owner@example.test'
viewer = 'viewer@example.test'


def request(path, data=None, *, method=None, content_type='application/json', workspace=None):
    global cookie
    headers = {'Host': host, 'Origin': origin, 'Cookie': cookie}
    if workspace:
        headers['X-Workspace-ID'] = workspace
    if data is not None:
        headers['Content-Type'] = content_type
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
    conn = HTTPConnection('raypage', 8000, timeout=15)
    try:
        conn.request(method or ('GET' if data is None else 'POST'), '/api/' + path, data, headers)
        response = conn.getresponse()
        body = response.read()
        if response.status >= 400:
            raise RuntimeError(f'{path} returned {response.status}')
        if response.getheader('Set-Cookie'):
            cookie = response.getheader('Set-Cookie').split(';')[0]
        return body if body.startswith(b'%PDF') else json.loads(body)
    finally:
        conn.close()


if action == 'seed':
    assert request('auth/status')['setup_required']
    request('auth/setup', {'email': owner, 'password': password})
    workspace = request('workspaces')[0]['id']
    if inbox:
        request(f'workspaces/{workspace}/inbox', {'source_id': 'scanner'}, method='PUT')
    pdf = Path('/app/assets/raypage-trennblatt.pdf').read_bytes()
    body = (b'--testpart\r\nContent-Disposition: form-data; name="title"\r\n\r\nUpgrade fixture\r\n'
            b'--testpart\r\nContent-Disposition: form-data; name="file"; filename="fixture.pdf"\r\n'
            b'Content-Type: application/pdf\r\n\r\n' + pdf + b'\r\n--testpart--\r\n')
    doc = request('documents', body, workspace=workspace, content_type='multipart/form-data; boundary=testpart')
    invite = request(f'workspaces/{workspace}/invites', {'email': viewer, 'role': 'viewer'})
    request(f'workspaces/{workspace}/invites', {'email': 'pending@example.test', 'role': 'viewer',
                                              'require_mfa': True})
    cookie = ''
    request('invites/accept', {'token': invite['token'], 'password': 'fictional-viewer-password'})
    # 0.1.1 predates viewer invitations and always creates a member.
    invited_role = 'member' if request('health')['version'] == '0.1.1' else 'viewer'
    assert any(w['id'] == workspace and w['role'] == invited_role for w in request('workspaces'))
    print(json.dumps([workspace, doc['version']['id'], hashlib.sha256(pdf).hexdigest(), invited_role]))
else:
    workspace, version, digest, invited_role = json.loads(expected)
    for email, secret, role in [(owner, password, 'owner'), (viewer, 'fictional-viewer-password', invited_role)]:
        cookie = ''
        request('auth/login', {'email': email, 'password': secret})
        assert any(w['id'] == workspace and w['role'] == role for w in request('workspaces'))
        if role == 'owner':
            pending, = request(f'workspaces/{workspace}/invites')
            assert pending['email'] == 'pending@example.test'
            assert pending['role'] == invited_role and pending['require_mfa'] == (invited_role == 'viewer')
        if inbox and role == 'owner':
            binding = request(f'workspaces/{workspace}/inbox')['binding']
            assert binding['source_id'] == 'scanner' and binding['authorized'] and binding['enabled']
        assert len(request('documents', workspace=workspace)) == 1
        data = request(f'versions/{version}/file?workspace_id={workspace}')
        assert hashlib.sha256(data).hexdigest() == digest
