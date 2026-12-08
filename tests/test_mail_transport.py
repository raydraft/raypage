"""Real loopback SMTP sockets and TLS; no external mail service or recipients."""
import base64
from email import policy
from email.parser import BytesParser
import queue
import re
import socketserver
import ssl
import subprocess
import threading

import pytest

from backend.db import connect
from conftest import PASSWORD


class SMTPServer(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # A rejected test certificate deliberately terminates a TLS handshake.
        pass


class SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        encrypted = False
        authenticated = False
        def tls():
            self.connection = self.server.context.wrap_socket(self.connection, server_side=True)
            self.rfile = self.connection.makefile('rb')
            self.wfile = self.connection.makefile('wb')
        def reply(value):
            self.wfile.write(value.encode() + b'\r\n'); self.wfile.flush()
        if self.server.mode == 'ssl':
            tls(); encrypted = True
        reply('220 localhost fixture SMTP')
        while line := self.rfile.readline(65536):
            command = line.decode().strip()
            verb = command.split(' ', 1)[0].upper()
            if verb in ('EHLO', 'HELO'):
                reply('250-localhost\r\n250-' + ('AUTH PLAIN' if encrypted else 'STARTTLS') + '\r\n250 SIZE 1048576')
            elif verb == 'STARTTLS':
                reply('220 Ready for TLS'); tls(); encrypted = True
            elif verb == 'AUTH':
                authenticated = encrypted and base64.b64decode(command.split()[-1]) == b'\0fixture\0fictional-smtp-password'
                reply('235 Authenticated' if authenticated else '535 Refused')
            elif verb in ('MAIL', 'RCPT'):
                reply('250 Accepted' if authenticated else '530 Authentication required')
            elif verb == 'DATA':
                if self.server.reject:
                    reply('550 Fictional rejection'); continue
                reply('354 Send data')
                parts = []
                while (body := self.rfile.readline(65536)) not in (b'.\r\n', b''):
                    parts.append(body[1:] if body.startswith(b'..') else body)
                self.server.messages.put((b''.join(parts), self.connection.version()))
                reply('250 Stored locally')
            elif verb == 'QUIT':
                reply('221 Bye'); return
            elif verb == 'RSET': reply('250 Reset')
            else: reply('500 Unsupported')


@pytest.fixture
def smtp_transport(tmp_path, monkeypatch):
    certificate = tmp_path / 'fixture-cert.pem'; key = tmp_path / 'fixture-key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                    '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost',
                    '-keyout', str(key), '-out', str(certificate)], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); context.load_cert_chain(certificate, key)
    server = SMTPServer(('127.0.0.1', 0), SMTPHandler)
    server.context = context; server.mode = 'starttls'; server.reject = False; server.messages = queue.Queue()
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    for name, value in {'SMTP_HOST':'localhost', 'SMTP_PORT':str(server.server_address[1]),
                        'SMTP_SECURITY':'starttls', 'SMTP_FROM':'sender@example.test', 'SMTP_USERNAME':'fixture',
                        'SMTP_PASSWORD':'fictional-smtp-password', 'APP_ORIGIN':'http://localhost',
                        'SSL_CERT_FILE':str(certificate)}.items():
        monkeypatch.setenv(name, value)
    try: yield server
    finally: server.shutdown(); server.server_close(); thread.join(timeout=5)


@pytest.mark.parametrize('mode', ['starttls', 'ssl'])
def test_reset_is_delivered_over_authenticated_tls_and_usable_once(client, smtp_transport, monkeypatch, mode):
    smtp_transport.mode = mode; monkeypatch.setenv('SMTP_SECURITY', mode)
    assert client.post('/api/auth/password-reset/request', json={'email':'a@example.org'}).status_code == 202
    raw, tls_version = smtp_transport.messages.get(timeout=5)
    message = BytesParser(policy=policy.default).parsebytes(raw)
    assert message['To'] == 'a@example.org' and tls_version in ('TLSv1.2', 'TLSv1.3')
    token = re.search(r'http://localhost/#reset=([A-Za-z0-9_-]+)', message.get_content()).group(1)
    new_password = 'fictional-updated-password'
    body = {'token':token, 'new_password':new_password}
    assert client.post('/api/auth/password-reset/complete', json=body).status_code == 200
    assert client.get('/api/workspaces').status_code == 401
    assert client.post('/api/auth/login', json={'email':'a@example.org','password':PASSWORD}).status_code == 401
    assert client.post('/api/auth/login', json={'email':'a@example.org','password':new_password}).status_code == 200
    assert client.post('/api/auth/password-reset/complete', json=body).status_code == 400


@pytest.mark.parametrize('failure', ['untrusted_certificate', 'rejected_mail'])
def test_transport_failure_revokes_reset_without_exposing_delivery_state(app, client, smtp_transport, monkeypatch, failure):
    if failure == 'untrusted_certificate': monkeypatch.delenv('SSL_CERT_FILE')
    else: smtp_transport.reject = True
    response = client.post('/api/auth/password-reset/request', json={'email':'a@example.org'})
    assert response.status_code == 202 and response.json() == {'ok':True}
    assert smtp_transport.messages.empty()
    conn = connect(app.state.settings.database_url)
    try: assert conn.execute('SELECT COUNT(*) FROM password_resets').fetchone()[0] == 0
    finally: conn.close()
    assert client.post('/api/auth/login', json={'email':'a@example.org','password':PASSWORD}).status_code == 200
